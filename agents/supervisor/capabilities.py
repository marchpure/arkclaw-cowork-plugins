from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from pathlib import Path

from veadk.knowledgebase import KnowledgeBase
from veadk.memory.long_term_memory import LongTermMemory
from veadk.tools.builtin_tools.execute_skills import execute_skills
from veadk.tools.builtin_tools.run_code import run_code
from veadk.tools.builtin_tools.web_search import web_search

from memory.scope import MemoryScopeSettings, TenantScopedLongTermMemoryFactory
from memory.short_term_memory import ShortTermMemory

_logger = logging.getLogger("arkclaw.capabilities")


def _env_flag(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _env_json(name: str) -> dict:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return {}
    parsed = json.loads(raw)
    if not isinstance(parsed, dict):
        raise ValueError(f"{name} must be a JSON object.")
    return parsed


def _env_csv(name: str) -> list[str]:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return []
    return [item.strip() for item in raw.split(",") if item.strip()]


@dataclass(frozen=True)
class SupervisorCapabilities:
    app_name: str
    short_term_memory: ShortTermMemory
    long_term_memory: LongTermMemory | None
    knowledgebase: KnowledgeBase | None
    builtin_tools: list[object]
    skills: list[str]
    skills_mode: str | None
    auto_save_session: bool
    enable_dynamic_load_skills: bool
    enable_skills_checklist: bool
    long_term_memory_factory: TenantScopedLongTermMemoryFactory | None = None
    mcp_executor_adapter: object | None = None
    mcp_server_registry: object | None = None
    mcp_adapter: object | None = None
    sandbox_executor_adapter: object | None = None
    sandbox_adapter: object | None = None
    file_metadata_store: object | None = None
    file_chunk_index: object | None = None
    file_parser_registry: object | None = None
    file_ingest_service: object | None = None
    file_qa_adapter: object | None = None
    file_qa_executor_adapter: object | None = None
    multimodal_adapter: object | None = None
    multimodal_executor_adapter: object | None = None

    def long_term_memory_for_account(self, account_id: str = ""):
        if self.long_term_memory_factory is None:
            return self.long_term_memory
        return self.long_term_memory_factory.get(account_id)


def _build_short_term_memory() -> ShortTermMemory:
    backend = os.getenv("SUPERVISOR_SESSION_BACKEND", "postgresql").strip() or "postgresql"
    db_url = (os.getenv("SUPERVISOR_SESSION_DB_URL") or "").strip()
    local_database_path = (os.getenv("SUPERVISOR_SESSION_SQLITE_PATH") or "/tmp/superagent_session.db").strip()
    return ShortTermMemory(
        backend=backend,
        db_url=db_url,
        local_database_path=local_database_path,
        backend_configs=_env_json("SUPERVISOR_SESSION_BACKEND_CONFIG"),
        db_kwargs=_env_json("SUPERVISOR_SESSION_DB_KWARGS"),
    )


def _memory_scope_settings() -> MemoryScopeSettings:
    isolation_raw = os.getenv("SUPERVISOR_MEMORY_TENANT_ISOLATION", "per_account_index").strip()
    enabled = isolation_raw.lower() not in {"0", "false", "off", "none", "shared"}
    mode = "shared" if not enabled else isolation_raw
    if mode in {"1", "true", "on", ""}:
        mode = "per_account_index"
    return MemoryScopeSettings(
        enabled=enabled,
        mode=mode,
        index_template=(os.getenv("SUPERVISOR_MEMORY_INDEX_TEMPLATE") or "{base_index}__acct_{account_id}").strip()
        or "{base_index}__acct_{account_id}",
    )


def _build_long_term_memory_factory(
    *,
    app_name: str,
    backend: str,
    index: str,
    backend_config: dict,
) -> TenantScopedLongTermMemoryFactory:
    return TenantScopedLongTermMemoryFactory(
        app_name=app_name,
        backend=backend,
        base_index=index,
        backend_config=backend_config,
        settings=_memory_scope_settings(),
        memory_cls=LongTermMemory,
    )


def _build_long_term_memory_bundle(
    app_name: str,
) -> tuple[LongTermMemory | None, TenantScopedLongTermMemoryFactory | None]:
    if not _env_flag("SUPERVISOR_ENABLE_MEMORY", True):
        return None, None

    backend = os.getenv("SUPERVISOR_MEMORY_BACKEND", "viking").strip() or "viking"
    index = os.getenv("SUPERVISOR_MEMORY_INDEX", app_name).strip() or app_name
    backend_config = _env_json("SUPERVISOR_MEMORY_BACKEND_CONFIG")
    factory = _build_long_term_memory_factory(
        app_name=app_name,
        backend=backend,
        index=index,
        backend_config=backend_config,
    )
    if backend_config:
        backend_config.setdefault("index", index)
        return (
            LongTermMemory(backend=backend, app_name=app_name, backend_config=backend_config),
            factory,
        )

    return LongTermMemory(backend=backend, app_name=app_name, index=index), factory


def _build_knowledgebase(app_name: str) -> KnowledgeBase | None:
    if not _env_flag("SUPERVISOR_ENABLE_KNOWLEDGEBASE", True):
        return None

    backend = os.getenv("SUPERVISOR_KNOWLEDGE_BACKEND", "viking").strip() or "viking"
    index = os.getenv("SUPERVISOR_KNOWLEDGE_INDEX", app_name).strip() or app_name
    backend_config = _env_json("SUPERVISOR_KNOWLEDGE_BACKEND_CONFIG")
    enable_profile = _env_flag("SUPERVISOR_KNOWLEDGE_ENABLE_PROFILE", False)
    query_with_user_profile = _env_flag("SUPERVISOR_KNOWLEDGE_QUERY_WITH_USER_PROFILE", False)

    if backend_config:
        backend_config.setdefault("index", index)
        return KnowledgeBase(
            backend=backend,
            app_name=app_name,
            backend_config=backend_config,
            enable_profile=enable_profile,
            query_with_user_profile=query_with_user_profile,
        )

    return KnowledgeBase(
        backend=backend,
        app_name=app_name,
        index=index,
        enable_profile=enable_profile,
        query_with_user_profile=query_with_user_profile,
    )


def _default_skills_directory() -> str:
    return str((Path(__file__).resolve().parent / "skills").resolve())


def _build_skills() -> list[str]:
    paths = [_default_skills_directory()]
    for item in _env_csv("SUPERVISOR_SKILLS_DIRS"):
        if item not in paths:
            paths.append(item)
    return paths


def _build_builtin_tools() -> list[object]:
    tools = [web_search, execute_skills]
    # 默认不暴露本地 run_code，避免 Agent 在当前 runtime 里执行代码。
    # 需要代码/命令/文件类工作时，必须通过 execute_skills + skills_sandbox 委托到受控 sandbox。
    if _env_flag("SUPERVISOR_ENABLE_LOCAL_RUN_CODE", False):
        tools.append(run_code)
    return tools


def _load_mcp_servers_payload() -> list[dict]:
    raw = (os.getenv("SUPERVISOR_MCP_SERVERS") or "").strip()
    if not raw:
        return []
    if raw.startswith("@"):
        path = raw[1:]
        with open(path, "r", encoding="utf-8") as handle:
            raw = handle.read().strip()
    if not raw:
        return []
    payload = json.loads(raw)
    if not isinstance(payload, list):
        raise ValueError("SUPERVISOR_MCP_SERVERS must be a JSON array.")
    return payload


def _build_mcp_components():
    if not _env_flag("SUPERVISOR_ENABLE_MCP", False):
        return None, None, None

    from mcp_adapter import (
        EnvSecretProvider,
        InProcessMCPTransport,
        MCPAdapter,
        MCPAuthConfig,
        MCPAuthProvider,
        MCPDiscoveryService,
        MCPServerDescriptor,
        MCPServerRegistry,
        ServerOwnership,
    )
    from mcp_adapter.executor_bridge import MCPExecutorAdapter

    descriptors: list = []
    for raw in _load_mcp_servers_payload():
        if not isinstance(raw, dict):
            raise ValueError("each SUPERVISOR_MCP_SERVERS entry must be an object")
        auth_payload = raw.get("auth") or {}
        descriptors.append(
            MCPServerDescriptor(
                server_id=str(raw["server_id"]),
                account_id=str(raw.get("account_id") or "*"),
                ownership=ServerOwnership(raw.get("ownership") or "enterprise"),
                owner_user_id=str(raw.get("owner_user_id") or ""),
                transport=str(raw.get("transport") or "in_process"),
                endpoint=str(raw.get("endpoint") or ""),
                auth=MCPAuthConfig(
                    mode=str(auth_payload.get("mode") or "none"),
                    bearer_token_ref=str(auth_payload.get("bearer_token_ref") or ""),
                    api_key_ref=str(auth_payload.get("api_key_ref") or ""),
                    header_name=str(auth_payload.get("header_name") or "Authorization"),
                    propagate_user_identity=bool(auth_payload.get("propagate_user_identity", False)),
                ),
                discovery_ttl_seconds=int(raw.get("discovery_ttl_seconds", 300)),
                call_timeout_seconds=float(raw.get("call_timeout_seconds", 30.0)),
                max_retries=int(raw.get("max_retries", 1)),
                allow_tools=list(raw.get("allow_tools") or []) or None,
                deny_tools=list(raw.get("deny_tools") or []) or None,
                metadata=dict(raw.get("metadata") or {}),
            )
        )

    transports: dict = {"in_process": InProcessMCPTransport()}
    # HTTP transport is wired lazily because import is optional.
    if any(d.transport in {"http", "streamable_http"} for d in descriptors):
        from mcp_adapter.http_transport import HttpMCPTransport

        transports["http"] = HttpMCPTransport()
        transports["streamable_http"] = transports["http"]

    registry = MCPServerRegistry(descriptors)
    discovery = MCPDiscoveryService(transports=transports)
    auth_provider = MCPAuthProvider(EnvSecretProvider())
    mcp_adapter = MCPAdapter(
        registry=registry,
        discovery=discovery,
        auth=auth_provider,
        transports=transports,
    )
    executor_adapter = MCPExecutorAdapter(mcp_adapter)
    return registry, mcp_adapter, executor_adapter


def _build_sandbox_components():
    if not _env_flag("SUPERVISOR_ENABLE_SANDBOX", False):
        return None, None

    from sandbox import InMemorySandboxClient, SandboxAdapter, SandboxPolicy
    from sandbox.executor_bridge import SandboxExecutorAdapter

    policy = SandboxPolicy.from_dict(_env_json("SUPERVISOR_SANDBOX_POLICY"))
    backend = (os.getenv("SUPERVISOR_SANDBOX_BACKEND") or "in_memory").strip()
    if backend == "http":
        from sandbox.http_client import HTTPSandboxClient

        client = HTTPSandboxClient(
            base_url=(os.getenv("SUPERVISOR_SANDBOX_BASE_URL") or "").strip(),
            api_key_ref=(os.getenv("SUPERVISOR_SANDBOX_API_KEY_REF") or "").strip(),
        )
    else:
        client = InMemorySandboxClient()

    sandbox_adapter = SandboxAdapter(client=client, policy=policy)
    executor_adapter = SandboxExecutorAdapter(sandbox_adapter)
    return sandbox_adapter, executor_adapter


def _build_file_components():
    if not _env_flag("SUPERVISOR_ENABLE_FILE_QA", False):
        return (None, None, None, None, None, None, None, None)

    from file_qa import FileQAAdapter, FileQAExecutorAdapter
    from files import (
        FileIngestService,
        InMemoryChunkIndex,
        InMemoryFileMetadataStore,
        build_default_registry,
        build_extended_registry,
    )

    metadata_store = InMemoryFileMetadataStore()
    chunk_index = InMemoryChunkIndex()
    # Default to extended — each pluggable parser self-skips when its
    # optional dep is missing (build_extended_registry returns the
    # skipped list), so enabling it on a bare host costs nothing and
    # guarantees image_placeholder_parser is registered. Explicit
    # `SUPERVISOR_FILES_EXTENDED_PARSERS=false` keeps the old text-only
    # behaviour for environments that truly need it.
    if _env_flag("SUPERVISOR_FILES_EXTENDED_PARSERS", True):
        parser_registry, _skipped = build_extended_registry()
    else:
        parser_registry = build_default_registry()
    ingest = FileIngestService(
        metadata_store=metadata_store,
        parser_registry=parser_registry,
        chunk_index=chunk_index,
        idriver_root=(os.getenv("SUPERVISOR_FILES_IDRIVER_ROOT") or "/idriver").strip(),
        default_ttl_days=int(os.getenv("SUPERVISOR_FILES_TTL_DAYS") or "30"),
    )
    file_qa = FileQAAdapter(metadata_store=metadata_store, chunk_index=chunk_index)
    file_qa_exec = FileQAExecutorAdapter(file_qa)

    multimodal = None
    multimodal_exec = None
    if _env_flag("SUPERVISOR_ENABLE_MULTIMODAL", False):
        from multimodal import (
            MultimodalAdapter,
            MultimodalDescription,
            MultimodalExecutorAdapter,
            StubDescriber,
            vision_describer_from_env,
        )

        # Prefer a real vision LLM driven by MODEL_VISION_* / MODEL_AGENT_*
        # env. If none is configured, fall back to a stub that returns
        # CANNED content (not an empty list) so the adapter still produces
        # something visible — an empty StubDescriber was historically a
        # silent foot-gun: every image hit "未能识别到视觉内容" with no
        # signal that the live vision config was missing.
        describer = vision_describer_from_env()
        if describer is None:
            describer = StubDescriber(
                descriptions=[
                    MultimodalDescription(
                        text="（演示）此图疑似展示 Q1 收入趋势。",
                        page=1,
                        is_ocr=False,
                    ),
                    MultimodalDescription(
                        text="OCR demo: Q1 revenue up 18%",
                        page=1,
                        is_ocr=True,
                    ),
                ]
            )
            _logger.info(
                "multimodal: using StubDescriber " "(no MODEL_VISION_API_KEY / MODEL_AGENT_API_KEY configured)"
            )
        else:
            _logger.info(
                "multimodal: vision describer enabled base_url=%s model=%s",
                describer.base_url,
                describer.model,
            )
        multimodal = MultimodalAdapter(
            metadata_store=metadata_store,
            chunk_index=chunk_index,
            describer=describer,
        )
        multimodal_exec = MultimodalExecutorAdapter(multimodal)

    return (
        metadata_store,
        chunk_index,
        parser_registry,
        ingest,
        file_qa,
        file_qa_exec,
        multimodal,
        multimodal_exec,
    )


def build_superagent_capabilities() -> SupervisorCapabilities:
    app_name = os.getenv("SUPERVISOR_APP_NAME", "superagent").strip() or "superagent"
    long_term_memory, long_term_memory_factory = _build_long_term_memory_bundle(app_name)
    mcp_registry, mcp_adapter, mcp_exec_adapter = _build_mcp_components()
    sandbox_adapter, sandbox_exec_adapter = _build_sandbox_components()
    (
        file_store,
        chunk_index,
        parser_registry,
        ingest,
        file_qa_adapter,
        file_qa_exec_adapter,
        multimodal_adapter,
        multimodal_exec_adapter,
    ) = _build_file_components()
    return SupervisorCapabilities(
        app_name=app_name,
        short_term_memory=_build_short_term_memory(),
        long_term_memory=long_term_memory,
        knowledgebase=_build_knowledgebase(app_name),
        builtin_tools=_build_builtin_tools(),
        skills=_build_skills(),
        skills_mode=os.getenv("SUPERVISOR_SKILLS_MODE", "skills_sandbox").strip() or "skills_sandbox",
        auto_save_session=_env_flag("SUPERVISOR_AUTO_SAVE_SESSION", True),
        enable_dynamic_load_skills=_env_flag("SUPERVISOR_ENABLE_DYNAMIC_LOAD_SKILLS", False),
        enable_skills_checklist=_env_flag("SUPERVISOR_ENABLE_SKILLS_CHECKLIST", False),
        long_term_memory_factory=long_term_memory_factory,
        mcp_server_registry=mcp_registry,
        mcp_adapter=mcp_adapter,
        mcp_executor_adapter=mcp_exec_adapter,
        sandbox_adapter=sandbox_adapter,
        sandbox_executor_adapter=sandbox_exec_adapter,
        file_metadata_store=file_store,
        file_chunk_index=chunk_index,
        file_parser_registry=parser_registry,
        file_ingest_service=ingest,
        file_qa_adapter=file_qa_adapter,
        file_qa_executor_adapter=file_qa_exec_adapter,
        multimodal_adapter=multimodal_adapter,
        multimodal_executor_adapter=multimodal_exec_adapter,
    )


def build_superagent_system_constraints() -> str:
    return """
系统设计原则（必须遵守）：
1. 你内置 Session / Memory / Knowledge 能力。
- Session：基于 veADK 的会话管理维护多轮上下文、状态传递和多会话并行。
- Memory：优先使用长期记忆能力维护跨会话用户事实、偏好、
  历史执行经验，并在合适时回写会话记忆。
- Knowledge：优先使用企业知识库能力检索私域文档、制度、
  产品资料和领域知识，必要时基于检索结果做推理。
2. 你永久禁止直接执行系统级操作。
- 不得直接访问本地文件系统，不得自行读写/执行本机文件。
- 不得直接执行 Bash/Shell 命令。
- 不得直接控制底层系统资源。
- 一切文件、命令、系统工具类动作，必须通过 Skills Sandbox 执行，
  绝不能在 SuperAgent 本体中直接完成。
3. 你可以使用本地注册的 skills，但这些 skills 的执行载体是受控的远程 sandbox。
- 需要系统操作时，先选择合适的 skill，再通过 skills sandbox 执行。
- 默认不得调用当前 runtime 的本地代码执行工具；代码、Shell、文件、系统资源操作都必须委托给 sandbox_delegate / execute_skills。
- 传给 sandbox 的目标、输入、输出路径和验收标准必须明确，避免模糊指令。
4. 所有跨实例数据交换都应通过共享 iDriver 网盘完成。
- 需要跨沙箱共享中间产物、日志、脚本输出、文档或附件时，
  要求 sandbox 将结果写入共享 iDriver 路径。
- 返回结果时优先给出可复用的 iDriver 路径、产物说明和后续依赖关系。
- 不同用户数据天然隔离，严禁跨用户引用数据。
""".strip()  # noqa: E501
