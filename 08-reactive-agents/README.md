# Reactive Agents

Imagine the same small shop's support inbox, answered by an agent. A customer writes about a broken order, and the agent refunds it and replies. Two days later the customer writes again, "did you refund my order?", and the agent should know, because it is the same agent that answered the first time. And if the mail feed goes quiet, somebody should find out.

You might expect that agent to be a program that runs all week, waiting. It does not have to be. In Tactus an agent like this is built from **short runs**. Each email, and each tick of a clock, starts one ordinary run of a procedure. The run loads what the agent remembers, handles the event, saves what it should remember, and exits. Runs that share a **session** share the agent's `State`, its conversation history and its policy history, so a series of short runs behaves like one agent that has been working all day.

Nothing here needs a server that stays up, a durable function, or a reactive event loop. The same file runs from the command line, from a small Python host, on plain AWS Lambda, and on Amazon Bedrock AgentCore. The concepts are explained in the Tactus guide, [Reactive agents from short runs](https://github.com/AnthusAI/Tactus/blob/develop/docs/REACTIVE_AGENTS.md), and [Choosing a host and a durability model](https://github.com/AnthusAI/Tactus/blob/develop/docs/CHOOSING_A_HOST.md) says when each option fits.

## What You'll Learn

- Giving a series of runs one memory with `--session`: `State`, conversation history and policy history carry over, and every run starts with fresh checkpoints
- Writing a procedure whose input is one event and whose output is one decision
- Ignoring an event that was delivered twice
- Handling the clock as an event: a tick that raises a silence alarm
- Policy that remembers across runs, such as one refund per order per day
- Running the same unchanged file on AWS, fed by an SQS FIFO queue and a schedule

## Examples

The example runs its specifications with `--mock`, so it needs no API key and no AWS account. The commands that talk to a model use OpenAI.

### 01-short-run-support-agent.tac

A support agent. An email is answered by an agent that can refund an order, and a clock tick raises an alarm when no email has arrived for fifteen minutes. The procedure ignores an email id it has already handled, and its policy allows one refund per order in any 24 hours, across every run.

Handle two emails and a clock tick as three short runs of one session:

```bash
tactus run 08-reactive-agents/01-short-run-support-agent.tac --session support-desk \
  --param kind=email --param id=m-1 --param from=ada@example.org \
  --param subject="Refund please" --param body="Order A100 arrived broken." --param now_epoch=1700000000

tactus run 08-reactive-agents/01-short-run-support-agent.tac --session support-desk \
  --param kind=email --param id=m-2 --param from=ada@example.org \
  --param subject="Any news?" --param body="Did you refund my order?" --param now_epoch=1700000300

tactus run 08-reactive-agents/01-short-run-support-agent.tac --session support-desk \
  --param kind=tick --param now_epoch=1700003600
```

The second run answers from the first run's conversation. The third raises the silence alarm, because 3,300 seconds passed with no email, and it raises it only once. Run the specifications without a model:

```bash
tactus test 08-reactive-agents/01-short-run-support-agent.tac --mock
```

This file is a byte-for-byte copy of [`examples/87-short-run-support-agent.tac`](https://github.com/AnthusAI/Tactus/blob/develop/examples/87-short-run-support-agent.tac) in the Tactus repository. That repository also holds a small local host, `examples/short-run/local_host.py`, that sends events and clock ticks to the agent one at a time.

## Running it on AWS

The [`deploy/aws-cdk/`](../deploy/aws-cdk/README.md) directory contains a CDK stack, `TactusShortRunDesk`, that runs this exact file on plain Lambda. Messages on an SQS FIFO queue, grouped by session, start one short run each, a DynamoDB table keeps the session, and an EventBridge schedule sends the clock tick every minute. The same file also deploys to AgentCore with `tactus agentcore deploy --short-run-session`, as the Tactus guide describes. The deployment lives outside the numbered chapters, so the website does not ingest it.
