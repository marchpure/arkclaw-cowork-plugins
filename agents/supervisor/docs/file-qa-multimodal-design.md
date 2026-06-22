# File QA + Multimodal Capability Design

让 ArkClaw lite 的聊天窗口处理真实工作材料：上传 → 解析 → 索引 → 检索 →
带引用回答 → 删除/过期。本文档定义元数据 / ACL / 生命周期 / 解析 pipeline /
索引切分 / file_qa 与 multimodal adapter 的契约。

相关代码：
- `files/`：metadata、ACL、生命周期、parser、chunker、ChunkIndex、ingest、`parse_file_v1` skill
- `file_qa/`：FileQAAdapter（3 种 scope + citation）
- `multimodal/`：MultimodalAdapter phase 1（OCR / VQA → 索引）
- 现成测试：`tests/test_files_store.py`、`tests/test_files_pipeline.py`、
  `tests/test_file_qa_adapter.py`、`tests/test_multimodal_adapter.py`

## 1. 目标与非目标

In-scope：
- 上传入口的 metadata 模型、文件归属 / 租户 / 用户 / 权限 / 生命周期。
- 解析 pipeline：文本 / Markdown 直跑；PDF / DOCX / PPTX / XLSX / 图片走可插拔 parser；解析作为 `parse_file_v1` sandbox skill。
- 工作区索引：per `(account_id, user_id)` 隔离，可按 `file_id` / `session_id` / `recent_seconds` / `media_kind` 过滤。
- File QA：三种 scope（`explicit_files` / `session_recent` / `cross_file`）+ 完整 citation 契约。
- Multimodal phase 1：图片 / PDF 页 OCR + 图表描述 → 索引 → 检索；音视频暂留接口拒绝。
- 与现有 Sandbox / MCP / CapabilityRegistry / Executor 全链路对齐。

Out-of-scope（先不做）：
- Phase 2 raw image VQA（无 OCR 走多模态模型）→ 接口已留，实现后插。
- 音视频转写 / 理解 → 显式拒绝，避免静默失败。
- 真实 embedding 模型 → 当前 `InMemoryChunkIndex` 是 TF-IDF + cosine；prod 切换到 viking-backed 实现。
- 端到端 LLM 合成 → adapter 只产 citation 包，由 chat / planner 层做自然语言合成。

## 2. 总体架构

```
Chat Upload
   │
   ▼
FileIngestService.register_upload   ──► FileMetadataStore (UPLOADED + iDriver 路径)
   │
   ▼
SandboxAdapter → parse_file_v1 skill ──► FileIngestService.parse_and_index
                                              │
                                              ├─ ParserRegistry.parse(mime)
                                              ├─ chunk_document(file_id, doc)
                                              ├─ ChunkIndex.upsert(chunks)
                                              └─ store.transition(INDEXED)

Chat Query
   │
   ▼
Planner emits capability_type=file_qa / multimodal
   │
   ▼
Executor → FileQAAdapter / MultimodalAdapter
   │            │
   │            ├─ ChunkScope (account_id, user_id, file_ids, recent, media_kinds)
   │            ├─ TF-IDF cosine retrieval (per-tenant hard filter)
   │            ├─ citations = [{file_id, page, char_offset, bbox, snippet, score, ...}]
   │            └─ audit.emit
   │
   ▼
Chat UI renders snippet + page + bbox links
```

## 3. 数据模型

### 3.1 FileRecord / FileACL / FileLifecycle

```python
FileRecord(
    file_id, name, mime_type, size_bytes, sha256, idriver_path,
    acl=FileACL(owner_user_id, account_id, share_scope, project_id?, shared_user_ids, shared_account_ids),
    lifecycle=FileLifecycle(state, created_at, updated_at, expires_at, deleted_at, parse_error),
    session_id, metadata,
)
```

`share_scope` 取值：`private`（仅 owner） / `project`（owner + shared_user_ids） /
`account`（同 account 全员） / `public`（cross-account，admin 显式开）。
`FileACL.can_access(account_id, user_id)` 是唯一鉴权入口；
所有 store/list/get/transition 都过它。

### 3.2 生命周期状态机

```
UPLOADED ─► PARSING ─► INDEXED ─► SOFT_DELETED ─► PURGED
                  └─► PARSE_FAILED ─► PARSING (retry) / SOFT_DELETED
```

`_ALLOWED_TRANSITIONS` 强制；任何不合法转移抛 `FileLifecycleError`。
`purge_expired()` 把 `SOFT_DELETED` 或 `expires_at <= now` 的记录推到 `PURGED`。

### 3.3 iDriver 路径规范

```
{root}/{account_id}/{user_id}/files/{file_id}/{safe_name}
```

