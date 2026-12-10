# Deploy a long-running Tactus procedure as an AWS Lambda durable function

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

You need an AWS account with credentials configured, a region where Lambda durable functions are available, Docker (to build the image), Node.js with a current AWS CDK CLI (`npm install -g aws-cdk@latest`; a CLI that is older than the `aws-cdk-lib` in `requirements.txt` stops with "Cloud assembly schema version mismatch"), and Python 3.11 or newer. The agent in the example uses OpenAI, so you also need an OpenAI API key.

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
cdk deploy -c openai_secret_id=tactus/openai-api-key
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
  --function-name "${FUNCTION_NAME}:live" \
  --invocation-type Event \
  --cli-binary-format raw-in-base64-out \
  --payload '{"topic": "the 2.0 release"}' \
  response.json

aws lambda list-durable-executions-by-function --function-name "$FUNCTION_NAME"
```

Listing executions takes the bare function name: an alias is rejected with "Cannot filter by alias". The function drafts the announcement and then suspends at the approval. The approval request is written to the function's log, and also appears in the execution history:

```bash
LOG_GROUP=$(aws lambda get-function-configuration --function-name "${FUNCTION_NAME}:live" \
  --query LoggingConfig.LogGroup --output text)
aws logs tail "$LOG_GROUP" --since 10m | grep "Durable approval requested"
```

The line contains `callback_id=...`. The stack gives the function its own log group with a generated name, so `/aws/lambda/<function name>` does not exist.

Write `"${FUNCTION_NAME}:live"` with braces. In zsh, the default shell on macOS, `"$FUNCTION_NAME:live"` is read as the `:l` lowercase modifier followed by `ive`, and the call fails with "Function not found".

## Approve

```bash
APPROVAL_URL=$(aws cloudformation describe-stacks --stack-name TactusDurableLongRunning \
  --query "Stacks[0].Outputs[?OutputKey=='ApprovalEndpointUrl'].OutputValue" --output text)
TOKEN_ARN=$(aws cloudformation describe-stacks --stack-name TactusDurableLongRunning \
  --query "Stacks[0].Outputs[?OutputKey=='ApprovalTokenSecretArn'].OutputValue" --output text)
APPROVAL_TOKEN=$(aws secretsmanager get-secret-value --secret-id "$TOKEN_ARN" \
  --query SecretString --output text)

curl -X POST "${APPROVAL_URL%/}/callbacks/<callback_id>" \
  -H "authorization: Bearer $APPROVAL_TOKEN" \
  -H "content-type: application/json" \
  -d '{"approved": true}'
```

`ApprovalEndpointUrl` ends with a slash, so strip it as shown (the endpoint also tolerates a doubled slash). The endpoint answers `200` when the callback was completed, `401` without the right token, `410` for a callback that has timed out or was already answered, and `400` for a body that is not JSON or for a callback id that is not a real one (the Lambda API reports `InvalidParameterValueException`). Send `{"approved": false}` to reject. If nobody answers within 24 hours, the procedure's own `timeout` and `default` reject it.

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
cdk destroy
```

This removes the functions, the endpoint, the token secret and the log groups. It does not delete your OpenAI secret.

## Run the tests

```bash
pip install -r requirements-dev.txt
python -m pytest tests
cdk synth
```

The tests synthesize the stack and check the template (durable configuration, roles, alias, endpoint, outputs), and they exercise the approval forwarder against a stubbed boto3 client.

## What has and has not been verified

Verified on real AWS (deployed with `cdk deploy`, region us-east-2, 9 December 2026):

- `cdk bootstrap`, `cdk deploy` and the container image build (Python 3.13 base, `tactus[aws-durable]` installed from the `feature/durable-lambda-track-a` branch). The stack deploys in about 75 seconds after the image is pushed.
- The Lambda container runtime accepts the module-level `handler` of `tactus.adapters.aws_durable.lambda_handler`, and the durable decorator works inside the image.
- Invoking `${FUNCTION_NAME}:live` asynchronously starts a durable execution, and `list-durable-executions-by-function` shows it (with the bare function name, not the alias).
- The approval pause: the execution saves a callback, writes the `Durable approval requested: callback_id=...` line to CloudWatch in JSON log format, and stops. Its history shows `CallbackStarted` and then no invocation until the answer arrives.
- A real `POST /callbacks/<callback_id>` with the bearer token returns 200 and resumes the execution. Without the token it returns 401, with a body that is not JSON 400, with a made-up id 400, and for an answered callback 410.
- The timed wait (`Procedure.defer`): the history shows `WaitStarted`, then no Lambda invocation for the 2 minutes 40 seconds of the wait, then `WaitSucceeded` and `ExecutionSucceeded` with `{"approved": true, ...}`.
- The callback timeout path: with a 45 second approval timeout and no answer, the history shows `CallbackTimedOut`, and the procedure finishes with its `default` (`approved` false) without reaching the timed wait.
- Each resume replays the procedure body (the workflow function starts again), but the approval callback is created only once per execution.

The real model step was verified too, with the deployed `procedure.tac` and the `gpt-6-luna` model through the key in Secrets Manager:

- The drafting agent step ran once (`00000_agent_drafter_turn` appears once in the execution history, taking about 3 seconds), the execution paused at the approval, and after the approval callback and the timed wait it succeeded with `{"approved": true, "announcement": "Version 2.0 is now available. Explore the latest release today."}`.
- The procedure body ran again on every resume (three invocations in total), but the saved agent step was reused: the history has no second agent step, and the model was called once per execution.

Running it for real found a bug in the example itself, now fixed: the agent had the `done` tool, which made the turn's `output` empty (the announcement came back as `"nil"`), and then, because the procedure's own output schema applied to the agent, `output` was a table. The agent now declares its own `output = { announcement = ... }` and the procedure reads `output.announcement` (the specifications still pass with `--mock`).

Not verified against real AWS:

- Executions that last for days or weeks, and what happens at AWS's operation and time limits.
- Costs beyond the observation that each invocation of the idle execution billed well under a second.

The default `tactus[aws-durable]` requirement only works once a Tactus release contains the durable adapter.
