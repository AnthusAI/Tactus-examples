# Trust model, threat model and when to use Tactus

These examples teach Tactus, which is production-proven and in use for over a year. Before you run an example you did not write, or adapt one for real work, read this page. It summarizes three documents in the main repository; they are the authority and this page only points to them:

- [Trust model](https://github.com/AnthusAI/Tactus/blob/main/docs/TRUST_MODEL.md)
- [Threat model and risk register](https://github.com/AnthusAI/Tactus/blob/main/docs/THREAT_MODEL.md)
- [When Tactus is the right tool, and when it is not](https://github.com/AnthusAI/Tactus/blob/main/docs/WHEN_TO_USE_TACTUS.md)

Written against Tactus 0.56.0.

## Trust model

| Party | Trusted? | What constrains it |
| --- | --- | --- |
| Operator (whoever runs the procedure) | Yes, the operator is the authority | Nothing in Tactus. The operator sets configuration, the `--policy` file and whether a container is used |
| Author (whoever wrote the `.tac` file) | Like any code you choose to run | The Lua sandbox, policy, and the container if you use one |
| Agent (the model) | No | The tools the procedure gives it, policy, human approvals, iteration limits |
| Content the agent reads | No, treat it as hostile input | It can act only through the agent |
| Tools and MCP servers | As much as you trust their code | Policy decides whether a call happens; nothing inspects what an allowed tool does inside |

The rule to remember: run a procedure you do not trust in the Docker sandbox, and never with `--no-sandbox`.

### What procedure code can reach in 0.56.0

The examples that call `tactus run ... --no-sandbox` (`07-policy/05-procedure-code.tac` and `09-reactive-procedures/01-reactive-refund-desk.tac`) run without a container. In that mode:

- `File` and `tactus.io` read and write only inside the folder that holds the `.tac` file, and a relative path means that folder, not the folder you started the run from. Reading or writing another folder needs the operator to pass `--allow-files <folder>` (or the equivalent setting). `tactus.io` always stays inside the procedure's folder.
- `os.getenv` returns `nil` for any variable the operator has not allowed with `--allow-env <NAME>`. `TACTUS_MOCK_MODE` is always readable. Model provider keys are not read from procedure code; agents get them from the runtime.
- The runtime's own files (`.tactus` and `.tac` folders, the operator's policy file, saved state) are refused.
- These are guardrails against mistakes and against a procedure helping itself to your files and keys. They run in the same process as the procedure, so they are not containment of code written to attack the runtime. A `cli.` or `plugin.` tool runs with your full rights. For hostile code, use the container.

Versions up to 0.55 allowed files and environment variables by default. See [UPGRADING.md](https://github.com/AnthusAI/Tactus/blob/main/docs/UPGRADING.md) and [SANDBOXING.md](https://github.com/AnthusAI/Tactus/blob/main/docs/SANDBOXING.md).

## Threat model, in brief

What Tactus protects: the operator's machine and account, secrets such as provider keys, the systems tools can change (payments, email, tickets), data in the run, the integrity of policy decisions and approvals, other tenants, and spend.

Where the boundaries are:

- Agent to procedure: every tool call is decided by policy, with an author layer and an operator layer that must both allow it. The agent cannot see or change the operator layer.
- Procedure to runtime: the Lua sandbox limits procedure code to Tactus primitives, standard library modules and declared tools.
- Runtime to machine: without Docker the runtime runs with the operator's rights; with Docker the procedure runs in a throwaway container and provider keys stay on the host.

Risks the threat model lists as not fully closed include: the container is not hardened by default (the default network is `bridge`), a sidecar `.tac.yml` from an untrusted source can change sandbox settings, procedures with no policy can run `cli.` and `plugin.` tools freely, shared deployments must scope storage per tenant themselves, prompt injection has no complete fix, and there is no per-run spending cap. The register in the threat model has the current status of each.

## Choosing how much to trust

| The procedure is | Run it like this |
| --- | --- |
| Yours, or reviewed like any code | Any way you like; `--no-sandbox` is reasonable |
| Model-written and reviewed | Without Docker is acceptable; add a `Policy` block or an operator policy for the actions that matter |
| Model-written and not reviewed | Docker sandbox, with an operator policy |
| From someone you do not know | Docker sandbox, `sandbox.network: none`, an operator policy, and no sidecar `.tac.yml` from the same source |
| Run for many users | A per-invocation host with storage scoped per user, plus an operator policy |

The [07-policy](07-policy/README.md) chapter shows how to write the rules that hold no matter what the agent says. The [10-decisions](10-decisions/README.md) chapter shows a rule that lets an action run only after a decision model's check passed; it needs a Tactus release that includes `Decision`, which is later than 0.56.0.

## When Tactus might not be the right tool

Tactus fits agents that take real actions, pause for people, must survive restarts and stay inside rules you can read. Consider something else when:

- You make one model call, or a prompt chain with no tools and no state. Use the provider's SDK.
- A person watches every turn of a chat assistant. The person is the guardrail.
- You need low-latency request paths (tens of milliseconds). The runtime starts in about a second and checkpoints each step.
- You need durable workflows with no model in them. A general workflow engine fits better.
- Your team will not adopt a second language. Procedures are Lua.
- You need durable hosting outside AWS with no work on your side. Built-in storage is memory and file; the packaged durable hosts are AWS Lambda and Bedrock AgentCore.
- You must run code from strangers for many tenants out of the box. The Lua VM is not a containment boundary and tenant separation is the embedding application's job.
- Non-developers build automations by drawing them, free-form multi-agent collaboration is the goal, or a small install matters.

Costs to know: replay rules (code between checkpoints must be deterministic), durability is something you turn on (`--storage file`), and `tactus run` wants Docker unless you pass `--no-sandbox`. The full comparison is in [WHEN_TO_USE_TACTUS.md](https://github.com/AnthusAI/Tactus/blob/main/docs/WHEN_TO_USE_TACTUS.md).
