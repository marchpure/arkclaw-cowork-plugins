# Hermes validation harness

This directory contains repeatable Hermes-based validation for the generated
`knowledge-work-agents` OpenClaw agent pack.

The pack is not a Hermes plugin bundle. The harness therefore validates the
18 agents by asking the local Hermes CLI to read each agent's OpenClaw
configuration, workspace instructions, connector policy, local skill docs, and
declared test cases, then produce a JSON verdict and sample response.

Generated run outputs are written under `runs/<timestamp>/`:

- `cases.json`: discovered test cases.
- `preflight.json`: Hermes/package health checks.
- `results.jsonl`: one JSON record per Hermes invocation.
- `summary.json`: machine-readable summary.
- `summary.md`: human-readable summary.
- `logs/`: raw stdout/stderr/prompt files per case.

Typical commands:

```bash
python3 run_hermes_validation.py --list
python3 run_hermes_validation.py --limit 1
python3 run_hermes_validation.py --min-duration-seconds 32400
```
