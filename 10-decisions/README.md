# Decisions

Imagine a support inbox. Before a drafted reply goes out, you want to know one thing: is it safe to send? You could ask a general-purpose model and parse its answer, but then "yes", "Yes, mostly" and "I believe so" all need handling, and when you ask how sure it is, the number it gives means nothing in particular. What you want is a yes or no with a probability you can put a threshold on, and an honest "not sure" when the case is close.

A decision model does that. You give it some evidence (a message, a record, a conversation) and a set of closed questions, and it returns one calibrated answer per question: a probability for a yes or no question, one of your options for a choice, a level on your scale for a score. It does not write text. In Tactus, a `Decision` block declares the questions once, and calling it sends the evidence and every question in a single request.

These examples need a Tactus release that includes `Decision`. It is on the Tactus branch `claude/project-thread-9jia04` and has not been released yet, so the released Tactus on PyPI cannot run this chapter.

## What You'll Learn

- Declaring a `Decision` with `question.yes_no`, `question.choice` and `question.score`
- Turning a number into a three-way verdict with thresholds, so "unsure" is its own branch
- Sending the unsure cases to a person with `Human.approve`
- Letting policy refuse an action unless a decision passed first
- Adding questions when the decision is called, and passing evidence as named parts
- Using a decision as a cheap first step that decides whether an agent runs at all
- Testing all of it with `Mocks` and specifications, with no model and no API key

## Examples

Every example declares its answers in `Mocks` and runs its specifications with `--mock`, so none of them needs an API key.

`tactus run` also uses the declared mock, like any other mock; the tell is `last_call().model == "mock"` and zero tokens. To ask the real provider from one of these files, pass `--real <decision name>` for one decision or `--real-all` for all of them. Real runs need `TYPESAFE_API_KEY` (examples 01 to 04 and 06 use Typesafe's `jev-1.14.0`) or `OPENAI_API_KEY` (example 05 uses OpenAI's `gpt-6-luna`, and so does the agent in example 06). Changing provider is two lines in the block, `provider` and `model`; nothing else in the procedure changes.

Like every `tactus run`, these commands want Docker unless you add `--no-sandbox`. See [TRUST_AND_FIT.md](../TRUST_AND_FIT.md) before running a procedure you did not write.

### 01-hello-decision.tac

One yes or no question about a customer's message: do they want to cancel? Two thresholds, `yes_above` and `no_below`, turn the probability into a verdict of "yes", "no" or "unsure". Start here to see the shape of a `Decision` block, its mock, and the specification steps that set and check answers.

```bash
tactus run 10-decisions/01-hello-decision.tac --param message="Please cancel my subscription"
tactus test 10-decisions/01-hello-decision.tac --mock
```

### 02-triage-in-one-call.tac

Three questions about one support message, answered in one request: a yes or no (is this a refund request?), a choice (which queue?) and a score (how urgent?). The procedure reads each kind of answer, sends low-confidence routing to a person's queue instead of guessing, and uses `triage.last_call()` to report which model answered and how many questions were asked.

```bash
tactus run 10-decisions/02-triage-in-one-call.tac --param message="I was charged twice and I need this fixed today"
tactus test 10-decisions/02-triage-in-one-call.tac --mock
```

### 03-unsure-goes-to-a-person.tac

A check on a drafted reply with three branches: a clear yes is sent, a clear no is held, and an unsure answer pauses the run and asks a person with `Human.approve`. The mock's answers depend on the evidence, and the specifications cover the person approving and the person rejecting.

```bash
tactus run 10-decisions/03-unsure-goes-to-a-person.tac --param draft_reply="We are looking into it and will write back soon."
tactus test 10-decisions/03-unsure-goes-to-a-person.tac --mock
```

### 04-decision-guards-an-action.tac

The same check, enforced by policy instead of by an `if`. A rule forbids `send_reply` unless `reply_check` answered `safe_to_send` with the verdict "yes" in the last five minutes. The procedure is careless on purpose and tries to send everything; the runtime refuses the sends that did not pass, and an unsure answer is not a pass. Read [07-policy](../07-policy/) first if policy is new to you.

```bash
tactus run 10-decisions/04-decision-guards-an-action.tac --param draft_reply="We guarantee a refund today."
tactus policy schema 10-decisions/04-decision-guards-an-action.tac
tactus test 10-decisions/04-decision-guards-an-action.tac --mock
```

### 05-run-time-questions.tac

A team's house rules for replies change more often than the procedure does. This example declares one question in the block, builds one yes or no question per house rule when the procedure runs, and adds them to the call. The evidence is a table of named parts (the reply and the customer's account), and the mock answers differently when the reply contains a promise.

```bash
tactus run 10-decisions/05-run-time-questions.tac --param reply="We guarantee a refund by Friday."
tactus test 10-decisions/05-run-time-questions.tac --mock
```

### 06-decision-gates-an-agent.tac

A shared inbox receives thank-you notes and out-of-office replies along with real questions. One yes or no question decides whether a message needs an agent at all, and only a confident "no" skips it: when the gate is unsure, the agent still runs. The decision uses its mock under `tactus run`; the agent has no mock outside the specifications, so a run that reaches the agent needs `OPENAI_API_KEY`.

```bash
tactus run 10-decisions/06-decision-gates-an-agent.tac --param message="I am out of the office until Monday."
tactus test 10-decisions/06-decision-gates-an-agent.tac --mock
```

## When to use a decision, an agent, or Classify

| You need | Use |
| --- | --- |
| A yes or no, a category or a rating, with a number you can put a threshold on | `Decision` |
| Many checks on the same evidence in one request | `Decision` |
| A check whose answer gates an action in policy | `Decision` |
| Written text, a plan, tool calls, or a multi-step conversation | `Agent` |
| A category from a general model when you have no decision model key | `Classify` (see [02-classification](../02-classification/)) |

## Key Concepts

**Question**: Built with `question.yes_no`, `question.choice` or `question.score`. The first value is the instruction the model judges against the evidence. `question.box` and images in evidence are not available.

**Answer**: One entry per question, under the question's name. A yes or no answer has `probability`; a choice has `choice`, `confidence` and `probabilities`; a score has `score`, `level`, `confidence` and `probabilities`.

**Threshold and verdict**: `yes_above` and `no_below` on a yes or no question, `unsure_below` on a choice or score. A question with a threshold gets a `verdict`, and "unsure" is one of its values. Choose thresholds from labelled examples, and re-check them when you change `model`.

**Evidence**: The first value of the call: a string, a table of named parts, or a conversation. Evidence goes to the provider and is not written to the checkpoint, the policy history or the run log.

**Mocks**: A mocked value is the short form of an answer: a probability for a yes or no question, an option name for a choice, a level name or a number for a score. Tactus applies the declared thresholds, so `verdict` is computed the same way as for a real answer. Mocks test your procedure's logic around the answers. They do not test the questions; for that, run with a key.

**Policy**: Every `Decision` is a policy action named after it. Policy records each declared question's answers, and a rule can require them before another action runs. Questions added at call time are not recorded, so declare a question in the block when a rule depends on it.

The full guide is `docs/DECISIONS.md` in the Tactus repository.
