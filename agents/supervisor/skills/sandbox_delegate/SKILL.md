---
name: sandbox_delegate
description: Use the remote skills sandbox to execute any filesystem, shell, or system-level task on behalf of SuperAgent. Persist intermediate and final artifacts to the shared iDriver workspace so other sandboxes and the user can reuse them safely.
---

# Sandbox Delegate

Use this skill whenever the task requires any operation that SuperAgent itself is not allowed to do, including:

- reading or writing files
- running shell or Python commands
- inspecting local directories
- transforming documents or datasets
- generating artifacts that must be shared across sandboxes

## Operating rules

1. Treat the remote skills sandbox as the only execution environment.
2. Never assume SuperAgent can directly access the host filesystem or run commands.
3. Write all reusable outputs, logs, scripts, and generated artifacts to the shared iDriver workspace.
4. When an input file is needed, first resolve the exact iDriver path or ask the upstream step to materialize it there.
5. Keep the workflow deterministic:
   - restate the task
   - identify required inputs
   - define the output iDriver paths
   - execute
   - verify key results
   - return a concise summary with produced artifact paths

## Output contract

Your final response must include:

- what was executed
- whether it succeeded
- important stdout/stderr or validation findings
- every generated or updated iDriver path that downstream agents or the user may need

## Shared iDriver guidance

- Prefer user-scoped iDriver locations for all artifacts.
- If multiple files are produced, create a clear task directory and place all outputs under it.
- If a downstream sub-agent depends on the result, make the dependency explicit by naming the exact iDriver path to consume next.