- `root` 由 `SUPERVISOR_FILES_IDRIVER_ROOT`（默认 `/idriver`）配置。
- `safe_name` 把 `/` 和 `\` 都替换为 `_`。
- sandbox skill 的 `idriver_workdir` 必须落在该 path 之下，否则被沙箱 mock 拒绝。

### 3.4 Chunk 模型

```python
FileChunk(
    chunk_id="f-id:00012",
    file_id, page, text,
    char_offset, char_length,  # 让 UI 可以高亮到原文 span
    bbox=(x0,y0,x1,y1)|None,   # PDF/image 时必填
    table_id="", cell_range="",
    media_kind="text"|"table"|"ocr"|"image_description",
    metadata,
)
```

`chunker.chunk_document(...)` 用「段落贪心 + 800 字符目标 + 120 字符 overlap」
策略；表格 / 图片 OCR / 图片描述 各自独立成块，不要混进正文，避免检索时把
解释性文字盖过事实块。

## 4. 解析 Pipeline

### 4.1 Parser 接口

```python
class FileParser(Protocol):
    def supports(self, mime_type: str) -> bool: ...
    async def parse(self, *, mime_type, idriver_path, raw_bytes=None) -> ParsedDocument: ...
```

内置：
- `PlainTextParser` — `text/plain`, `.txt`, `.log`, `.csv`；按 `\f` 分页。
- `MarkdownParser` — `text/markdown`, `.md`。

PDF / DOCX / PPTX / XLSX / 图片：通过 `CallableParser` 包装外部库
（pdfplumber / Marker / python-docx / python-pptx / openpyxl / pytesseract）
后 `ParserRegistry.parsers.append(...)` 注册。**故意不在仓库里强依赖任何一个**，
避免本地装一堆重依赖；接口稳定就可以无缝换 parser 做 A/B。

### 4.2 `parse_file_v1` sandbox skill

`files.parse_skill.ParseFileSkill` 是一个 `SkillHandler`：

```python
inputs = {"file_id": "<file_id>"}
→ ingest.parse_and_index(account_id, user_id, file_id)
→ return (exit_code=0|1, message, [SandboxArtifact("parse_result.json", metadata={file_id,state,parse_error})])
```

注册：

```python
from sandbox import InMemorySandboxClient
from files import register_parse_skill, FileIngestService
client = InMemorySandboxClient()
register_parse_skill(client, ingest_service)
```

之后 Planner 输出 `capability_type="skills_sandbox"` + `metadata.skill_id="parse_file_v1"` +
`metadata.inputs={"file_id":...}` 就走完整 sandbox 状态机（提交 / 轮询 / 超时 /
取消 / artifact / 审计），不需要单独造一套异步解析队列。

## 5. ChunkIndex 抽象

```python
class ChunkIndex(Protocol):
    def upsert(*, account_id, user_id, chunks, session_id="") -> int: ...
    def delete_file(*, account_id, file_id) -> int: ...
    def search(*, query: str, scope: ChunkScope, top_k: int = 5) -> list[ChunkHit]: ...
    def list_files(*, account_id, user_id) -> list[str]: ...
```

`ChunkScope`：

```python
ChunkScope(
    account_id, user_id,          # 必填，硬隔离
    file_ids=frozenset(),
    session_id="",
    recent_seconds=None,
    media_kinds=frozenset(),      # 只想要 "ocr" / "image_description" 时用
)
```

内置 `InMemoryChunkIndex` 用 TF-IDF + 余弦：
- 中文 / 英文混合：`re.compile(r"[\w一-鿿]+", re.UNICODE)` tokenize 后 lower。
- 倒排表略简化（postings dict 直接持有 tf + norm），适合每用户百级文件量。
- `delete_file` 真删（postings + df 立即扣减）；TTL / 软删由 metadata store 触发。

prod 切换到 viking-backed 实现：实现同样的 Protocol、把 namespace key 用
`(account_id, user_id)` 哈希前缀即可，adapter 无感。

## 6. File QA Adapter（3 种 scope）

`metadata.mode` 三个值：

| mode | metadata 必填 | 行为 |
|---|---|---|
| `explicit_files` | `file_ids: [...]` | 在指定文件里检索 top_k |
| `session_recent` | （可选 `recent_limit`） | 通过 metadata_store 找当前 session 最近的 N 个文件，仅在它们里面检索 |
| `cross_file` | `file_ids: [a, b, ...]` (≥2) | per-file 独立检索 `per_file_k`，合并排序取 top_k；保证每个文件都有 evidence |

返回结构（adapter 不调用 LLM，只产可验证的证据包）：

```json
{
  "state": "completed",
  "result": "问题：... 命中片段：...",
  "artifact_id": "file_qa::<task_id>::<step_id>",
  "artifacts": "[{...artifact_ref...}]",
  "metadata": {
    "sources": [{"source_id": "file-a", "source_type": "file"}],
    "artifacts": [{"artifact_id": "...", "kind": "citation_package"}],
    "mode": "...",
    "question": "...",
    "citations": [
      {"source_id", "source_type", "file_id", "page", "char_offset", "char_length",
       "bbox", "table_id", "cell_range", "media_kind",
       "chunk_id", "snippet", "score"}
    ],
    "per_file_hits": {"file-a": 2, "file-b": 1},
    "file_ids": [...],
    "hit_count": N
  }
}
```

`per_file_hits` 在 cross_file 模式特别重要——前端可以渲染「来自 A 的 N 条
证据 / 来自 B 的 M 条证据」对比卡片。

### 6.1 Planner 怎么用

Planner 输出 step 示例：

```json
{
  "sub_task_id": "1",
  "sub_task_name": "对比两份供应商合同",
  "capability_type": "file_qa",
  "capability_name": "file_qa",
  "task_prompt": "对比 vendor_a / vendor_b 的回款条款",
  "metadata": {
    "mode": "cross_file",
    "file_ids": ["<vendor_a_file_id>", "<vendor_b_file_id>"],
    "question": "回款条款对比"
  }
}
```

## 7. Multimodal Adapter（phase 1）

- 入参：`metadata.file_id` 必填；`metadata.hint` 可选传给 describer；`metadata.question` 决定要不要在写入索引后立刻检索。
- describer 接口：

```python
class MultimodalDescriber:
    async def describe(*, record, raw_bytes=None, hint="") -> Iterable[MultimodalDescription]: ...

