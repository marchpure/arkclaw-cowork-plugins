# Adapter Result Contract

## 状态

Done：`adapter_contract.py` 已成为非 A2A adapter 的共享契约层。

覆盖范围：

- `file_qa/adapter.py`
- `multimodal/adapter.py`
- `mcp_adapter/adapter.py`
- `sandbox/adapter.py`

测试：

- `tests/test_adapter_contract.py`
- `tests/test_file_qa_adapter.py`
- `tests/test_multimodal_adapter.py`
- `tests/test_mcp_adapter.py`
- `tests/test_sandbox_adapter.py`

## 强制上下文

所有 adapter 执行前必须校验这些字段非空：

- `account_id`
- `user_id`
- `session_id`
- `task_id`
- `step_id`

任何缺失都返回：

```json
{
  "state": "failed",
  "metadata": {
    "error_class": "AdapterContractError",
    "error_code": "adapter_context_invalid"
  }
}
```

这条规则的目的不是“参数好看”，而是避免空租户、空用户或空会话导致跨租户检索、跨用户文件读取、错误任务回写或 sandbox 审计缺失。

## 统一返回 Envelope

adapter 仍保留 executor 兼容字段：

```json
{
  "a2a_task_id": "",
  "state": "completed",
  "result": "human-readable summary",
  "artifact_id": "artifact-id",
  "artifacts": "[...]",
  "metadata": {}
}
```

新增统一结构放在 `metadata`：

```json
{
  "metadata": {
    "sources": [],
    "citations": [],
    "artifacts": []
  }
}
```

## Source

`SourceRef` 描述结果来自哪里。

```json
{
  "source_id": "file-1",
  "source_type": "file",
  "title": "contract.pdf",
  "uri": "",
  "account_id": "acct",
  "user_id": "alice",
  "metadata": {}
}
```

常见 `source_type`：

- `file`
- `mcp_tool`
- `sandbox_skill`
- 后续预留：`web_page`、`enterprise_knowledge_doc`、`task`

## Citation

`CitationRef` 描述可展示、可追踪的引用片段。

```json
{
  "source_id": "file-1",
  "source_type": "file",
  "file_id": "file-1",
  "citation_id": "chunk-1",
  "page": 2,
  "char_offset": 120,
  "char_length": 80,
  "bbox": null,
  "snippet": "payment terms net 30 days",
  "score": 0.91,
  "chunk_id": "chunk-1"
}
```

说明：

- `file_id` 是兼容字段，统一语义以 `source_id` 为准。
- File QA 和 Multimodal 必须返回 citation。
- MCP / Sandbox 可以只返回 source + artifact，除非工具结果本身可引用。

## Artifact

`ArtifactRef` 描述产物引用，不能默认塞完整内容。

```json
{
  "artifact_id": "sandbox-artifact-1",
  "kind": "file",
  "name": "report.md",
  "source_id": "code_sandbox",
  "idriver_path": "/idriver/acct/alice/report.md",
  "size_bytes": 128,
  "metadata": {}
}
```

当前映射：

- File QA：`kind=citation_package`
- Multimodal：`kind=multimodal_observation_package`
- MCP：`kind=mcp_content`
- Sandbox：真实 sandbox artifact，保留 `idriver_path`

## 扩展要求

新增 adapter 必须：

1. 调用 `require_adapter_context(...)`。
2. 成功结果用 `build_adapter_result(...)`。
3. 失败结果用 `build_adapter_error_result(...)`。
4. 在 `metadata.sources/citations/artifacts` 中返回标准结构。
5. 增加 contract test，至少覆盖缺失 `session_id` 拒绝执行。

Todo：

- AI Search adapter 接入后，把搜索结果映射为 `source_type=web_page` + citation。
- Enterprise Knowledge adapter 接入后，把知识库文档映射为 `source_type=enterprise_knowledge_doc`。
- TaskServer 持久 artifact 后，把 `ArtifactRef` 与远端 artifact id 做双向映射。
