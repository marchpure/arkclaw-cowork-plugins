from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Protocol


class CapabilityType(str, Enum):
    A2A = "a2a"
    MCP = "mcp"
    SKILLS_SANDBOX = "skills_sandbox"
    AI_SEARCH = "ai_search"
    ENTERPRISE_KNOWLEDGE = "enterprise_knowledge"
    FILE_QA = "file_qa"
    MULTIMODAL = "multimodal"
    PERSONAL_TASK = "personal_task"
    SUMMARY = "summary"


@dataclass(frozen=True)
class CapabilityDescriptor:
    name: str
    type: CapabilityType | str
    description: str = ""
    endpoint: str = ""
    input_schema: dict[str, Any] | None = None
    auth_config: dict[str, Any] | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    source: str = ""

    @property
    def type_value(self) -> str:
        return self.type.value if isinstance(self.type, CapabilityType) else str(self.type)


@dataclass(frozen=True)
class AdapterRequest:
    capability: CapabilityDescriptor
    task_id: str
    step_id: str
    account_id: str
    user_id: str
    session_id: str = ""
    root_goal: str = ""
    task_prompt: str = ""
    context: str = ""
    deps: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)


class CapabilityAdapter(Protocol):
    async def execute(self, request: AdapterRequest) -> dict[str, Any]: ...


class CapabilityRegistry:
    def __init__(self, capabilities: list[CapabilityDescriptor] | None = None):
        self._by_name: dict[str, CapabilityDescriptor] = {}
        self._by_type: dict[str, list[CapabilityDescriptor]] = {}
        for capability in capabilities or []:
            self.register(capability)

    def register(self, capability: CapabilityDescriptor) -> None:
        name = capability.name.strip()
        if not name:
            raise ValueError("capability name cannot be empty.")
        normalized = CapabilityDescriptor(
            name=name,
            type=capability.type,
            description=capability.description,
            endpoint=capability.endpoint,
            input_schema=capability.input_schema,
            auth_config=capability.auth_config,
            metadata=dict(capability.metadata),
            source=capability.source,
        )
        self._by_name[name] = normalized
        type_value = normalized.type_value
        existing = [item for item in self._by_type.get(type_value, []) if item.name != name]
        existing.append(normalized)
        self._by_type[type_value] = existing

    def get(self, name: str) -> CapabilityDescriptor | None:
        return self._by_name.get(name)

    def list(self) -> list[CapabilityDescriptor]:
        return list(self._by_name.values())

    def list_by_type(self, capability_type: CapabilityType | str) -> list[CapabilityDescriptor]:
        type_value = capability_type.value if isinstance(capability_type, CapabilityType) else str(capability_type)
        return list(self._by_type.get(type_value, []))

    def merge(self, other: "CapabilityRegistry") -> "CapabilityRegistry":
        merged = CapabilityRegistry(self.list())
        for capability in other.list():
            merged.register(capability)
        return merged

    def describe_for_planner(self) -> str:
        lines = []
        for capability in self.list():
            description = capability.description or "无描述"
            lines.append(f" - {capability.name} [{capability.type_value}]：{description}")
        return "\n".join(lines)


def build_registry_from_sub_agents(sub_agents: list[Any]) -> CapabilityRegistry:
    registry = CapabilityRegistry()
    for agent in sub_agents:
        registry.register(
            CapabilityDescriptor(
                name=agent.agent_name,
                type=CapabilityType.A2A,
                description=agent.description,
                endpoint=agent.base_url,
                auth_config=agent.auth_config,
                metadata={
                    "agent_card_id": agent.agent_card_id,
                    "source": agent.source,
                },
                source="resource_service",
            )
        )
    return registry


def build_builtin_capability_registry() -> CapabilityRegistry:
    return CapabilityRegistry(
        [
            CapabilityDescriptor(
                name="ai_search",
                type=CapabilityType.AI_SEARCH,
                description="开放域 AI 搜索能力，用于事实检索、资料补全、来源整理和时效性查询。",
                source="builtin",
            ),
            CapabilityDescriptor(
                name="enterprise_knowledge",
                type=CapabilityType.ENTERPRISE_KNOWLEDGE,
                description="企业私域知识检索能力，用于查询内部文档、制度、产品资料和领域知识。",
                source="builtin",
            ),
            CapabilityDescriptor(
                name="file_qa",
                type=CapabilityType.FILE_QA,
                description="文件问答能力，用于围绕上传文档、表格、演示文稿或图片内容进行检索和问答。",
                source="builtin",
            ),
            CapabilityDescriptor(
                name="multimodal",
                type=CapabilityType.MULTIMODAL,
                description="多模态理解能力，用于图片、OCR、图表、音频或视频内容解析。",
                source="builtin",
            ),
            CapabilityDescriptor(
                name="personal_task",
                type=CapabilityType.PERSONAL_TASK,
                description="个人任务能力，用于创建、更新、跟踪提醒、待办和长运行任务。",
                source="builtin",
            ),
        ]
    )


def build_default_capability_registry(sub_agents: list[Any]) -> CapabilityRegistry:
    return build_builtin_capability_registry().merge(build_registry_from_sub_agents(sub_agents))


def register_mcp_tool_capabilities(
    registry: CapabilityRegistry,
    discovered: list[tuple[Any, Any]],
) -> CapabilityRegistry:
    """Register MCPToolDescriptor entries into the supervisor capability registry.

    `discovered` is the list returned by `MCPAdapter.prewarm`:
    a list of (MCPServerDescriptor, MCPToolDescriptor) pairs.
    """
    for server, tool in discovered:
        registry.register(
            CapabilityDescriptor(
                name=tool.qualified_name,
                type=CapabilityType.MCP,
                description=tool.description or f"MCP tool {tool.qualified_name}",
                endpoint=server.endpoint,
                input_schema=dict(tool.input_schema or {}),
                auth_config={"mode": server.auth.mode},
                metadata={
                    "server_id": server.server_id,
                    "tool_name": tool.name,
                    "annotations": dict(tool.annotations or {}),
                    "idempotent": tool.idempotent,
                    "destructive": tool.destructive,
                    "ownership": server.ownership.value,
                },
                source="mcp",
            )
        )
    return registry


def register_sandbox_skill_capabilities(
    registry: CapabilityRegistry,
    skills: list[dict[str, Any]],
) -> CapabilityRegistry:
    """Register sandbox skill capabilities into the supervisor registry.

    Each entry should at least contain skill_id; description / destructive
    are optional but improve planner accuracy.
    """
    for skill in skills:
        skill_id = str(skill.get("skill_id") or "").strip()
        if not skill_id:
            continue
        registry.register(
            CapabilityDescriptor(
                name=skill_id,
                type=CapabilityType.SKILLS_SANDBOX,
                description=str(skill.get("description") or f"Skills sandbox: {skill_id}"),
                input_schema=skill.get("input_schema"),
                metadata={
                    "skill_id": skill_id,
                    "destructive": bool(skill.get("destructive", False)),
                    "expected_artifacts": list(skill.get("expected_artifacts") or []),
                },
                source="skills_sandbox",
            )
        )
    return registry
