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

You need an AWS account with credentials configured, a region where Lambda durable functions are available, Docker (to build the image), Node.js with the AWS CDK CLI (`npm install -g aws-cdk@latest`; an older CLI fails with "Cloud assembly schema version mismatch" against the newer `aws-cdk-lib` in `requirements.txt`), and Python 3.11 or newer. The agent in the example uses OpenAI, so you also need an OpenAI API key.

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
