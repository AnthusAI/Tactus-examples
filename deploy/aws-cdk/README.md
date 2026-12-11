# Deploy a long-running Tactus procedure as an AWS Lambda durable function

This directory holds three CDK stacks in one app. `TactusShortRunDesk` runs a reactive agent built from short runs on plain Lambda: jump to [Short-run mode](#short-run-mode-the-support-agent-on-plain-lambda), which is the recommended design for a reactive agent. `TactusDurableLongRunning` (this page, up to [Run the tests](#run-the-tests)) runs a procedure that waits for one person's approval. `TactusEventDrivenDesk` runs a reactive procedure that waits for a stream of events: jump to [Event-driven mode](#event-driven-mode-the-reactive-refund-desk). Name the stack you want, for example `cdk deploy TactusEventDrivenDesk`, because the app contains all three.

Imagine an agent that drafts a release announcement. A person has to approve it, and the person might answer in ten minutes or in two days. Then the announcement has to sit through a cooling-off period before it goes out. You do not want a server running, or a Lambda bill ticking, while everyone waits.

This stack runs the procedure in [`function/procedure.tac`](function/procedure.tac) (a copy of Tactus example 85) as an [AWS Lambda durable function](https://docs.aws.amazon.com/lambda/latest/dg/durable-functions.html). The `.tac` file has no AWS in it. The function saves each finished step, suspends at the approval and at the timed wait at zero compute cost, and picks up where it left off. The concepts are explained in the Tactus guide, [Running a Procedure as an AWS Lambda Durable Function](https://github.com/AnthusAI/Tactus/blob/develop/docs/DURABLE_LAMBDA.md).

## What gets deployed

| Resource | Purpose |
| --- | --- |
| Durable Lambda function (container image, Python 3.13 base) | Runs the procedure with `tactus[aws-durable]`. The handler is `tactus.adapters.aws_durable.lambda_handler.handler`, which loads `procedure.tac` from `TACTUS_PROCEDURE_PATH`. Execution timeout 2 days, history kept 14 days. |
| Alias `live` | Durable functions are invoked by a version or alias, never by the bare name. |
| Approval forwarder (Lambda with a function URL) | `POST /callbacks/<callback_id>` forwards the answer to `SendDurableExecutionCallbackSuccess`. Requires a signed-in approver (a Cognito access token as the bearer token). |
| Cognito user pool and app client | Invitation-only approver accounts. Sign-up is off; you create each person. |

The procedure ships as a container image because Tactus and its dependencies are larger than the 250 MB limit for zip-packaged functions.

Stack outputs: `FunctionName`, `FunctionQualifier` (`live`), `ApprovalEndpointUrl`, `ApproverUserPoolId`, `ApproverClientId`.

## Before you start

You need an AWS account with credentials configured, a region where Lambda durable functions are available, Docker (to build the image), Node.js with a current AWS CDK CLI (`npm install -g aws-cdk@latest`; a CLI that is older than the `aws-cdk-lib` in `requirements.txt` stops with "Cloud assembly schema version mismatch"); if the installed one is too old, run every command as `npx aws-cdk@2 ...`, and Python 3.11 or newer. The agent in the example uses OpenAI, so you also need an OpenAI API key.

Store the key in Secrets Manager once:

```bash
aws secretsmanager create-secret --name tactus/openai-api-key --secret-string file:///dev/stdin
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
| `openai_secret_id` | Name of the Secrets Manager secret holding the OpenAI key. The sample refund desk in this stack has no agent and never calls a model, so this option only matters once you replace it with a procedure that does. The function reads it itself at cold start (`TACTUS_MODEL_KEY_SECRET_ID`), so the key never appears in the function configuration or the template. |
| `tactus_requirement` | The pip requirement installed into the image. Default `tactus[aws-durable]>=0.55.0`, from PyPI. |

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
aws logs tail "/aws/lambda/$FUNCTION_NAME" --since 10m | grep "Durable approval requested"
```

The line contains `callback_id=...`. The function's log group name is generated by CDK; read it from `aws lambda get-function-configuration --function-name "${FUNCTION_NAME}:live" --query LoggingConfig.LogGroup`.

## The approvals page

Open the `ApprovalEndpointUrl` output in a browser and sign in with an approver account (see below). The page lists every request that is waiting for a person: `Human.approve`, `input`, `review` and `select` get their own controls, anything else takes a JSON answer. Answering sends the same `POST /callbacks/<callback_id>` described below, and the request then shows who answered and when.

### Approver accounts

Nobody can sign up on their own. Create each approver, who gets a temporary password by email and chooses a new one at first sign-in:

```bash
POOL_ID=$(aws cloudformation describe-stacks --stack-name TactusDurableLongRunning \
  --query "Stacks[0].Outputs[?OutputKey=='ApproverUserPoolId'].OutputValue" --output text)
aws cognito-idp admin-create-user --user-pool-id "$POOL_ID" --username ryan \
  --user-attributes Name=email,Value=ryan@example.com Name=email_verified,Value=true
```

The page signs in directly against Cognito with the username and password (the app client allows `USER_PASSWORD_AUTH`), and sends the resulting access token as the bearer token. The forwarder asks Cognito who the token belongs to on every request, so expired, revoked and other-pool tokens are refused (`401`). Every signed-in approver can answer every request. Per-request authorization and a two-approver rule are not built yet.

Requests appear because the function image sets `TACTUS_APPROVAL_HANDLER=pending_approvals:record_notice`, which writes each `ApprovalNotice` to a DynamoDB table (pay per request, entries expire after 30 days). The forwarder reads that table for `GET /requests` and marks a request answered after it completes the callback. If the table write fails, the execution fails instead of waiting on a request nobody can see. The page is a convenience over the endpoint: the callback itself stays the source of truth.

## Approve

```bash
APPROVAL_URL=$(aws cloudformation describe-stacks --stack-name TactusDurableLongRunning \
  --query "Stacks[0].Outputs[?OutputKey=='ApprovalEndpointUrl'].OutputValue" --output text)
CLIENT_ID=$(aws cloudformation describe-stacks --stack-name TactusDurableLongRunning \
  --query "Stacks[0].Outputs[?OutputKey=='ApproverClientId'].OutputValue" --output text)
APPROVAL_TOKEN=$(aws cognito-idp initiate-auth --auth-flow USER_PASSWORD_AUTH --client-id "$CLIENT_ID" \
  --auth-parameters USERNAME=ryan,PASSWORD='...' \
  --query AuthenticationResult.AccessToken --output text)

curl -X POST "${APPROVAL_URL%/}/callbacks/<callback_id>" \
  -H "authorization: Bearer $APPROVAL_TOKEN" \
  -H "content-type: application/json" \
  -d '{"approved": true}'
```

`ApprovalEndpointUrl` ends with a slash, so strip it as shown (the endpoint also tolerates a doubled slash). The endpoint answers `200` when the callback was completed, `401` without a valid access token (the token lasts one hour), `410` for a callback that has timed out or was already answered, and `400` for a body that is not JSON or for a callback id that is not a real one (the Lambda API reports `InvalidParameterValueException`). Send `{"approved": false}` to reject. If nobody answers within 24 hours, the procedure's own `timeout` and `default` reject it.

You can skip the endpoint and complete the callback directly. For example, with the AWS SDK for Python:

```python
import boto3

boto3.client("lambda").send_durable_execution_callback_success(
    CallbackId="<callback_id>", Result=b'{"approved": true}'
)
```

After approval the function waits out `cooling_off_until` (default 2030-01-01, so pass a nearer date in the payload to see it finish) and returns `{"approved": true, "announcement": "..."}`.

## Redeploying while executions are in flight

A paused durable execution is pinned to the function version that started it. If you redeploy a tighter policy while an execution waits for approval, it resumes on the OLD version, with the old policy: in testing, a refund of 900 went through on a resumed run that the new cap denies. Before you tighten a policy, stop or finish the in-flight executions (`aws lambda stop-durable-execution --durable-execution-arn <arn>`), then deploy. A redeploy while an execution is paused also blocks CloudFormation from cleaning up the old function version until that execution ends: one deploy took 508 seconds for this reason.

## Walkthrough: a durable stack under an operator policy

Imagine you run a refund procedure for other people's customers and you, the operator, want a limit that the procedure's author cannot edit away: no order may receive more than about 200.00 in refunds in a day, however many separate refunds it takes. This walkthrough deploys the durable stack with that limit, watches it deny a refund, and shows the one trap: a paused run keeps the old limit after you tighten it.

It uses [`07-policy/07-refunds-across-an-approval.tac`](../../07-policy/07-refunds-across-an-approval.tac) (see the [policy chapter](../../07-policy/README.md)), which refunds an order twice, asks a person to approve a third refund, and pauses. It calls no model, so it needs no OpenAI key. The outputs shown below come from a real run on 11 December 2026 (us-east-2).

### 1. The policy file

The operator's file is [`07-policy/policies/whole-order-refund-cap.dw`](../../07-policy/policies/whole-order-refund-cap.dw). It caps each refund at 100.00 and refuses a further refund on an order once 200.00 or more has been refunded on it in the last 24 hours:

```
@id("baseline")
permit (principal, action, resource);

@id("per_refund_cap")
forbid (principal, action == Tactus::Action::"refund", resource)
unless {
    context.input.amount_in_cents > 0 &&
    context.input.amount_in_cents <= 10000
};

@id("whole_order_cap")
forbid (principal, action == Tactus::Action::"refund", resource)
when temporal {
    20000 <= sum refunded_so_far for (refunded_so_far: Long), (t: Timepoint). where (
        formerly within 24h (
            Tactus::Action::"refund"::response{
                input.order_id: context.input.order_id,
                input.amount_in_cents: refunded_so_far
            } && tp(t)
        )
    )
};
```

The policy chapter explains the limits of this rule (a 24 hour window, and a total that can pass the cap by less than one refund). Check it before deploying, with no AWS involved:

```bash
tactus policy validate 07-policy/07-refunds-across-an-approval.tac --policy 07-policy/policies/whole-order-refund-cap.dw
tactus test 07-policy/07-refunds-across-an-approval.tac --mock
```

### 2. Deploy the stack with the policy

The stack bakes whatever is in `function/procedure.tac` into the image, so put the walkthrough's procedure there. This is a local change; restore the stock procedure afterwards with `git checkout function/procedure.tac`.

```bash
cd deploy/aws-cdk
cp ../../07-policy/07-refunds-across-an-approval.tac function/procedure.tac
cdk deploy TactusDurableLongRunning -c operator_policy_file=../../07-policy/policies/whole-order-refund-cap.dw
```

With `-c stack_name_prefix=acc-dogfood-` the stack is named `acc-dogfood-TactusDurableLongRunning`; use that name everywhere below.

`operator_policy_file` is read when you synthesize, base64-encoded into a build argument, and written into the image as `/var/task/operator_policy.dw`; the function gets `TACTUS_OPERATOR_POLICY_PATH` pointing at it. The procedure cannot change it. Confirm the function has it:

```bash
FUNCTION_NAME=$(aws cloudformation describe-stacks --stack-name TactusDurableLongRunning \
  --query "Stacks[0].Outputs[?OutputKey=='FunctionName'].OutputValue" --output text)
aws lambda get-function-configuration --function-name "${FUNCTION_NAME}:live" \
  --query "Environment.Variables.TACTUS_OPERATOR_POLICY_PATH"
```

Output: `"/var/task/operator_policy.dw"`

### 3. Start a run and let it hit the cap

Start a run for order `A100`:

```bash
aws lambda invoke --function-name "${FUNCTION_NAME}:live" --invocation-type Event \
  --cli-binary-format raw-in-base64-out --payload '{"order_id": "A100"}' response.json
LOG_GROUP=$(aws lambda get-function-configuration --function-name "$FUNCTION_NAME" \
  --query LoggingConfig.LogGroup --output text)
aws logs tail "$LOG_GROUP" --since 10m | grep -E "Durable approval requested|POLICY"
```

The run makes its two refunds (both permitted by `baseline`), then pauses at the person's approval, and the log shows the `callback_id` (the function's log group is a generated name, not `/aws/lambda/<function>`, which is why the command reads it from the function's configuration):

```
"message": "Durable approval requested: execution=arn:...:durable-execution/... callback_id=Ab9hZXjM... action_key=None type=approval message=Refund order A100 once more?", "logger": "tactus.adapters.aws_durable.approval_channel"
```

Approve it from the approvals page or with the `curl` command in [Approve](#approve). The third refund is then checked against the two made before the pause:

```
[POLICY] deny refund requested by procedure code (operator: whole_order_cap)
```

That line is what Tactus prints when the same procedure runs locally (`tactus run 07-policy/07-refunds-across-an-approval.tac --policy 07-policy/policies/whole-order-refund-cap.dw`). In CloudWatch it arrives as a JSON log record whose message contains the same text, with `"logger": "tactus.policy.layered_decision_point"`.

### 4. What a denied call looks like

The procedure turns the denial into an ordinary result instead of failing. The execution succeeds with:

```
{"approved": true, "refunds_made": 2, "last_refund_result": "Denied by policy (operator: whole_order_cap)"}
```

That is the result of the same procedure run locally. To read it from the execution on AWS (`<arn>` comes from `aws lambda list-durable-executions-by-function --function-name "$FUNCTION_NAME"`). Add `--output text` to get the JSON without escapes; the key order can differ between runs:

```bash
aws lambda get-durable-execution --durable-execution-arn <arn> --query Result --output text
```

A denied step is saved as a succeeded step with a `policy_denial` entry, not as a failed step, so a replay raises the same denial again. The execution history shows it:

```bash
aws lambda get-durable-execution-history --durable-execution-arn <arn> --include-execution-data \
  | grep -E "policy_denial|whole_order_cap"
```

The match is the saved step result, for example `"policy_denial":{"t":"m","v":{"message":{"t":"s","v":"Denied by policy (operator: whole_order_cap)"},"action_name":{"t":"s","v":"refund"}}}`, next to the `deciding_rules_by_layer` entry that names operator rule `whole_order_cap` and author rule `baseline`.

### 5. Verify the policy is the one you meant

- The `[POLICY] deny` line names the layer and the rule id (`operator: whole_order_cap`). If it says `author:`, the procedure's own `Policy` block decided; if there is no line and the third refund ran, the cap was not loaded. Check `TACTUS_OPERATOR_POLICY_PATH` as in step 2. A path that names no file stops the function instead of running without the policy.
- Start a second run on another order (`{"order_id": "B200"}`). It makes its own two refunds: the cap is per order.
- Run `tactus policy explain 07-policy/07-refunds-across-an-approval.tac --policy 07-policy/policies/whole-order-refund-cap.dw` and read the rules back in English.

### 6. The trap: a paused run keeps the old policy

Deploy a looser copy of the policy that allows three refunds, start a run for order `C300`, and wait until it pauses at the approval. Then tighten the policy by redeploying with the shipped file:

```bash
sed 's/20000 <= sum/30000 <= sum/' ../../07-policy/policies/whole-order-refund-cap.dw > /tmp/loose-refund-cap.dw
cdk deploy TactusDurableLongRunning -c operator_policy_file=/tmp/loose-refund-cap.dw
aws lambda invoke --function-name "${FUNCTION_NAME}:live" --invocation-type Event \
  --cli-binary-format raw-in-base64-out --payload '{"order_id": "C300"}' response.json
cdk deploy TactusDurableLongRunning -c operator_policy_file=../../07-policy/policies/whole-order-refund-cap.dw
```

Approve the paused run. A fresh run on the new policy refuses its third refund. The paused run does not: it is pinned to the function version it started on, and that version holds the old policy file, so its third refund goes through and `refunds_made` is `3`. There is no error and no policy-changed message, because the check for a changed policy covers one function version, not a redeploy. Observed: the paused run for `C300` finished with `{"last_refund_result": "Refunded 10000 cents on order C300", "approved": true, "refunds_made": 3}`, while a fresh run for `D400` on the new version ended with `Denied by policy (operator: whole_order_cap)` and `refunds_made` 2.

Before you tighten a policy, list the runs in flight and stop those that should not resume under the old rules:

```bash
tactus durable runs --function "$FUNCTION_NAME" --alias live
tactus durable stop-runs --function "$FUNCTION_NAME" --older-than-alias
```

`runs` shows each running or paused execution, the version it will resume on, and whether that is the alias's current version. `stop-runs --older-than-alias` stops the others after asking. Stopping them also lets CloudFormation delete the old function version; otherwise the deploy waits in `UPDATE_COMPLETE_CLEANUP_IN_PROGRESS` (see [Redeploying while executions are in flight](#redeploying-while-executions-are-in-flight)). With one run left paused on the old version, CloudFormation retried deleting the version three times over about 37 minutes, each attempt failing with `NotStabilized`, and then finished as `UPDATE_COMPLETE` with the old version left outside the stack. When the paused run finished during cleanup, cleanup completed about 2.5 minutes later.

`runs` printed `"alias": "live", "current_version": "4"` and a run with `"status": "RUNNING", "version": "3", "on_current_version": false`, then: `1 run(s) will resume on an older version, under that version's policy, not the current one.` `stop-runs` asked `Stop these 1 execution(s)? [y/N]` and printed `Stopped <execution id>`.

When you are done, run `git checkout function/procedure.tac` and `cdk destroy TactusDurableLongRunning`. Stop every durable execution first. If you created a bootstrap stack just for the test, its container repository must be emptied before the toolkit stack can be deleted, as well as its S3 bucket.

## Options for every stack

These context options apply to every stack in this app:

| Option | Meaning |
| --- | --- |
| `stack_name_prefix` | Put in front of every stack name so the resources are easy to recognize in the console and the bill: `-c stack_name_prefix=acc-dogfood-` deploys `acc-dogfood-TactusShortRunDesk`. It must start with a letter and contain only letters, digits and hyphens, and the longest resulting stack name (prefix, `TactusDurableLongRunning`, suffix) must be at most 128 characters; synthesis fails with a message naming the option otherwise. It combines with `stack_name_suffix`. The `stacks` option still takes the unprefixed names. Pass the same value to `cdk deploy` and `cdk destroy`, and name the stack with its prefix there (`cdk deploy acc-dogfood-TactusShortRunDesk`). |
| `stack_name_suffix` | Appended to every stack name, so `-c stack_name_suffix=Test1` deploys `TactusShortRunDeskTest1`. Use it to run a second copy beside the first, and pass the same value to `cdk destroy`. Prefix and suffix do the same job; the prefix groups stacks by owner or purpose, the suffix numbers copies. |
| `bootstrap_qualifier` | The qualifier of a customized `cdk bootstrap --qualifier <value>`. Without it the stacks use the default qualifier `hnb659fds`. When you delete a bootstrap you made for testing, remember that deleting its toolkit stack leaves the staging S3 bucket behind: empty and delete that bucket by hand. |
| `stacks` | A comma-separated list of the stacks to create, from `TactusDurableLongRunning`, `TactusEventDrivenDesk` and `TactusShortRunDesk`. Default `all`. Pass it as `-c stacks=TactusShortRunDesk` so that synthesizing and deploying touches only that stack's image instead of all three. |
| `operator_policy_file` | Path to a Dogwood operator policy file on your machine. It is baked into the image as `/var/task/operator_policy.dw` and the function gets `TACTUS_OPERATOR_POLICY_PATH` pointing at it, so the operator layer is enforced in addition to the procedure's own policy. It needs Tactus 0.55.0 or newer, whose Lambda handlers read that variable. |

## Tear down

```bash
cdk destroy TactusDurableLongRunning
```

This removes the functions, the endpoint, the approver user pool, the approvals table and the log groups. It does not delete your OpenAI secret.

If an execution is still running or waiting when you destroy, CloudFormation can fail deleting the function version ("Exceeded attempts to wait") and leave the stack in `DELETE_FAILED`. Stop every running execution first with `aws lambda stop-durable-execution --durable-execution-arn <arn>`. If the stack is already stuck, stop the executions, then run `cdk destroy` again; if it still fails, delete the stack from the CloudFormation console and choose to retain the function resource, then delete the function by hand.

## Run the tests

```bash
pip install -r requirements-dev.txt
python -m pytest tests
cdk synth
```

The tests synthesize both stacks and check the templates (durable configuration, roles, alias, endpoint, queues, table, rules, outputs), and they exercise the approval forwarder, the event forwarder and the outbound sender against stubbed clients. Four of the event forwarder tests also run the real adapter against its in-memory store, and are skipped unless a Tactus version containing the reactive adapter is importable.

## What has and has not been verified

Verified on real AWS (account deployed with `cdk deploy`, region us-east-2, 9 December 2026):

- `cdk bootstrap`, `cdk deploy` and the container image build (Python 3.13 base, `tactus[aws-durable]` installed from PyPI). The stack deploys in about 75 seconds after the image is pushed.
- The Lambda container runtime accepts the module-level `handler` of `tactus.adapters.aws_durable.lambda_handler`, and the durable decorator works inside the image.
- Invoking `${FUNCTION_NAME}:live` asynchronously starts a durable execution, and `list-durable-executions-by-function` shows it (with the bare function name, not the alias).
- The approval pause: the execution saves a callback, writes the `Durable approval requested: callback_id=...` line to CloudWatch in JSON log format, and stops. Its history shows `CallbackStarted` and then no invocation until the answer arrives.
- A real `POST /callbacks/<callback_id>` with the shared bearer token (the earlier run, before Cognito sign-in replaced it; the Cognito path is in the next section) returns 200 and resumes the execution. Without the token it returns 401, with a body that is not JSON 400, with a made-up id 400, and for an answered callback 410.
- The timed wait (`Procedure.defer`): the history shows `WaitStarted`, then no Lambda invocation for the 2 minutes 40 seconds of the wait, then `WaitSucceeded` and `ExecutionSucceeded` with `{"approved": true, ...}`.
- The callback timeout path: with a 45 second approval timeout and no answer, the history shows `CallbackTimedOut`, and the procedure finishes with its `default` (`approved` false) without reaching the timed wait.
- Each resume replays the procedure body (the workflow function starts again), but the approval callback is created only once per execution.

The approvals page and Cognito sign-in were verified on real AWS on 9 December 2026 (a second deployment, us-east-2). That run used a copy of `procedure.tac` without the drafting agent, because the OpenAI key available for the test was rejected by OpenAI (`AuthenticationError: Incorrect API key`), so **the model step was not exercised in this run**; the earlier run below covers it.

- A user created with `admin-create-user` and a temporary password is in `FORCE_CHANGE_PASSWORD`. `InitiateAuth` with the temporary password returns the `NEW_PASSWORD_REQUIRED` challenge, `RespondToAuthChallenge` sets the new password and returns tokens, and the temporary password no longer works afterwards. Those are the same Cognito calls the page makes, and I ran them with the AWS CLI. I did not type the password into the page's sign-in form (no browser automation was available on that machine), so the form's own wiring is covered only by reading the code.
- The durable execution paused at `Human.approve`, and the notice was written to DynamoDB (`status` pending) and listed by `GET /requests`.
- With a real Cognito access token as the bearer token, the page listed the request and Approve completed the callback: the execution went to `SUCCEEDED` with `{"approved": true, ...}`, and the request showed `answered` with `answered_by` holding the username and email and the answer `{"approved": true}`.
- The `curl` path with a Cognito access token worked the same way (200, execution succeeded). Answering again returned 410, a body that is not JSON 400, and a made-up id 400.
- No token and a made-up token returned 401 for `POST /callbacks/...` and for `GET /requests`. After `admin-user-global-sign-out`, the previously valid token returned 401.

Running it for real found two bugs in the page and endpoint, both fixed with tests:

- The page matched `request_type` `"approve"`, but Tactus sends `"approval"` for `Human.approve`. Real approvals showed a raw JSON box instead of Approve and Deny.
- The page percent-encodes the callback id, and real ids are base64 with `/`, `+` and `=`. The function URL passes `%2F` and `%3D` through unchanged, so the forwarder returned 404 for every answer sent from the page. It now decodes the path first. (`curl` with the raw id worked all along.)

The real model step was verified too, with the deployed `procedure.tac` and the `gpt-6-luna` model through the key in Secrets Manager:

- The drafting agent step ran once (`00000_agent_drafter_turn` appears once in the execution history, taking about 3 seconds), the execution paused at the approval, and after the approval callback and the timed wait it succeeded with `{"approved": true, "announcement": "Version 2.0 is now available. Explore the latest release today."}`.
- The procedure body ran again on every resume (three invocations in total), but the saved agent step was reused: the history has no second agent step, and the model was called once per execution.

Running it for real found a bug in the example itself, now fixed: the agent had the `done` tool, which made the turn's `output` empty (the announcement came back as `"nil"`), and then, because the procedure's own output schema applied to the agent, `output` was a table. The agent now declares its own `output = { announcement = ... }` and the procedure reads `output.announcement` (the specifications still pass with `--mock`).

Not verified against real AWS:

- The drafting agent step with a real model, and that a replay does not call the model again (checkpointing of the agent step is tested locally in the Tactus repository, not on AWS).
- Weeks-long executions, and what happens at AWS's operation and time limits.
- Costs beyond the observation that each invocation of the idle execution billed well under a second.

The default `tactus[aws-durable]` requirement only works once a Tactus release contains the durable adapter.

## Event-driven mode: the reactive refund desk

Imagine the support inbox of a small shop that must answer refund requests, escalate urgent messages, send a digest each morning, and raise an alarm if the mail feed goes quiet. You do not want a server polling all day. `TactusEventDrivenDesk` runs [`09-reactive-procedures/01-reactive-refund-desk.tac`](../../09-reactive-procedures/README.md), unchanged, as one long-lived Lambda durable function that costs nothing while it waits. The `.tac` file has no AWS in it. The design is explained in the Tactus guide, [Reactive procedures on Lambda](https://github.com/AnthusAI/Tactus/blob/develop/docs/DURABLE_LAMBDA.md#reactive-procedures-on-lambda).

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

The image is built from the repository root, so run the CLI from here but Docker receives only the `.tac` files of chapters 08 and 09, the forwarder sources and the two Dockerfiles (see `.dockerignore` at the repository root). Put your own procedure in one of those chapter folders and it is included without editing `.dockerignore`.

```bash
cd deploy/aws-cdk
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
cdk bootstrap
cdk deploy TactusEventDrivenDesk \
  -c tactus_requirement="tactus[aws-durable]>=0.55.0" \
  -c openai_secret_id=<name of your Secrets Manager secret holding the OpenAI key>
```

Context options (`-c name=value`):

| Option | Meaning |
| --- | --- |
| `tactus_requirement` | The pip requirement installed into the image. Default `tactus[aws-durable]>=0.55.0`, from PyPI. Release 0.55.0 carries the durable, reactive and short-run code together. |
| `openai_secret_id` | Name of a Secrets Manager secret whose plain-text value is the OpenAI API key. The function reads it itself at cold start (`TACTUS_MODEL_KEY_SECRET_ID`), so the key never appears in the function configuration or the template. Without it, the function has no model key. |
| `fifo_inbound_queue` | `true` makes the inbound queue FIFO, with content-based deduplication, when you need strict ordering. Senders must then set a message group id. The forwarder stops a FIFO batch at the first failure so order is kept. Default `false`. |
| `fifo_outbound_queue` | `true` makes the outbound queue FIFO. The adapter sets the message id as the deduplication id and the channel as the group id. Default `false`. |
| `heartbeat_enabled` | `false` creates the heartbeat rule disabled. Do this to watch the `mail_feed_went_quiet` silence rule fire after 15 minutes. Default `true`. |

### Start the execution

Start exactly one execution per inbox. A stable execution name makes a second start return the same execution ARN instead of creating a duplicate consumer (on real AWS the asynchronous second invoke answered 202 with the existing execution, and only one execution existed). The stack prints the whole command as the `StartExecutionCommand` output:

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
aws lambda list-durable-executions-by-function --function-name <FunctionName>
```

The refund event above produces a reply on the outbound queue. The outbox paces the `email` channel at one message per minute, so allow a minute. Then read the sender's log:

```bash
aws logs tail "$(aws cloudformation describe-stacks --stack-name TactusEventDrivenDesk \
  --query "Stacks[0].Outputs[?OutputKey=='OutboundSenderLogGroupName'].OutputValue" --output text)" --since 10m
```

You should see a line such as `Outbound message channel=email id=refund-reply-m-1041 to=ada@example.org body=Thanks for writing. We have started your refund and will confirm shortly.` Messages the sender cannot read, and inbound messages that failed five times, are in the dead-letter queues.

### Stop and tear down

Ask the execution to finish with the stop command, which sets the stop flag and wakes an idle execution so it sees the flag, then wait for it to return its summary:

```bash
tactus durable status --table <InboxTableName> --inbox-id refund-desk
tactus durable stop --table <InboxTableName> --inbox-id refund-desk
```

Do not set the flag with `DynamoDbReactiveStore.request_stop()` alone: that writes the flag but does not wake an idle execution, so nothing happens until the next event. `tactus durable outbox` lists what the desk sent (`--denied` shows only messages a policy denied). The stop flag stays in the table. Before starting a new execution on the same inbox, run `tactus durable clear-stop --table <InboxTableName> --inbox-id refund-desk`, and start it with a new `--durable-execution-name`. The new execution counts what earlier executions on the inbox did, so a restart does not reset the three-messages-a-day limit (with a Tactus release after 0.55.0; 0.55.0 starts each execution's policy history empty): starting again with the name of a finished execution returns 202 and the old finished execution, so nothing new runs. If you tear the stack down while the execution is still running, stop it first with `aws lambda stop-durable-execution --durable-execution-arn <arn>`: on real AWS, `cdk destroy` otherwise fails deleting the function version ("Exceeded attempts to wait") and leaves the stack in `DELETE_FAILED`. Then:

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

Verified on real AWS (`cdk deploy TactusEventDrivenDesk`, us-east-2, 9 December 2026, Tactus installed from a pre-release branch that became 0.55.0):

- The stack deploys: image build, DynamoDB table, both queues, both EventBridge rules, the forwarder and the sender.
- The container runtime resolves the module-level `handler` of `reactive_lambda_handler`, and the reactive execution starts under the stable name `refund-desk-main`. Starting it a second time returned the same execution ARN, and only one execution existed.
- A message sent to the inbound SQS queue, and an event sent to the default bus with source `tactus.demo`, each reached the forwarder (sent within a second of each other) and were stored in the inbox table. One real `SendDurableExecutionCallbackSuccess` woke the idle execution (`CallbackSucceeded` on `reactive_wake_00000`), and it then handled both events in the same invocation with observe, handler and outbox-drain steps for each. A wake caused by a single event arriving alone was not tested separately.
- Both events produced a policy-approved reply on the outbound queue, and the sender logged `Outbound message channel=email id=refund-reply-m-1041 ...` and, a minute later (the email channel is paced at one message per minute), `refund-reply-m-1042`.
- Between events the execution registers a wake callback and stops. Its 60 second idle timeout fired as `CallbackTimedOut`, the execution ran one short invocation, and registered the next wake.

Not verified against real AWS:

- The heartbeat and the 15 minute `mail_feed_went_quiet` silence rule, the FIFO queue options, and the dead-letter queues.
- A durable execution reaching AWS's time or operation ceilings, and costs over days.

## Short-run mode: the support agent on plain Lambda

`TactusShortRunDesk` runs [`08-reactive-agents/01-short-run-support-agent.tac`](../../08-reactive-agents/README.md), unchanged, as a reactive agent made of short runs. There is no function that stays alive. Each email, and each one-minute clock tick, starts one ordinary Lambda invocation that loads the session from DynamoDB, handles the event, saves the session and exits. The concepts are explained in the Tactus guide, [Reactive agents from short runs](https://github.com/AnthusAI/Tactus/blob/develop/docs/REACTIVE_AGENTS.md#plain-lambda). It is not a durable function, so it needs no durable-function region.

### What gets deployed

| Resource | Purpose |
| --- | --- |
| Lambda function (container image) | Runs one short run per message with `tactus.session.lambda_handler.handler`. Batch size 1, timeout 5 minutes. |
| SQS FIFO queue and dead-letter queue | Events for one session are grouped by `MessageGroupId`, so the session handles one event at a time. A message that fails three times moves to the dead-letter queue. The visibility timeout is 6 minutes, just above the function's 5-minute timeout, so a bad message reaches the dead-letter queue about 18 minutes after it arrives. Until then it blocks that session's group. |
| DynamoDB table | The session: `State`, the agent's saved conversation, and the policy history. |
| EventBridge Scheduler schedule | Puts a tick on the queue every minute: `{"session_id": "support-desk", "input": {"kind": "tick"}, "scheduled_time": "<time>"}`. The queue has content-based deduplication on (a Scheduler target cannot set a deduplication id), so each tick body carries its own scheduled time to stay unique. |

Stack outputs: `FunctionName`, `FunctionAliasArn`, `SessionTableName`, `SessionIdentifier` (`support-desk`), `EventQueueUrl`, `DeadLetterQueueUrl`, `FunctionLogGroupName`.

The queue feeds the function's `live` alias, which points at a published version, not at `$LATEST`. A deploy updates the function's code and its settings in two separate calls; a run that started between them could get the new settings with the old image (in testing, an operator policy path the old image did not have) and fail. A version holds code and settings together, and the alias moves to the new version in one step. A message whose run fails is retried after 30 seconds (`TACTUS_RETRY_DELAY_SECONDS`) instead of after the queue's six-minute visibility timeout, so one failure does not hold the session for six minutes. The 30-second retry needs a Tactus release after 0.55.0.

### Prerequisites

Install Tactus 0.55.0 or newer from PyPI (`tactus[aws]>=0.55.0`): it has the short-run host, the durable and reactive adapters, the `tactus durable` commands and the operator-policy handler support, all together. The first cold start of a function takes about ten seconds to initialize and 20 to 36 seconds before the first agent step, so the first event after a quiet period is slow.

Pin an exact version for repeatable builds, for example `-c tactus_requirement="tactus[aws]==0.55.0"`. Docker caches the `pip install` layer by the requirement text, so an unpinned range reuses the old build even after a newer release exists. Run only one `cdk deploy` per account at a time on one machine, because parallel deploys share one Docker registry login and can break each other's image pushes.

Docker must be running, because CDK builds the container image. The CDK CLI must be at least as new as the `aws-cdk-lib` in `requirements.txt`: an old CLI stops with "Cloud assembly schema version mismatch", and `npx aws-cdk@2 ...` always works. The account and region must be bootstrapped (`cdk bootstrap`). The first deploy takes about ten minutes, mostly building and pushing the image; CloudFormation itself takes about 90 seconds.

### Deploy

The agent uses OpenAI, so store the key in Secrets Manager once, as for the other stack (`aws secretsmanager create-secret --name tactus/openai-api-key --secret-string file:///dev/stdin`), then:

```bash
cd deploy/aws-cdk
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cdk deploy TactusShortRunDesk -c openai_secret_id=tactus/openai-api-key
```

The function reads the secret itself when a cold start begins (`TACTUS_MODEL_KEY_SECRET_ID`), so the key never appears in the function configuration or the CloudFormation template. Context values: `openai_secret_id` as above, `stack_name_prefix`, `stack_name_suffix` and `bootstrap_qualifier` (see [Running several copies](#options-for-every-stack)), `tactus_requirement` (a pip requirement for Tactus, default `tactus[aws]`; use `git+https://...` to test an unreleased branch), and `ticks_enabled` (`false` to stop the schedule).

### Send events

```bash
QUEUE_URL=$(aws cloudformation describe-stacks --stack-name TactusShortRunDesk \
  --query "Stacks[0].Outputs[?OutputKey=='EventQueueUrl'].OutputValue" --output text)

aws sqs send-message --queue-url "$QUEUE_URL" \
  --message-group-id support-desk --message-deduplication-id m-1 \
  --message-body '{"session_id": "support-desk", "input": {"kind": "email", "id": "m-1", "from": "ada@example.org", "subject": "Refund please", "body": "Order A100 arrived broken."}}'

aws sqs send-message --queue-url "$QUEUE_URL" \
  --message-group-id support-desk --message-deduplication-id m-2 \
  --message-body '{"session_id": "support-desk", "input": {"kind": "email", "id": "m-2", "from": "ada@example.org", "subject": "Any news?", "body": "Did you refund my order?"}}'
```

The handler adds `now_epoch` from the Lambda's clock. Always send `--message-group-id` equal to the session id, and use the event's own id as the deduplication id.

### Watch it work

```bash
aws logs tail "$(aws cloudformation describe-stacks --stack-name TactusShortRunDesk \
  --query "Stacks[0].Outputs[?OutputKey=='FunctionLogGroupName'].OutputValue" --output text)" --follow
```

The function logs about forty lines of runtime steps per run; filter for the result with `--filter-pattern outcome`. Each run logs `session support-desk outcome: {...}` with the agent's reply. The second reply refers to the first email, because the session kept the conversation. Stop sending email, and after fifteen minutes the next tick logs an `alarm` outcome, once. The saved session is two items in the table, `session#support-desk` / `metadata` and `session#support-desk` / `policy`.

### Tear down

```bash
cdk destroy TactusShortRunDesk
```

### Limits and assumptions

- One DynamoDB item holds the whole session and is limited to 400 KB. The default of 100 saved messages per agent fits chat-sized messages.
- Delivery is at least once. The procedure ignores an email id it has already handled.
- The reply is logged, not delivered. A real host sends it from the outcome, for example by putting it on an outbound queue.