MultimodalDescription(text, page, bbox, image_id, is_ocr)
```

- 内置 `StubDescriber`（测试用）；生产实现可包 Tesseract / Vision LLM。
- 把 describe 结果转成 `ParsedImage` → `chunk_document` → 写入 `ChunkIndex`，
  之后 file_qa / 后续 multimodal 调用都能看到。
- 支持 mime：`image/*` 和 `application/pdf`（PDF 用作多页图源）；
  `audio/*`、`video/*` 在 phase 1 显式拒绝（`state=failed`），让上层清楚不是
  零命中而是不支持。

## 8. 安全 / 隔离

| 维度 | 保护机制 |
|---|---|
| 跨账户 | `FileACL.can_access` + `ChunkScope.account_id` 双重过滤 |
| 跨用户 private 文件 | `FileACL` 仅 owner；index `IndexedChunk.user_id != scope.user_id` 直接拒绝 |
| 跨用户 project 文件 | shared_user_ids 显式枚举 |
| 跨用户 account 文件 | 同 account 内可见，cross-account 仍拦截 |
| 越界写盘 | iDriver 路径由 `build_idriver_path` 拼，sandbox mock 还会再 chroot |
| 超时 / 过期 | `FileLifecycle.expires_at` + `purge_expired()` 清理 |
| 删除 | `soft_delete` 只有 owner 能调；删除时同步 `ChunkIndex.delete_file` |

## 9. 配置 / Wire 到主流程

`capabilities.py::_build_file_components()` 由两个 env 控制：

```bash
export SUPERVISOR_ENABLE_FILE_QA=true
export SUPERVISOR_FILES_IDRIVER_ROOT=/idriver
export SUPERVISOR_FILES_TTL_DAYS=30
export SUPERVISOR_ENABLE_MULTIMODAL=true   # 可选
```

打开后 `SupervisorCapabilities` 多出：
`file_metadata_store / file_chunk_index / file_parser_registry / file_ingest_service /
file_qa_adapter / file_qa_executor_adapter / multimodal_adapter / multimodal_executor_adapter`。

`Executor.__init__` 自动把它们 `register_adapter` 到
`CapabilityType.FILE_QA` 和 `CapabilityType.MULTIMODAL`，
Planner 不需要做任何额外配置。

## 10. 风险 & 后续

- **PDF 表格质量**：先做接口、再插实现；不要 commit 任何单一 parser 当默认。
- **大文件超 context**：当前 chunker 是简单段落贪心，超长文件应走 map-reduce 合成（建议放到 chat 层而不是 adapter 层）。
- **多模态 phase 2**：raw image VQA，要 Vision LLM 调用 + cost 控制 + safety filter。
- **embedding 升级**：TF-IDF 对中文短查询效果一般，等接 viking embedding 后改实现。
- **citation 防幻觉**：合成层应启用 "answer tokens must overlap citation tokens" 的简单 verifier，否则前端容易看到引用了但内容编造的情况。

## 11. 测试矩阵

| 文件 | 场景 |
|---|---|
| `tests/test_files_store.py` (9 case) | ACL private / project / account 可见性；跨账户隔离；list 过滤 session 与 active；状态机非法转移拒绝；soft_delete 仅 owner；purge 过期 |
| `tests/test_files_pipeline.py` (7 case) | 文本+表格+OCR 切片；citation char_offset > 0；register_upload 默认 UPLOADED；parse_and_index 推进到 INDEXED 且可检索；无 parser 时 PARSE_FAILED；index 用户级隔离；delete_file 真删 |
| `tests/test_file_qa_adapter.py` (7 case) | explicit_files 返回完整 citation；缺 file_ids 拒绝；session_recent 自动从 store 拉文件；cross_file 保证每个 file 都有 evidence；少于 2 个 file 拒绝；跨用户拿不到他人 chunk；`metadata.sources/citations/artifacts` 结构合法 |
| `tests/test_multimodal_adapter.py` (4 case) | OCR + caption → 入 index + 检索；video/* 拒绝；缺 file_id 拒绝；跨用户拒绝 |
