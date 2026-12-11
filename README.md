# Tactus Examples

Educational examples for the Tactus programming language. This repository contains runnable, tested examples organized by topic to help you learn Tactus.

For AI assistants/tools, see `llms.txt` for canonical syntax guidance.

## Purpose

This repository is the single source of truth for educational Tactus examples. These examples are:
- **Educational**: Designed to teach Tactus concepts progressively
- **Tested**: Every example includes embedded BDD specifications
- **Runnable**: All examples can be executed directly with the Tactus CLI

This repository is separate from the CI-focused examples in the main Tactus repo. Examples here are specifically curated for learning and are ingested by the [Tactus website](https://github.com/AnthusAI/Tactus-web) for documentation.

## Organization

Examples are organized hierarchically using numbered prefixes for natural file ordering:

```
01-getting-started/
  01-hello-world.tac
  02-another-example.tac
  README.md
02-state-and-sessions/
  01-state-basics.tac
  02-complex-example/
    README.md
    example.tac
    helper.lua
  README.md
```

### Two Example Formats

1. **Simple `.tac` files**: Single-file examples for straightforward concepts
2. **Folders**: Multi-file examples for complex topics, each containing a README

### Documentation Hierarchy

- **Repository README** (this file): Overview and getting started
- **Chapter README**: Overview of examples in that chapter with paragraph descriptions
- **Example README**: Full explanation for folder-based examples only

## Trust, threat model and when to use Tactus

Before running an example you did not write, or adapting one for real work, read [TRUST_AND_FIT.md](TRUST_AND_FIT.md): who Tactus trusts, what procedure code can reach under `--no-sandbox` in 0.56.0, a threat model summary, and when Tactus might not be the right tool.

## Running Examples

Execute any example with the Tactus CLI:

```bash
tactus run 01-getting-started/01-hello-world.tac
```

## Testing Examples

All examples include embedded BDD specifications. Test them with:

```bash
# Test with mocks (fast, no API calls)
tactus test 01-getting-started/01-hello-world.tac --mock

# Test against real APIs (requires API keys)
tactus test 01-getting-started/01-hello-world.tac
```

## Continuous Integration

This repository includes a test runner that validates all examples:

```bash
# Run all tests with mocks (default)
./scripts/test-all.sh

# Run all tests against real APIs
./scripts/test-all.sh --real
```

The CI system ensures all showcased examples remain runnable and pass their specifications.

## Chapters

### [01-getting-started](01-getting-started/)
Introduction to Tactus fundamentals: agents, specifications, and basic interactions. Start here if you're new to Tactus.

### [02-agents](02-agents/)
Working with AI agents: multiple providers, streaming, multi-agent workflows, and model switching.

### [02-classification](02-classification/)
Real-world classification patterns: route messy text into explicit label sets using LLMs and fuzzy matching.

### [03-human-in-the-loop](03-human-in-the-loop/)
Patterns for integrating human decision-making into AI workflows, including agent-driven approval requests.

### [03-standard-library](03-standard-library/)
Built-in utilities for state management, logging, file I/O, sessions, and checkpointing.

### [04-specifications](04-specifications/)
Behavior-driven development with Gherkin specifications, fuzzy matching, and comprehensive testing patterns.

### [05-evaluations](05-evaluations/)
Quantitative assessments: running evaluations over datasets, metrics, thresholds, and statistical analysis.

### [06-advanced-features](06-advanced-features/)
Advanced capabilities: tools, MCP integration, sub-procedures, and custom models. This chapter also introduces the context-efficient one-tool gateway pattern, where one self-documenting MCP tool exposes focused application APIs on demand. _Examples coming soon._

### [07-policy](07-policy/)
Policy: rules that decide which tool calls, model calls, approvals and file writes a procedure may make, written by the procedure's author in a `Policy` block and tightened by an operator's policy file. Includes limits that remember what already happened, approvals, and history that survives a pause.

### [08-reactive-agents](08-reactive-agents/)
Reactive agents built from short runs: each event starts one ordinary run, and runs that share a session share the agent's state, conversation and policy history. No process stays up between events, and the same file runs locally, on plain Lambda and on AgentCore.

### [09-reactive-procedures](09-reactive-procedures/)
Reactive procedures: the always-on option, a procedure that declares the events, timers and silences it waits for, answers through a paced, policy-checked outbox, and can run unchanged as a long-lived AWS Lambda durable function.

### [10-decisions](10-decisions/)
Decision models: a `Decision` block asks closed questions about a message or record and gets back calibrated answers, a probability for a yes or no, one of your options, or a level on your scale. Thresholds make "unsure" its own branch that can go to a person, a policy rule can refuse an action unless a decision passed first, and a decision can decide whether an agent runs at all. Needs a Tactus release that includes `Decision`, which is not in 0.56.0.

## For Tactus-web Integration

This repository is designed to be ingested by the Tactus-web build process. See [README-INGESTION.md](README-INGESTION.md) for details on the ingestion pipeline and frontmatter requirements.

## Contributing

When adding examples:
1. Use numbered prefixes (01-, 02-, etc.) for natural ordering
2. Include embedded `Specification([[...]])` blocks for testing
3. Update the chapter README with a paragraph description
4. For folder-based examples, include a detailed README

## Requirements

- Python 3.11+
- Tactus CLI: `pip install tactus` (these examples are verified against Tactus 0.56.0)
- Optional extras for trainable Model examples:
  - scikit-learn trainer + Hugging Face datasets: `pip install tactus[ml]`
  - Hugging Face Transformers trainer: `pip install tactus[hf]`
- API keys (for running examples against real APIs): Set `OPENAI_API_KEY` environment variable
- The [10-decisions](10-decisions/) chapter needs a Tactus release that includes `Decision`; it is on the Tactus branch `claude/project-thread-9jia04` and not yet released. Its real runs need `TYPESAFE_API_KEY` or `OPENAI_API_KEY`

## Links

- [Tactus Main Repository](https://github.com/AnthusAI/Tactus)
- [Tactus Website](https://github.com/AnthusAI/Tactus-web)
- [Documentation](https://github.com/AnthusAI/Tactus/tree/main/docs)

## Deployment demos

The numbered chapters hold the examples that the website ingests. Deployment demos live under `deploy/` and are not ingested. [`deploy/aws-cdk/`](deploy/aws-cdk/README.md) deploys a long-running procedure with a human approval step as an AWS Lambda durable function. A second stack runs the support agent from `08-reactive-agents/` as short runs on plain Lambda, fed by an SQS FIFO queue and a schedule. A third stack runs the reactive refund desk from `09-reactive-procedures/` as a long-lived durable function.
