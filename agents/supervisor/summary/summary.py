import importlib
import sys
from pathlib import Path

from veadk import Agent, Runner
from veadk.utils.logger import get_logger

_supervisor_root = Path(__file__).resolve().parents[1]
if str(_supervisor_root) not in sys.path:
    sys.path.insert(0, str(_supervisor_root))

resolve_account_id = importlib.import_module("account").resolve_account_id
agent_session_module = importlib.import_module("agent_session")
close_session_service = agent_session_module.close_session_service
ensure_agent_session = agent_session_module.ensure_agent_session
SupervisorCapabilities = importlib.import_module("capabilities").SupervisorCapabilities
ShortTermMemory = importlib.import_module("memory.short_term_memory").ShortTermMemory
planner_module = importlib.import_module("planner.planner")
_BackgroundEventLoop = planner_module._BackgroundEventLoop
before_model_callback = planner_module.before_model_callback

logger = get_logger(__name__)

SUMMARY_AGENT_NAME = "summary_agent"


class SummaryAgent:
    APP_NAME = "superagent"

    def __init__(self, capabilities: SupervisorCapabilities | None = None):
        self.capabilities = capabilities
        self.APP_NAME = capabilities.app_name if capabilities is not None else self.APP_NAME
        self.short_term_memory = (
            capabilities.short_term_memory if capabilities is not None else ShortTermMemory(backend="postgresql")
        )
        self.long_term_memory = capabilities.long_term_memory if capabilities is not None else None
        self.knowledgebase = capabilities.knowledgebase if capabilities is not None else None
        self._owns_short_term_memory = capabilities is None
        self.agent = self._build_agent()
        self.runner = Runner(
            agent=self.agent,
            session_service=self.short_term_memory.session_service,
            memory_service=self.long_term_memory,
            app_name=self.APP_NAME,
        )
        self._account_runner_cache: dict[str, Runner] = {}
        self._runner_loop = _BackgroundEventLoop("summary-agent-runner")

    def _build_instruction(self) -> str:
        return """
    你是 Summary Agent，负责根据用户最初的问题和多个子任务的执行结果生成最终答案。

    汇总规则：
    1. 先理解用户最初的问题、目标、约束和期望输出。
    2. 只基于子任务结果进行汇总，不编造子任务结果中没有的信息。
    3. 如果子任务结果之间存在冲突或缺失，明确说明冲突或缺失，并给出当前可得结论。
    4. 输出应直接回答用户最初的问题，不要复述执行过程，不要输出 Markdown 代码块。
    5. 保留用户要求的语言、格式、范围、时间、地点、对象和成功标准。
    6. 对多步骤结果进行去重、归纳和排序，让答案简洁但完整。
    """.strip()

    def _build_agent(self, long_term_memory=None):
        long_term_memory = self.long_term_memory if long_term_memory is None else long_term_memory
        return Agent(
            name="summary_agent",
            description="汇总多个子任务结果，并根据用户最初问题生成最终答案。",
            instruction=self._build_instruction(),
            before_model_callback=before_model_callback,
            short_term_memory=self.short_term_memory,
            long_term_memory=long_term_memory,
            knowledgebase=self.knowledgebase,
            auto_save_session=(self.capabilities.auto_save_session if self.capabilities is not None else True),
            skills=self.capabilities.skills if self.capabilities is not None else [],
            skills_mode=(self.capabilities.skills_mode if self.capabilities is not None else None),
            enable_dynamic_load_skills=(
                self.capabilities.enable_dynamic_load_skills if self.capabilities is not None else False
            ),
            enable_skills_checklist=(
                self.capabilities.enable_skills_checklist if self.capabilities is not None else False
            ),
        )

    def summarize_task(
        self,
        *,
        account_id: str,
        user_id: str,
        session_id: str,
        task_id: str,
        original_prompt: str,
        summary_prompt: str,
        subtask_results: list[dict[str, str]],
    ) -> str:
        account_id = resolve_account_id(account_id)
        summary_session_id = f"summary_s_{task_id}"
        self._ensure_summary_session(
            account_id=account_id,
            user_id=user_id,
            source_session_id=session_id,
            summary_session_id=summary_session_id,
            task_id=task_id,
        )
        response = self._run_runner(
            messages=self._build_summary_prompt(
                original_prompt=original_prompt,
                summary_prompt=summary_prompt,
                subtask_results=subtask_results,
            ),
            session_id=summary_session_id,
            user_id=user_id,
            runner=self._get_runner_for_account(account_id),
        )
        return response.strip() if isinstance(response, str) else str(response).strip()

    def _build_summary_prompt(
        self,
        *,
        original_prompt: str,
        summary_prompt: str,
        subtask_results: list[dict[str, str]],
    ) -> str:
        result_blocks: list[str] = []
        for index, item in enumerate(subtask_results, start=1):
            sub_task_id = item.get("sub_task_id", "")
            sub_agent = item.get("sub_agent", "")
            task_prompt = item.get("task_prompt", "")
            result = item.get("result", "")
            result_blocks.append(
                "\n".join(
                    [
                        f"子任务 {index}",
                        f"sub_task_id: {sub_task_id}",
                        f"sub_agent: {sub_agent}",
                        f"task_prompt: {task_prompt}",
                        "result:",
                        result,
                    ]
                ).strip()
            )

        joined_results = "\n\n".join(result_blocks)
        return (
            "请根据用户最初的问题和所有子任务结果，生成面向用户的最终答案。\n\n"
            f"用户最初的问题：\n{original_prompt.strip()}\n\n"
            f"本汇总节点的任务要求：\n{summary_prompt.strip()}\n\n"
            "子任务结果：\n"
            f"{joined_results}"
        )

    def _ensure_summary_session(
        self,
        *,
        account_id: str,
        user_id: str,
        source_session_id: str,
        summary_session_id: str,
        task_id: str,
    ) -> None:
        account_id = resolve_account_id(account_id)
        self._run_on_runner_loop(
            ensure_agent_session(
                session_service=self.short_term_memory.session_service,
                app_name=self.APP_NAME,
                user_id=user_id,
                session_id=summary_session_id,
                state={
                    "accountId": account_id,
                    "taskId": task_id,
                    "sourceSessionId": source_session_id,
                },
                logger=logger,
            )
        )

    def _run_on_runner_loop(self, coro):
        runner_loop = getattr(self, "_runner_loop", None)
        if runner_loop is None:
            runner_loop = _BackgroundEventLoop("summary-agent-runner")
            self._runner_loop = runner_loop
        return runner_loop.run(coro)

    def _get_runner_for_account(self, account_id: str) -> Runner:
        base_runner = getattr(self, "runner", None)
        capabilities = getattr(self, "capabilities", None)
        memory_getter = getattr(capabilities, "long_term_memory_for_account", None)
        if memory_getter is None:
            return base_runner
        scoped_memory = memory_getter(account_id)
        if scoped_memory is getattr(self, "long_term_memory", None):
            return base_runner

        cache_key = account_id or "__unknown__"
        cache = getattr(self, "_account_runner_cache", None)
        if cache is None:
            self._account_runner_cache = {}
            cache = self._account_runner_cache
        cached = cache.get(cache_key)
        if cached is not None:
            return cached

        agent = self._build_agent(long_term_memory=scoped_memory)
        runner = Runner(
            agent=agent,
            session_service=self.short_term_memory.session_service,
            memory_service=scoped_memory,
            app_name=self.APP_NAME,
        )
        cache[cache_key] = runner
        return runner

    def _run_runner(
        self,
        *,
        messages: str,
        session_id: str,
        user_id: str,
        runner: Runner | None = None,
    ) -> str:
        return self._run_on_runner_loop(
            (runner or self.runner).run(
                messages=messages,
                session_id=session_id,
                user_id=user_id,
            )
        )

    def close(self) -> None:
        runner_loop = getattr(self, "_runner_loop", None)
        if runner_loop is not None:
            if self._owns_short_term_memory:
                try:
                    self._run_on_runner_loop(close_session_service(self.short_term_memory.session_service))
                except Exception as exc:
                    logger.warning("event=summary.close_failed error={}", str(exc))
            runner_loop.close()
            self._runner_loop = None
