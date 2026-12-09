# Deploy a long-running Tactus procedure as an AWS Lambda durable function

This directory holds two CDK stacks in one app. `TactusDurableLongRunning` (this page, up to [Run the tests](#run-the-tests)) runs a procedure that waits for one person's approval. `TactusEventDrivenDesk` runs a reactive procedure that waits for a stream of events: jump to [Event-driven mode](#event-driven-mode-the-reactive-refund-desk). Name the stack you want, for example `cdk deploy TactusEventDrivenDesk`, because the app contains both.

Imagine an agent that drafts a release announcement. A person has to approve it, and the person might answer in ten minutes or in two days. Then the announcement has to sit through a cooling-off period before it goes out. You do not want a server running, or a Lambda bill ticking, while everyone waits.

This stack runs the procedure in [`function/procedure.tac`](function/procedure.tac) (a copy of Tactus example 85) as an [AWS Lambda durable function](https://docs.aws.amazon.com/lambda/latest/dg/durable-functions.html). The `.tac` file has no AWS in it. The function saves each finished step, suspends at the approval and at the timed wait at zero compute cost, and picks up where it left off. The concepts are explained in the Tactus guide, [Running a Procedure as an AWS Lambda Durable Function](https://github.com/AnthusAI/Tactus/blob/develop/docs/DURABLE_LAMBDA.md).

## What gets deployed

| Resource | Purpose |
| --- | --- |
| Durable Lambda function (container image, Python 3.13 base) | Runs the procedure with `tactus[aws-durable]`. The handler is `tactus.adapters.aws_durable.lambda_handler.handler`, which loads `procedure.tac` from `TACTUS_PROCEDURE_PATH`. Execution timeout 2 days, history kept 14 days. |
| Alias `live` | Durable functions are invoked by a version or alias, never by the bare name. |
| Approval forwarder (Lambda with a function URL) | `POST /callbacks/<callback_id>` forwards the answer to `SendDurableExecutionCallbackSuccess`. Requires a bearer token. |
| Secrets Manager secret | The generated bearer token for the approval endpoint. |

The procedure ships as a container image because Tactus and its dependencies are larger than the 250 MB limit for zip-packaged functions.

Stack outputs: `FunctionName`, `FunctionQualifier` (`live`), `ApprovalEndpointUrl`, `ApprovalTokenSecretArn`.

## Before you start

You need an AWS account with credentials configured, a region where Lambda durable functions are available, Docker (to build the image), Node.js with the AWS CDK CLI (`npm install -g aws-cdk`), and Python 3.11 or newer. The agent in the example uses OpenAI, so you also need an OpenAI API key.

Store the key in Secrets Manager once:

```bash
aws secretsmanager create-secret --name tactus/openai-api-key --secret-string "sk-..."
```

## Deploy

```bash
cd deploy/aws-cdk
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
cdk bootstrap
cdk deploy TactusDurableLongRunning -c openai_secret_id=tactus/openai-api-key
```

Context options (`-c name=value`):

| Option | Meaning |
| --- | --- |
| `openai_secret_id` | Name of the Secrets Manager secret holding the OpenAI key. It is resolved by CloudFormation at deploy time and stored in the function's environment, so treat the function's configuration as sensitive. |
| `tactus_requirement` | The pip requirement installed into the image. Default `tactus[aws-durable]`. Until a Tactus release includes the durable adapter, point it at the source branch, for example `"tactus[aws-durable] @ git+https://github.com/AnthusAI/Tactus@feature/durable-lambda-track-a"`. |

## Invoke

Save the stack outputs, then start an execution asynchronously:

```bash
FUNCTION_NAME=$(aws cloudformation describe-stacks --stack-name TactusDurableLongRunning \
  --query "Stacks[0].Outputs[?OutputKey=='FunctionName'].OutputValue" --output text)

aws lambda invoke \
  --function-name "$FUNCTION_NAME:live" \
  --invocation-type Event \
  --cli-binary-format raw-in-base64-out \
  --payload '{"topic": "the 2.0 release"}' \
  response.json

aws lambda list-durable-executions-by-function --function-name "$FUNCTION_NAME:live"
```

The function drafts the announcement and then suspends at the approval. The approval request is written to the function's log, and also appears in the execution history:

```bash
aws logs tail "/aws/lambda/$FUNCTION_NAME" --since 10m | grep "Durable approval requested"
```

The line contains `callback_id=...`.

## Approve

```bash
APPROVAL_URL=$(aws cloudformation describe-stacks --stack-name TactusDurableLongRunning \
  --query "Stacks[0].Outputs[?OutputKey=='ApprovalEndpointUrl'].OutputValue" --output text)
TOKEN_ARN=$(aws cloudformation describe-stacks --stack-name TactusDurableLongRunning \
  --query "Stacks[0].Outputs[?OutputKey=='ApprovalTokenSecretArn'].OutputValue" --output text)
APPROVAL_TOKEN=$(aws secretsmanager get-secret-value --secret-id "$TOKEN_ARN" \
  --query SecretString --output text)

curl -X POST "$APPROVAL_URL/callbacks/<callback_id>" \
  -H "authorization: Bearer $APPROVAL_TOKEN" \
  -H "content-type: application/json" \
  -d '{"approved": true}'
```

The endpoint answers `200` when the callback was completed, `401` without the right token, `404` for an unknown callback id, `410` for a callback that has timed out, and `400` for a body that is not JSON. Send `{"approved": false}` to reject. If nobody answers within 24 hours, the procedure's own `timeout` and `default` reject it.

You can skip the endpoint and complete the callback directly. For example, with the AWS SDK for Python:

```python
import boto3

boto3.client("lambda").send_durable_execution_callback_success(
    CallbackId="<callback_id>", Result=b'{"approved": true}'
)
```

After approval the function waits out `cooling_off_until` (default 2030-01-01, so pass a nearer date in the payload to see it finish) and returns `{"approved": true, "announcement": "..."}`.

## Tear down

```bash
cdk destroy TactusDurableLongRunning
```

This removes the functions, the endpoint, the token secret and the log groups. It does not delete your OpenAI secret.

## Run the tests

```bash
pip install -r requirements-dev.txt
python -m pytest tests
cdk synth
```

The tests synthesize both stacks and check the templates (durable configuration, roles, alias, endpoint, queues, table, rules, outputs), and they exercise the approval forwarder, the event forwarder and the outbound sender against stubbed clients. Four of the event forwarder tests also run the real adapter against its in-memory store, and are skipped unless a Tactus version containing the reactive adapter is importable.

## What has and has not been verified

Verified:

- `cdk synth` succeeds, and the unit tests above pass without AWS credentials.
- The approval forwarder's behavior against a stubbed boto3 client, including every error mapping.
- The procedure's specifications pass with `tactus test --mock`.
- The Tactus side, the handler that this image runs, is tested against the durable SDK's local test runner in the Tactus repository.

Not verified against real AWS (nothing here was deployed):

- `cdk deploy`, the image build, and the image running as a durable function.
- That the Lambda container runtime accepts the module-level `handler` of `tactus.adapters.aws_durable.lambda_handler` and the durable decorator inside the image.
- That `$FUNCTION_NAME:live` invocation, `list-durable-executions-by-function`, and a real `SendDurableExecutionCallbackSuccess` resume the execution.
- The IAM permissions for the forwarder (granted on the function ARN and `:*`) and for the function URL's public access.
- That the `callback_id` log line shows up in CloudWatch with the JSON log format.
- Region availability and costs.

The default `tactus[aws-durable]` requirement only works once a Tactus release contains the durable adapter.

## Event-driven mode: the reactive refund desk

Imagine the support inbox of a small shop that must answer refund requests, escalate urgent messages, send a digest each morning, and raise an alarm if the mail feed goes quiet. You do not want a server polling all day. `TactusEventDrivenDesk` runs [`08-event-driven/01-reactive-refund-desk.tac`](../../08-event-driven/README.md), unchanged, as one long-lived Lambda durable function that costs nothing while it waits. The `.tac` file has no AWS in it. The design is explained in the Tactus guide, [Reactive procedures on Lambda](https://github.com/AnthusAI/Tactus/blob/develop/docs/DURABLE_LAMBDA.md#reactive-procedures-on-lambda).

```
SQS inbound queue --+
                    +--> forwarder Lambda --1 put event--> DynamoDB inbox table
EventBridge rules --+            \--2 read idle callback id
(heartbeat, custom)               \--3 SendDurableExecutionCallbackSuccess
                                                   |
        reactive durable function (suspended, no compute billed) <--+
                    |
                    +--> policy-checked Outbox messages --> SQS outbound queue --> sender Lambda (logs them)
```

### What gets deployed

| Resource | Purpose |
| --- | --- |
| Reactive durable Lambda function (container image) | Handler `tactus.adapters.aws_durable.reactive_lambda_handler.handler`. Execution timeout 365 days, history kept 14 days. Environment: `TACTUS_PROCEDURE_PATH`, `TACTUS_REACTIVE_TABLE_NAME`, `TACTUS_REACTIVE_INBOX_ID` (`refund-desk`), `TACTUS_REACTIVE_OUTBOUND_QUEUE_URL`, `TACTUS_REACTIVE_OUTBOUND_QUEUE_FIFO`. Role: the durable execution managed policy, table read and write, `sqs:SendMessage` on the outbound queue. |
| Alias `live` | Durable functions are invoked by a version or alias. |
| DynamoDB table | Keys `inbox_id` and `record_key`, on-demand billing, time-to-live on `expires_at`. |
| Inbound SQS queue and dead-letter queue | Standard by default. Messages that fail five times land in the dead-letter queue. |
| EventBridge rules | A heartbeat every 5 minutes, and a rule for events with source `tactus.demo` on the default bus. |
| Event forwarder Lambda (the same container image, different command) | The single target of the queue and both rules. Maps each message to an event, then calls the adapter's `InboxForwarder` with `lambda_callback_completer`. Role: table access and `lambda:SendDurableExecutionCallbackSuccess` on the reactive function. |
| Outbound SQS queue and dead-letter queue | Receives the outbox messages the policy approved. |
| Outbound sender Lambda (Python 3.13, no credentials) | Writes each outbound message to its CloudWatch log. Nothing is emailed. |

The event forwarder accepts the sources the procedure declares (`email` and `heartbeat`) and deduplicates on `id`, matching the `Inbox` block. If you change the procedure's `Inbox`, change `PROCEDURE_ACCEPTED_SOURCES` and `PROCEDURE_DEDUPE_FIELD_NAME` in `event_driven_demo/stack.py` too.

How events are mapped:

- An SQS message body must be a JSON object with a `source` string. If it has no `id`, the SQS message id is used, so a redelivered message is deduplicated.
- An EventBridge event whose `detail` is an object with a `source` string becomes that event, with the EventBridge `id` as the default `id`.
- Any other EventBridge event, including the heartbeat's scheduled event, becomes `{"source": "heartbeat", ...}`.

Stack outputs: `FunctionName`, `FunctionQualifier`, `DurableExecutionName`, `StartExecutionCommand`, `InboxTableName`, `InboxIdentifier`, `InboundQueueUrl`, `InboundQueueIsFifo`, `OutboundQueueUrl`, `EventForwarderFunctionName`, `CustomEventSourceName`, and the log group names `ReactiveFunctionLogGroupName`, `ForwarderLogGroupName` and `OutboundSenderLogGroupName`.

### Deploy

The image is built from the repository root, so run the CLI from here but expect Docker to send only four files (see `.dockerignore` at the repository root).

```bash
cd deploy/aws-cdk
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
cdk bootstrap
cdk deploy TactusEventDrivenDesk \
  -c tactus_requirement="tactus[aws-durable] @ git+https://github.com/AnthusAI/Tactus@claude/track-b-b7"
```

Context options (`-c name=value`):

| Option | Meaning |
| --- | --- |
| `tactus_requirement` | The pip requirement installed into the image. Default `tactus[aws-durable]`, which works only once a Tactus release contains the reactive adapter. Until then point it at the source branch as shown. |
| `fifo_inbound_queue` | `true` makes the inbound queue FIFO, with content-based deduplication, when you need strict ordering. Senders must then set a message group id. The forwarder stops a FIFO batch at the first failure so order is kept. Default `false`. |
| `fifo_outbound_queue` | `true` makes the outbound queue FIFO. The adapter sets the message id as the deduplication id and the channel as the group id. Default `false`. |
| `heartbeat_enabled` | `false` creates the heartbeat rule disabled. Do this to watch the `mail_feed_went_quiet` silence rule fire after 15 minutes. Default `true`. |

### Start the execution

Start exactly one execution per inbox. A stable execution name makes a second start fail with `DurableExecutionAlreadyStartedException` instead of creating a duplicate consumer. The stack prints the whole command as the `StartExecutionCommand` output:

```bash
aws cloudformation describe-stacks --stack-name TactusEventDrivenDesk \
  --query "Stacks[0].Outputs[?OutputKey=='StartExecutionCommand'].OutputValue" --output text | bash
```

That runs, with your function name filled in:

```bash
aws lambda invoke --function-name <FunctionName>:live --invocation-type Event \
  --durable-execution-name refund-desk-main --cli-binary-format raw-in-base64-out \
  --payload '{}' start-response.json
```

The execution then idles until an event or a timer wakes it.

### Send a sample event

Through SQS:

```bash
QUEUE_URL=$(aws cloudformation describe-stacks --stack-name TactusEventDrivenDesk \
  --query "Stacks[0].Outputs[?OutputKey=='InboundQueueUrl'].OutputValue" --output text)

aws sqs send-message --queue-url "$QUEUE_URL" --message-body \
  '{"source": "email", "id": "m-1041", "subject": "Refund please", "from": "ada@example.org"}'
```

For a FIFO inbound queue add `--message-group-id support-desk`.

Through EventBridge, using the custom event rule:

```bash
aws events put-events --entries '[{"Source": "tactus.demo", "DetailType": "email", "Detail": "{\"source\": \"email\", \"id\": \"m-1042\", \"subject\": \"I want my money back\", \"from\": \"grace@example.org\"}"}]'
```

The heartbeat rule sends its own event every 5 minutes.

### Watch it work

```bash
aws logs tail "$(aws cloudformation describe-stacks --stack-name TactusEventDrivenDesk \
  --query "Stacks[0].Outputs[?OutputKey=='ForwarderLogGroupName'].OutputValue" --output text)" --follow
```

The forwarder logs one line per EventBridge event, with the stored flag and the callback it completed. Errors from SQS messages are logged with the message id. The reactive function's log group (`ReactiveFunctionLogGroupName`) shows each invocation and replay. To list the running execution:

```bash
aws lambda list-durable-executions-by-function --function-name <FunctionName>:live
```

The refund event above produces a reply on the outbound queue. The outbox paces the `email` channel at one message per minute, so allow a minute. Then read the sender's log:

```bash
aws logs tail "$(aws cloudformation describe-stacks --stack-name TactusEventDrivenDesk \
  --query "Stacks[0].Outputs[?OutputKey=='OutboundSenderLogGroupName'].OutputValue" --output text)" --since 10m
```

You should see a line such as `Outbound message channel=email id=refund-reply-m-1041 to=ada@example.org body=Thanks for writing. We have started your refund and will confirm shortly.` Messages the sender cannot read, and inbound messages that failed five times, are in the dead-letter queues.

### Stop and tear down

Ask the execution to finish by setting the stop flag with the adapter, then wait for it to return its summary:

```python
import boto3
from tactus.adapters.aws_durable.reactive_dynamodb_store import DynamoDbReactiveStore

table = boto3.resource("dynamodb").Table("<InboxTableName>")
DynamoDbReactiveStore(table, "refund-desk").request_stop()
```

The stop flag stays in the table. Before starting a new execution on the same inbox, call `clear_stop_request()` on the store. Then:

```bash
cdk destroy TactusEventDrivenDesk
```

This deletes the function, table, queues, rules and log groups, including everything in the inbox. The image repository that `cdk bootstrap` created is not touched.

### Limits and assumptions

- **Execution ceilings.** AWS limits one durable execution to 30,000 operations, 100 MB of saved data and 1,000 pause and resume requests, and these cannot be raised. Every event costs a few operations and every idle wait costs three operations and one pause and resume, so a busy desk reaches the ceiling after roughly ten thousand events or five hundred idle waits. When an execution hits a ceiling it fails. Rolling over into a successor execution before that happens is known future work and is not part of this stack. Until then an operator starts a new execution on the same inbox (give it a new execution name, such as `refund-desk-2`). The table is the source of truth for the events not yet handled.
- **One execution per inbox.** The adapter assumes one running execution per `TACTUS_REACTIVE_INBOX_ID`. The stable execution name enforces it for the start command, and nothing else does.
- **One long execution.** The 365-day execution timeout is an upper bound that you can lower. Replacing the function code (a new version behind the alias) does not change the code of an execution that is already running.
- **Standard queues deliver at least once.** Duplicates are dropped by the `id` dedupe, which expires after 30 days.

### What has and has not been verified

Verified, without AWS credentials:

- Both stacks synthesize with `cdk synth`, and the assertion tests pass, including the image build context containing only the procedure and the two forwarder modules.
- The event mapping, the forwarder's batch failure handling (standard and FIFO) and the outbound sender, against fake clients.
- The forwarder with the real `InboxForwarder` and the adapter's in-memory store, including a callback that is already gone and a callback error that must be retried.
- The chapter's `.tac` is byte-identical to Tactus `examples/86-reactive-refund-desk.tac`, and its specifications pass with `tactus test --mock`.
- The error codes `ResourceNotFoundException` and `CallbackTimeoutException` that the adapter treats as benign are both declared for `SendDurableExecutionCallbackSuccess` in the botocore Lambda service model (botocore 1.44.21), as is `DurableExecutionAlreadyStartedException` for `Invoke` and the `DurableExecutionName` parameter (1 to 64 characters of letters, digits, hyphens and underscores).

Not verified against real AWS (nothing here was deployed):

- `cdk deploy`, the image build, and the image running as a durable function, including the container runtime resolving the module-level `handler` of `reactive_lambda_handler`.
- A real `--durable-execution-name` start, the stable-name duplicate refusal, and the execution idling and waking on a real callback.
- The IAM permissions, in particular `SendDurableExecutionCallbackSuccess` on the function ARN and `:*`, and the permissions of the durable execution role on DynamoDB and SQS.
- The EventBridge to Lambda delivery, the SQS partial batch responses, and the log lines shown above.
- The behavior of a durable execution when AWS reaches its time or operation ceilings, and costs.
