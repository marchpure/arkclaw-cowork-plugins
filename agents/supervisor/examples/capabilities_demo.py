from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path

_supervisor_root = Path(__file__).resolve().parents[1]
if str(_supervisor_root) not in sys.path:
    sys.path.insert(0, str(_supervisor_root))

capabilities_module = importlib.import_module("capabilities")
build_superagent_capabilities = capabilities_module.build_superagent_capabilities
build_superagent_system_constraints = capabilities_module.build_superagent_system_constraints


def main() -> None:
    capabilities = build_superagent_capabilities()
    payload = {
        "app_name": capabilities.app_name,
        "session_backend": capabilities.short_term_memory.backend,
        "memory_backend": None if capabilities.long_term_memory is None else capabilities.long_term_memory.backend,
        "memory_index": None if capabilities.long_term_memory is None else capabilities.long_term_memory.index,
        "knowledge_backend": None if capabilities.knowledgebase is None else capabilities.knowledgebase.backend,
        "knowledge_index": None if capabilities.knowledgebase is None else capabilities.knowledgebase.index,
        "builtin_tools": [tool.__name__ for tool in capabilities.builtin_tools],
        "skills_mode": capabilities.skills_mode,
        "skills": capabilities.skills,
        "auto_save_session": capabilities.auto_save_session,
        "enable_dynamic_load_skills": capabilities.enable_dynamic_load_skills,
        "enable_skills_checklist": capabilities.enable_skills_checklist,
        "system_constraints_preview": build_superagent_system_constraints().splitlines()[:6],
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
