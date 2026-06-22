#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
MODE=""
AGENT_NAME=""

usage() {
  echo "Usage: bash scripts/install.sh --list | --all | --agent-name <agent-name>"
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --list)
      MODE="list"
      shift
      ;;
    --all)
      MODE="all"
      shift
      ;;
    --agent-name)
      MODE="agent"
      AGENT_NAME="${2:?missing value for --agent-name}"
      shift 2
      ;;
    --agent-id|--name|--display-name)
      shift 2
      ;;
    --skip-compat-check|--debug|--dry-run)
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown argument: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

if [ -z "$MODE" ]; then
  usage >&2
  exit 2
fi

python3 - "$ROOT_DIR" "$MODE" "$AGENT_NAME" <<'PY'
import json
import pathlib
import re
import sys

root = pathlib.Path(sys.argv[1])
mode = sys.argv[2]
requested = sys.argv[3]
manifest = json.loads((root / "manifest.json").read_text())
required_deny = {"process", "sessions_send", "gateway", "nodes", "agents_list"}
errors = []
agents = manifest.get("agents") or []

if manifest.get("packageType") != "openclaw-agent-pack":
    errors.append("manifest.packageType must be openclaw-agent-pack")
if not re.match(r"^tpl-a-(cn|bp)-[a-z0-9]{12}$", manifest.get("id", "")):
    errors.append("manifest.id does not match tpl-a-(cn|bp)-[a-z0-9]{12}")
if manifest.get("defaultModel") != "":
    errors.append("manifest.defaultModel must be empty")

for item in agents:
    name = item["name"]
    config_path = root / item["config"]
    workspace = root / item["workspace"]
    if not config_path.exists():
        errors.append(f"missing config for {name}")
        continue
    if not workspace.is_dir():
        errors.append(f"missing workspace for {name}")
    data = json.loads(config_path.read_text())
    if data.get("name") != name:
        errors.append(f"name mismatch for {name}")
    if data.get("version") != item.get("version"):
        errors.append(f"version mismatch for {name}")
    if data.get("model") != "":
        errors.append(f"model must be empty for {name}")
    if data.get("providers") != []:
        errors.append(f"providers must be empty for {name}")
    if item.get("promptsCount") != len(data.get("prompts") or []):
        errors.append(f"promptsCount mismatch for {name}")
    if item.get("testCasesCount") != len(data.get("testCases") or []):
        errors.append(f"testCasesCount mismatch for {name}")
    if not any("smoke" in (case.get("tags") or []) for case in data.get("testCases") or []):
        errors.append(f"missing smoke testCase for {name}")
    tools = data.get("tools") or {}
    if tools.get("allow") != []:
        errors.append(f"tools.allow must be empty for {name}")
    if not required_deny.issubset(set(tools.get("deny") or [])):
        errors.append(f"tools.deny missing required values for {name}")
    if tools.get("alsoAllow") != []:
        errors.append(f"tools.alsoAllow must be empty for {name}")
    identity = workspace / "IDENTITY.md"
    if identity.exists():
        text = identity.read_text()
        if manifest["id"] not in text or f"Agent名称：{name}" not in text:
            errors.append(f"IDENTITY.md mismatch for {name}")
    else:
        errors.append(f"missing IDENTITY.md for {name}")
    for skill in data.get("skills") or []:
        if skill.get("source") != "local":
            errors.append(f"non-local skill source for {name}: {skill.get('name')}")
            continue
        skill_dir = config_path.parent / skill.get("path", "")
        skill_md = skill_dir / "SKILL.md"
        if not skill_md.exists():
            errors.append(f"missing local skill for {name}: {skill.get('name')}")
        elif f"name: {skill.get('name')}" not in skill_md.read_text():
            errors.append(f"skill name mismatch for {name}: {skill.get('name')}")

if errors:
    print("\n".join(errors), file=sys.stderr)
    raise SystemExit(1)

if mode == "list":
    for item in agents:
        data = json.loads((root / item["config"]).read_text())
        print(f"{item['name']}\tversion={item['version']}\tprompts={len(data['prompts'])}\ttestCases={len(data['testCases'])}")
elif mode == "all":
    print(f"local validation passed: {len(agents)} agents. Standard install: /acteam install_agents <zip-url-or-absolute-zip-path> --all")
elif mode == "agent":
    names = {item["name"] for item in agents}
    if requested not in names:
        print(f"unknown agent-name: {requested}", file=sys.stderr)
        raise SystemExit(2)
    print(f"local validation passed: {requested}. Standard install: /acteam install_agents <zip-url-or-absolute-zip-path> --agent-name {requested}")
PY
