# Reactive Procedures

> Most reactive agents are better built from short runs, one run per event, with no process that stays up. That is the previous chapter, [Reactive Agents](../08-reactive-agents/README.md). This chapter shows the always-on option: one procedure that stays running and declares the rules it waits on, which you choose when you run and watch the process yourself or want rules you can inspect and dry-run.

Imagine the support inbox of a small shop. Most days nobody notices it. Refund requests need a polite reply, a message with the word "lawyer" in it needs a person's attention within the hour, and every Monday morning the support lead wants a count of everything nobody answered. And if the mail feed itself goes quiet, someone should find out before the customers do. Nobody wants a program polling an inbox all day, and nobody wants to pay for a server that mostly waits.

A reactive procedure is the Tactus answer. Instead of running once and returning, it declares what it waits for: events that arrive, timers that fire, and silence that lasts too long. Each rule has a handler. Replies leave through an outbox that paces them and asks the policy before every send. The procedure has no loop, no queue client and no scheduler in it, and it has no cloud in it either.

The same file runs from the command line, inside a Python service, and as a long-lived AWS Lambda durable function that costs nothing while it waits. The concepts are explained in the Tactus guide, [Reactive Procedures](https://github.com/AnthusAI/Tactus/blob/develop/docs/REACTIVE_PROCEDURES.md).

## What You'll Learn

- Declaring an `Inbox` of event sources, with deduplication and an archive for events no rule wants
- Matching events with `On.event` rules and handing replies to an `Outbox` with its own pacing
- Scheduled work with `On.timer`, and alarms for missing events with `On.silence`
- Policy on outgoing messages, such as a daily send limit, written next to the procedure
- Running the same unchanged file on AWS, fed by SQS and EventBridge

## Examples

The example runs its specifications with `--mock`, so it needs no API key and no AWS account. It uses no model at all.

### 01-reactive-refund-desk.tac

A support desk. Refund requests get a reply through the outbox, a short list of urgent senders is escalated to the duty manager, and every event no rule matches is archived. A timer sends a digest of the archived events each morning, and a silence rule raises the alarm if the heartbeat stops for fifteen minutes. The policy allows at most three outbound messages a day and holds all outbound traffic for five minutes after an event from an untrusted source.

```bash
tactus run 09-reactive-procedures/01-reactive-refund-desk.tac --reactive --name support-desk --no-sandbox
tactus send support-desk '{"source": "email", "id": "m-1041", "subject": "Refund please", "from": "ada@example.org"}'
tactus test 09-reactive-procedures/01-reactive-refund-desk.tac --mock
```

This file is a byte-for-byte copy of [`examples/86-reactive-refund-desk.tac`](https://github.com/AnthusAI/Tactus/blob/develop/examples/86-reactive-refund-desk.tac) in the Tactus repository. A test in `deploy/aws-cdk/tests` checks that the copy has not drifted.

Running with `--no-sandbox` means the procedure runs without a container; only run files you trust that way. See [TRUST_AND_FIT.md](../TRUST_AND_FIT.md).

## Running it on AWS

The [`deploy/aws-cdk/`](../deploy/aws-cdk/README.md) directory contains a second CDK stack, `TactusEventDrivenDesk`, that runs this exact file as a Lambda durable function. Messages sent to an SQS queue, and events on an EventBridge rule, are written to a DynamoDB inbox and wake the sleeping function. The replies the outbox approves land on a second queue, where a small Lambda logs them, so the demo needs no email credentials. The deployment lives outside the numbered chapters, so the website does not ingest it.
