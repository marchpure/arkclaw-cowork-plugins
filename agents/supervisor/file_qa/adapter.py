"""File QA adapter.

Supports three retrieval modes (all stamped onto `AdapterRequest.metadata`):

  * `mode=explicit_files`  + `file_ids=[...]`            "只问这个文件"
  * `mode=session_recent`  + `limit=N`                   "问最近上传的 N 个"
  * `mode=cross_file`      + `file_ids=[a, b, ...]`      "跨文件对比" (per-file retrieval, then merge)

In every mode the returned `metadata.citations` array is the canonical
contract a chat UI needs to render clickable references:
    {file_id, page, char_offset, char_length, bbox?, snippet, score}.

The adapter does NOT call an LLM. It returns a structured envelope with
citations; the planner / chat layer is responsible for the natural-language
synthesis on top of those snippets. Keeping synthesis out of the adapter
makes the citation contract verifiable in unit tests.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from adapter_contract import (
    AdapterContractError,
    ArtifactRef,
    CitationRef,
    SourceRef,
    build_adapter_error_result,
    build_adapter_result,
    require_adapter_context,
)
from capability_registry import AdapterRequest, CapabilityAdapter
from files import (
    ChunkHit,
    ChunkScope,
    FileChunk,
    FileMetadataStore,
)
from files.index import ChunkIndex

AuditSink = Callable[[dict[str, Any]], Awaitable[None]]


_DEFAULT_MAX_CITATIONS = 8
_DEFAULT_PER_FILE_K = 4
_DEFAULT_RECENT_LIMIT = 5
_SESSION_RECENT_WINDOW_SECONDS = 7 * 24 * 3600  # 7 days, conservative for "recent"


@dataclass(frozen=True)
class FileQARequest:
    account_id: str
    user_id: str
    session_id: str
    task_id: str
    step_id: str
    question: str
    mode: str = "explicit_files"
    file_ids: tuple[str, ...] = ()
    top_k: int = _DEFAULT_MAX_CITATIONS
    per_file_k: int = _DEFAULT_PER_FILE_K
    recent_limit: int = _DEFAULT_RECENT_LIMIT


@dataclass
class FileQAAdapter:
    """Thin retrieval adapter; bring your own LLM for synthesis."""

    metadata_store: FileMetadataStore
    chunk_index: ChunkIndex
    audit_sink: AuditSink | None = None

    async def execute(self, request: AdapterRequest) -> dict[str, Any]:
        try:
            require_adapter_context(request, adapter_name="file_qa")
        except AdapterContractError as exc:
            return self._fail(
                str(exc),
                error_class="AdapterContractError",
                error_code="adapter_context_invalid",
            )
        metadata = dict(request.metadata or {})
        qa_request = self._coerce_request(request, metadata)
        try:
            hits = self._retrieve(qa_request)
        except Exception as exc:
            await self._audit(qa_request, status="failed", error=str(exc))
            return self._fail(str(exc))
        await self._audit(qa_request, status="completed", hit_count=len(hits))
        auto_bind_notice = str(metadata.get("auto_bind_notice") or "").strip()
        return self._success(qa_request, hits, auto_bind_notice=auto_bind_notice)

    # ---- retrieval ----------------------------------------------------------

    def _retrieve(self, req: FileQARequest) -> list[ChunkHit]:
        # The "scope_fallback" string ends up in the response metadata so
        # the SPA can render a hint ("we used user-wide files because the
        # current session had none"). Default to empty → no fallback fired.
        self._last_scope_fallback = ""

        if req.mode == "explicit_files":
            if not req.file_ids:
                raise ValueError("explicit_files mode requires file_ids")
            scope = ChunkScope(
                account_id=req.account_id,
                user_id=req.user_id,
                file_ids=frozenset(req.file_ids),
            )
            hits = self.chunk_index.search(query=req.question, scope=scope, top_k=req.top_k)
            if hits:
                return hits
            # Search returned 0 hits even though the caller explicitly
            # pinned these file_ids. Most common cause: the question
            # shares no tokens with the file content (CN query on
            # hex-only file, English question on a CN doc, …). Surface
            # the document HEAD so the synthesizer can at least describe
            # what's in the file rather than "we found nothing".
            head = self.chunk_index.head_chunks(scope=scope, per_file=3)
            # Mark these with score=0.0 so downstream sorting still works
            # and so the SPA can distinguish lexical vs head-fallback hits.
            return [ChunkHit(chunk=c, score=0.0) for c in head]

        if req.mode == "session_recent":
            file_ids, fallback = self._resolve_recent_files(req)
            self._last_scope_fallback = fallback
            if not file_ids:
                return []
            scope = ChunkScope(
                account_id=req.account_id,
                user_id=req.user_id,
                file_ids=frozenset(file_ids),
                recent_seconds=_SESSION_RECENT_WINDOW_SECONDS,
            )
            return self.chunk_index.search(query=req.question, scope=scope, top_k=req.top_k)

        if req.mode == "cross_file":
            if not req.file_ids or len(req.file_ids) < 2:
                raise ValueError("cross_file mode requires at least two file_ids")
            merged: list[ChunkHit] = []
            for file_id in req.file_ids:
                scope = ChunkScope(
                    account_id=req.account_id,
                    user_id=req.user_id,
                    file_ids=frozenset({file_id}),
                )
                hits = self.chunk_index.search(query=req.question, scope=scope, top_k=req.per_file_k)
                merged.extend(hits)
            # Sort cross-file results by score but preserve per-file
            # representation so the synthesis layer sees evidence from every
            # file rather than the winner monopolising the top-K.
            merged.sort(key=lambda h: h.score, reverse=True)
            return merged[: req.top_k]

        raise ValueError(f"unknown file_qa mode {req.mode!r}")

    def _resolve_recent_files(self, req: FileQARequest) -> tuple[list[str], str]:
        """Resolve the file_id set for `session_recent` mode.

        Returns `(file_ids, fallback)`.

        **Strict session isolation.** Only files uploaded under the
        request's `session_id` are eligible. We do NOT silently widen
        to user-wide files when the current session has none — that
        previously caused cross-thread content bleed (user opened
        thread B, asked about a file from thread A, and got citations
        from yet a third unrelated file because the fallback search
        ran across everything they ever uploaded).

        Callers wanting cross-thread retrieval must explicitly use
        `mode=explicit_files` with concrete `file_ids`, or
        `mode=cross_file`. There is no quiet auto-widen.

        `fallback` is "" when the session had files, or "none" when it
        didn't. The "user_wide" tier is deliberately removed. The
        adapter still surfaces `metadata.scope_fallback` so SPAs can
        render an empty-state hint ("upload a file to this thread or
        pick one explicitly").
        """
        scoped = self.metadata_store.list_for_user(
            account_id=req.account_id,
            user_id=req.user_id,
            session_id=req.session_id,
            limit=req.recent_limit,
        )
        active_scoped = [r.file_id for r in scoped if r.is_active()]
        if active_scoped:
            return active_scoped, ""
        return [], "none"

    def _enrich_citations_with_file_name(
        self,
        req: FileQARequest,
        citations: list[dict[str, Any]],
    ) -> None:
        """Look up `record.name` for any citation whose chunk metadata lacks
        `file_name`, in place. Cuts one metadata-store hit per distinct
        file_id (typically 1–3 across a result set).

        Failures are non-fatal: missing records, ACL denials, store
        exceptions — all swallowed. Rendering then falls back to the
        existing `file_id[:8]` heuristic, which is exactly the old
        behaviour, so this enrichment is purely additive.
        """
        needs: set[str] = set()
        for c in citations:
            meta = c.get("metadata") or {}
            if meta.get("file_name"):
                continue
            fid = str(c.get("file_id") or c.get("source_id") or "")
            if fid:
                needs.add(fid)
        if not needs:
            return
        name_by_id: dict[str, str] = {}
        for file_id in needs:
            try:
                record = self.metadata_store.get(
                    file_id=file_id,
                    account_id=req.account_id,
                    user_id=req.user_id,
                )
            except Exception:
                # FileNotFound, FileAccessDenied, store errors — none
                # are render-blocking. Skip silently.
                continue
            name = (getattr(record, "name", "") or "").strip()
            if name:
                name_by_id[file_id] = name
        if not name_by_id:
            return
        for c in citations:
            fid = str(c.get("file_id") or c.get("source_id") or "")
            if fid not in name_by_id:
                continue
            meta = dict(c.get("metadata") or {})
            if meta.get("file_name"):
                continue
            meta["file_name"] = name_by_id[fid]
            c["metadata"] = meta

    # ---- request coercion ---------------------------------------------------

    def _coerce_request(self, request: AdapterRequest, metadata: dict[str, Any]) -> FileQARequest:
        mode = str(metadata.get("mode") or "explicit_files")
        file_ids_raw = metadata.get("file_ids") or ()
        if isinstance(file_ids_raw, (str, bytes)):
            file_ids = (str(file_ids_raw),)
        else:
            file_ids = tuple(str(f) for f in file_ids_raw)
        question = str(metadata.get("question") or request.task_prompt or "").strip()
        if not question:
            raise ValueError("file_qa requires either metadata.question or task_prompt")
        return FileQARequest(
            account_id=request.account_id,
            user_id=request.user_id,
            session_id=request.session_id,
            task_id=request.task_id,
            step_id=request.step_id,
            question=question,
            mode=mode,
            file_ids=file_ids,
            top_k=int(metadata.get("top_k") or _DEFAULT_MAX_CITATIONS),
            per_file_k=int(metadata.get("per_file_k") or _DEFAULT_PER_FILE_K),
            recent_limit=int(metadata.get("recent_limit") or _DEFAULT_RECENT_LIMIT),
        )

    # ---- result shaping -----------------------------------------------------

    def _success(
        self,
        req: FileQARequest,
        hits: list[ChunkHit],
        *,
        auto_bind_notice: str = "",
    ) -> dict[str, Any]:
        citations = [_citation_payload(hit) for hit in hits]
        # When the chunker / parser didn't stamp `file_name` into chunk
        # metadata, the SPA falls back to the file_id hex (e.g.
        # "32f6c6c7"), which is unreadable. Resolve the real filename
        # from the metadata store once per distinct file_id and inject
        # it into the citation metadata blob before downstream rendering.
        self._enrich_citations_with_file_name(req, citations)
        sources = _source_payloads(req, hits)
        artifact_id = f"file_qa::{req.task_id}::{req.step_id}"
        artifacts = [
            ArtifactRef(
                artifact_id=artifact_id,
                kind="citation_package",
                name="file_qa_citations.json",
                metadata={"citation_count": len(citations), "mode": req.mode},
            )
        ]
        per_file = _per_file_breakdown(hits)
        # When the current session yielded nothing, compute a SAFE
        # hint of files the user has elsewhere in their workspace —
        # filename only, no content. Lets the diagnostic message tell
        # the user "your files are in another thread, here's how to
        # use them" instead of leaving them confused about "no chunks".
        files_elsewhere: list[dict[str, Any]] = []
        if not citations and req.mode == "session_recent" and req.session_id:
            try:
                wide = self.metadata_store.list_for_user(
                    account_id=req.account_id,
                    user_id=req.user_id,
                    limit=20,
                )
            except Exception:
                wide = []
            for rec in wide:
                rec_session = getattr(rec, "session_id", "") or ""
                if not getattr(rec, "is_active", lambda: True)():
                    continue
                if rec_session == req.session_id:
                    continue
                files_elsewhere.append(
                    {
                        "name": rec.name,
                        "session_id_abbrev": rec_session[:8] if rec_session else "",
                        "file_id": rec.file_id,
                    }
                )
                if len(files_elsewhere) >= 5:
                    break
        text_summary = _render_citations_summary(
            req.question,
            citations,
            files_elsewhere=files_elsewhere,
        )
        # When the orchestrator auto-bound user-wide files (because the
        # current thread had nothing uploaded), prepend a transparency
        # notice so the user sees which files were used rather than
        # getting citations from "somewhere".
        if auto_bind_notice:
            text_summary = f"{auto_bind_notice}\n\n{text_summary}"
        return build_adapter_result(
            state="completed",
            result=text_summary,
            artifact_id=artifact_id,
            sources=sources,
            citations=citations,
            artifacts=artifacts,
            metadata={
                "mode": req.mode,
                "question": req.question,
                "per_file_hits": per_file,
                "file_ids": list(req.file_ids),
                "hit_count": len(hits),
                # "" = current session had files, "none" = nothing in
                # session (and we deliberately do not auto-widen).
                "scope_fallback": getattr(self, "_last_scope_fallback", ""),
                "files_elsewhere": files_elsewhere,
            },
        )

    def _fail(
        self,
        message: str,
        *,
        error_class: str = "FileQAError",
        error_code: str = "file_qa_failed",
    ) -> dict[str, Any]:
        return build_adapter_error_result(
            message=message,
            error_class=error_class,
            error_code=error_code,
        )

    async def _audit(
        self,
        req: FileQARequest,
        *,
        status: str,
        hit_count: int = 0,
        error: str = "",
    ) -> None:
        if self.audit_sink is None:
            return
        payload = {
            "event": "file_qa.call",
            "status": status,
            "mode": req.mode,
            "account_id": req.account_id,
            "user_id": req.user_id,
            "session_id": req.session_id,
            "task_id": req.task_id,
            "step_id": req.step_id,
            "file_id_count": len(req.file_ids),
            "hit_count": hit_count,
            "error": error,
        }
        try:
            await self.audit_sink(payload)
        except Exception:  # pragma: no cover - audit is best-effort
            pass


_CITATION_SNIPPET_CAP = 480


def _citation_payload(hit: ChunkHit) -> dict[str, Any]:
    chunk: FileChunk = hit.chunk
    # The drawer renders this snippet uncut, so the cap should be wide
    # enough to carry a paragraph of context (not just a clause). The
    # inline-bullet view in `_render_citations_summary` re-trims to 160
    # chars via `_normalise_snippet`, so a longer API snippet doesn't
    # bloat the chat bubble — only the drawer benefits.
    if len(chunk.text) <= _CITATION_SNIPPET_CAP:
        snippet = chunk.text
    else:
        snippet = chunk.text[: _CITATION_SNIPPET_CAP - 3] + "..."
    return CitationRef(
        source_id=chunk.file_id,
        source_type="file",
        citation_id=chunk.chunk_id,
        page=chunk.page,
        char_offset=chunk.char_offset,
        char_length=chunk.char_length,
        bbox=list(chunk.bbox) if chunk.bbox else None,
        snippet=snippet,
        score=hit.score,
        metadata={
            "table_id": chunk.table_id,
            "cell_range": chunk.cell_range,
            "media_kind": chunk.media_kind,
            "chunk_id": chunk.chunk_id,
        },
    ).to_dict()


def _source_payloads(req: FileQARequest, hits: list[ChunkHit]) -> list[SourceRef]:
    seen: set[str] = set()
    sources: list[SourceRef] = []
    for hit in hits:
        file_id = hit.chunk.file_id
        if file_id in seen:
            continue
        seen.add(file_id)
        sources.append(
            SourceRef(
                source_id=file_id,
                source_type="file",
                account_id=req.account_id,
                user_id=req.user_id,
                metadata={"session_id": req.session_id},
            )
        )
    return sources


def _per_file_breakdown(hits: list[ChunkHit]) -> dict[str, int]:
    breakdown: dict[str, int] = {}
    for hit in hits:
        breakdown[hit.chunk.file_id] = breakdown.get(hit.chunk.file_id, 0) + 1
    return breakdown


def _file_display_name(citation: dict[str, Any]) -> str:
    """Prefer human-readable name; fall back to short id."""
    meta = citation.get("metadata") or {}
    name = (meta.get("file_name") or "").strip()
    if name:
        return name
    file_id = str(citation.get("file_id") or citation.get("source_id") or "")
    return file_id[:8] if file_id else "(unknown file)"


def _group_citations_by_file(citations: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for c in citations:
        key = str(c.get("file_id") or c.get("source_id") or "")
        grouped.setdefault(key, []).append(c)
    return grouped


_EMPTY_CITATIONS_MARKDOWN_BASE = "\n".join(
    [
        "在当前对话里没有找到与问题相关的文件内容。",
        "",
        "常见原因：",
        "- 文件还在解析或索引中（刚上传的文件需要几秒钟）",
        "- 文件已索引，但内容跟你的问题不匹配，试试换种问法或更具体的关键词",
        "- 当前对话还没上传文件",
    ]
)


def _render_files_elsewhere_hint(files: list[dict[str, Any]]) -> str:
    """Render the "you have N files in other threads" hint.

    Filename only — no content, no full session_id (only first 8 chars
    of session for orientation). Safe to display in the answer text.

    Strict per-session isolation means a file uploaded in thread A
    isn't visible to a query in thread B. This hint surfaces "yes,
    you do have files, just not in THIS thread" so the user knows
    OpenClaw isn't broken — they just need to re-upload here.
    """
    if not files:
        return ""
    lines = [
        "",
        f"💡 你在其他对话里上传过 {len(files)} 个文件：",
    ]
    for f in files:
        lines.append(f"- {f.get('name', '(未命名)')}")
    lines.extend(
        [
            "",
            "由于对话之间相互独立，要在本对话引用这些文件请重新上传一份。",
        ]
    )
    return "\n".join(lines)


_SNIPPET_HARD_CAP = 160

# Matches any run of whitespace (spaces, tabs, line breaks). Used to fold
# PDF-extracted text — which often carries mid-word hard breaks (字\n符)
# from the underlying extractor — into a single readable line per bullet.
_WHITESPACE_RUN = re.compile(r"\s+")


def _normalise_snippet(raw: str) -> str:
    """Collapse whitespace + apply a hard cap so a bullet renders on one line.

    The adapter pre-truncates to ≤280 chars + "..." in `_citation_payload`;
    `_SNIPPET_HARD_CAP` is the visual cap for the bullet list. Multi-line
    snippets used to be preserved as markdown hard breaks (`  \\n`), which
    looked clean for prose but disastrous for PDF-extracted text where each
    page wraps mid-word. The drawer still shows the full untruncated text,
    so collapsing here only affects the inline preview.
    """
    text = raw or ""
    if text.endswith("..."):
        text = text[:-3] + "…"
    # Collapse any whitespace run (incl. PDF mid-word breaks) into one space
    # so a bullet renders as a single logical line. Full content is still
    # available in the sources drawer for users who want context.
    text = _WHITESPACE_RUN.sub(" ", text).strip()
    if len(text) > _SNIPPET_HARD_CAP:
        text = text[: _SNIPPET_HARD_CAP - 1] + "…"
    return text


def _render_citations_summary(
    _question: str,
    citations: list[dict[str, Any]],
    *,
    files_elsewhere: list[dict[str, Any]] | None = None,
) -> str:
    if not citations:
        body = _EMPTY_CITATIONS_MARKDOWN_BASE
        if files_elsewhere:
            body = body + "\n" + _render_files_elsewhere_hint(files_elsewhere)
        return body

    # Stamp the 1-based index onto each citation BEFORE grouping. This
    # index matches the `[N]` anchors built by the SPA's sources drawer
    # (`renderSourcesDrawer` in webui/app.js), so a bullet like `[3] p4 — …`
    # is click-mappable to the third entry in the drawer below.
    indexed: list[dict[str, Any]] = []
    for i, c in enumerate(citations, start=1):
        # Shallow copy + add the index field so we don't mutate the
        # caller's dicts (which are also the API response payload).
        merged = dict(c)
        merged["_render_index"] = i
        indexed.append(merged)

    grouped = _group_citations_by_file(indexed)
    # Sort hits within a file by render index — preserves the
    # citation-array order (which the retrieval layer already ranked by
    # relevance) and keeps the [N] sequence monotonic per file. Stable
    # for users scanning top-to-bottom.
    for hits in grouped.values():
        hits.sort(key=lambda c: int(c.get("_render_index") or 0))
    # Sort file groups by hit count desc, then by display name for stability.
    file_keys_sorted = sorted(
        grouped.keys(),
        key=lambda k: (-len(grouped[k]), _file_display_name(grouped[k][0])),
    )

    total_hits = sum(len(v) for v in grouped.values())
    lines: list[str] = [f"> 在 **{len(grouped)} 个文件 / {total_hits} 处片段** 中找到与问题相关的内容："]

    for key in file_keys_sorted:
        hits = grouped[key]
        display = _file_display_name(hits[0])
        lines.append("")
        lines.append(f"### 📄 {display}  *({len(hits)} hits)*")
        lines.append("")
        for hit in hits:
            snippet = _normalise_snippet(str(hit.get("snippet") or ""))
            page = hit.get("page")
            idx = hit.get("_render_index")
            prefix = f"**[{idx}]** " if idx else ""
            if page:
                lines.append(f"- {prefix}p{page} — {snippet}")
            else:
                lines.append(f"- {prefix}{snippet}")

    return "\n".join(lines)


class FileQAExecutorAdapter(CapabilityAdapter):
    """Tiny wrapper kept for symmetry with MCP / Sandbox executor bridges."""

    def __init__(self, adapter: FileQAAdapter) -> None:
        self._adapter = adapter

    async def execute(self, request: AdapterRequest) -> dict[str, Any]:
        return await self._adapter.execute(request)


__all__ = [
    "FileQAAdapter",
    "FileQAExecutorAdapter",
    "FileQARequest",
]
