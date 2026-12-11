# Policy

Imagine you give an AI agent a refund tool and an email tool. Most of the time it behaves. Then one day a customer talks it into refunding the same order three times, or it emails a note to someone outside the company. A prompt that says "please don't" is a request, not a guarantee.

A policy is a guarantee. It is a short list of rules, checked by the Tactus runtime before every action, that say what is allowed. The rules are written in [Dogwood](https://github.com/dogwood-policy/dogwood), a policy language that can also remember what already happened: "no second refund on the same order within 24 hours", "no email until a person approved it in the last hour", "at most three emails in ten minutes". A denied action never runs, and the agent is told why.

Policy is enforced inside the Tactus runtime, so it applies whether or not you run in the Docker sandbox. It requires Tactus 0.54.0 or later; these examples are verified against 0.56.0.

Policy narrows what an agent and procedure code may do, but it runs in the same process as the procedure. It is a guardrail, not containment of hostile code: run procedures you do not trust in the Docker sandbox. See [TRUST_AND_FIT.md](../TRUST_AND_FIT.md) for the trust model, a threat model summary and when Tactus might not be the right tool.

## What You'll Learn

- Writing a `Policy([[ ... ]])` block next to your procedure, the way `Specification` holds your tests
- Letting an operator add a second policy file with `--policy`, where both policies must allow an action
- Rules that remember: counting events over a time window, adding up amounts over a time window, requiring an approval first, blocking an action after something else happened
- Keeping that memory across a pause, even when the run resumes later in another process
- Governing what procedure code does directly: file writes, direct tool calls, model calls
- Testing policy with ordinary specifications, with no model and no API key

## Examples

Every example runs its specifications with `--mock`, so none of them needs an API key. To run one for real, set `OPENAI_API_KEY`; they use `gpt-6-luna`.

### 01-policy-on-tool-calls.tac

A greeter agent with two tools. The policy permits everything by default, forbids `send_email` outright, and forbids a second `say_hello` within an hour. Start here to see the shape of a policy and how the specifications assert on it ("the send_email tool call should be denied by policy rule ...").

```bash
tactus run 07-policy/01-policy-on-tool-calls.tac --param name=Ryan
tactus test 07-policy/01-policy-on-tool-calls.tac --mock
```

### 02-operator-policy.tac

The author of a support procedure allows one refund per order. The person who runs it, the operator, keeps a separate file, `policies/refund-limits.dw`, that caps every refund at 100 and bans wire transfers. The operator never edits the procedure. A refund runs only when both policies allow it, and the denial message names which layer said no.

```bash
tactus run 07-policy/02-operator-policy.tac --policy 07-policy/policies/refund-limits.dw --param amount=5000
tactus test 07-policy/02-operator-policy.tac --mock
```

### 03-approvals-and-limits.tac

A secretary agent that reads notes and sends email. The policy allows only approved models, requires a person's approval before any email, caps email at three per ten minutes, and blocks all email once the agent has read the secrets file. This is the example to read for temporal rules.

```bash
tactus run 07-policy/03-approvals-and-limits.tac --param recipient=ryan@example.com
tactus test 07-policy/03-approvals-and-limits.tac --mock
```

### 04-history-across-a-pause.tac

A daily email limit that still counts the two emails sent before the procedure paused to ask a person a question, even when the run resumes hours later in a different process. Without this, pausing would be a way to reset the limit.

```bash
tactus run 07-policy/04-history-across-a-pause.tac
tactus test 07-policy/04-history-across-a-pause.tac --mock
```

### 05-procedure-code.tac

Policy is not only for agents. Here the procedure itself writes files and calls a tool directly, and the policy lets it write only into `reports/` (a path relative to the procedure's folder; in 0.56.0 `File` is confined to that folder when you run with `--no-sandbox`, and policy rules see paths in that relative form) and notify only addresses at `example.com`. It needs no model at all.

```bash
tactus run 07-policy/05-procedure-code.tac --no-sandbox
tactus test 07-policy/05-procedure-code.tac --mock
```

### 06-whole-order-refund-cap.tac

Example 02 caps each refund. This one caps what a whole order can receive across several refunds. An agent is asked for 300.00 on one order and refunds it in steps. The operator's file, `policies/whole-order-refund-cap.dw`, forbids any single refund above 100.00 and forbids a further refund on an order once the refunds already made on that same order add up to 200.00 or more in the last 24 hours. Another order is counted separately, and a refused refund uses up none of the allowance.

```bash
tactus run 07-policy/06-whole-order-refund-cap.tac --policy 07-policy/policies/whole-order-refund-cap.dw
tactus test 07-policy/06-whole-order-refund-cap.tac --mock
```

Use this shape when the harm is in the total, not in any one call: refunds, credits, payouts, anything where an agent could stay under a per-call limit and still drain an account by repeating itself. The rule is a `sum` over the refund responses that carry the same `order_id` as the request being decided:

```
20000 <= sum refunded_so_far for (refunded_so_far: Long), (t: Timepoint). where (
    formerly within 24h (
        Tactus::Action::"refund"::response{
            input.order_id: context.input.order_id,
            input.amount_in_cents: refunded_so_far
        } && tp(t)
    )
)
```

What Dogwood can and cannot say here (checked with dogwood-aws 1.2.0 and Tactus 0.56.0), so that the example does not promise more than it does:

- **The window is at most 24 hours.** Dogwood rejects a longer `within`, so "the whole order" means the last 24 hours, not the order's lifetime. A refund 25 hours after the others is not counted. For a lifetime cap, enforce it in the refund tool or the system behind it as well.
- **The total can overshoot the cap by less than one refund.** Dogwood does not add inside a comparison, so a rule cannot ask "would this refund take the total past 200.00?". It can only ask "has 200.00 already been refunded?". With a per-refund cap of 100.00, the most an order can receive is 299.99 (199.99 refunded, then one more refund of 100.00). The last scenario in the example shows it. To make the hard maximum exactly M, set the total threshold to `M - per_refund_cap + 1`; here, for a hard maximum of 200.00, use 10001 cents. This is why the per-refund rule belongs beside the total rule.
- **Amounts are whole cents.** `sum` adds `Long` values, not decimals, so the tool takes `amount_in_cents` as a `field.integer`. A `field.number` amount cannot be summed.
- **It counts refunds that returned.** The sum reads `response` events, so a refund that was denied or raised does not count, and a tool that does the refund and then fails would not be counted. Refunds in `error` events cannot be added in the same rule. If your refund tool can fail after acting, make it fail before acting or return the error instead.
- **It counts the history of one run.** The history is kept for a run, across its pauses (see example 07), and for a reactive session across its runs. Two unrelated `tactus run` commands do not share a history.

### 07-refunds-across-an-approval.tac

The same operator file, with no model. The procedure refunds an order twice, asks a person whether to refund it once more, and pauses. After the answer the third refund is denied by `whole_order_cap`, because the two refunds before the pause still count. This is the procedure the [durable Lambda walkthrough](../deploy/aws-cdk/README.md#walkthrough-a-durable-stack-under-an-operator-policy) deploys.

```bash
tactus run 07-policy/07-refunds-across-an-approval.tac --policy 07-policy/policies/whole-order-refund-cap.dw
tactus test 07-policy/07-refunds-across-an-approval.tac --mock
```

## Inspecting a policy

You can check a policy without running anything:

```bash
tactus policy validate 07-policy/03-approvals-and-limits.tac
tactus policy explain 07-policy/03-approvals-and-limits.tac
```

`validate` checks the rules against the procedure's full tool list, and `explain` reads them back in plain English. `tactus policy schema`, `replay` and `export` are also available; see the policy guide in the Tactus documentation.

## Key Concepts

**Author policy**: The `Policy` block inside the `.tac` file. It travels with the procedure.

**Operator policy**: A separate Dogwood file passed with `--policy` or set in configuration. It can only restrict, never relax, what the author allows.

**Temporal rules**: Rules that look back at the run's history, using phrases like `formerly within 1h`. Denied requests stay in the history too.

**Specifications**: Policy outcomes are testable. Steps like `the refund tool call should be denied by operator policy rule "refund_cap"` assert which rule decided.
