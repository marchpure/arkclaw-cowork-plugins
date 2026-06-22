from __future__ import annotations

import math
import re
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Callable, Iterable, Protocol

from .chunker import FileChunk
from .errors import FileIndexError


@dataclass(frozen=True)
class IndexedChunk:
    chunk: FileChunk
    account_id: str
    user_id: str
    indexed_at: float


@dataclass(frozen=True)
class ChunkScope:
    """Filters applied at retrieval time. Tenant fields are mandatory.

    File scope semantics:
      * `file_ids` set → return only chunks from those files (intersected with
        access control).
      * `recent_seconds` set → restrict to chunks indexed within that window.
      * Both unset → search anything visible to (account_id, user_id).
    """

    account_id: str
    user_id: str
    file_ids: frozenset[str] = frozenset()
    session_id: str = ""
    recent_seconds: float | None = None
    media_kinds: frozenset[str] = frozenset()


@dataclass(frozen=True)
class ChunkHit:
    chunk: FileChunk
    score: float


class ChunkIndex(Protocol):
    def upsert(
        self,
        *,
        account_id: str,
        user_id: str,
        chunks: Iterable[FileChunk],
        session_id: str = "",
    ) -> int: ...

    def delete_file(self, *, account_id: str, file_id: str) -> int: ...

    def search(
        self,
        *,
        query: str,
        scope: ChunkScope,
        top_k: int = 5,
    ) -> list[ChunkHit]: ...

    def list_files(self, *, account_id: str, user_id: str) -> list[str]: ...

    def head_chunks(
        self,
        *,
        scope: ChunkScope,
        per_file: int = 3,
    ) -> list[FileChunk]: ...


_TOKEN = re.compile(r"[\w一-鿿]+", re.UNICODE)
_CJK = re.compile(r"[一-鿿]")


def _tokenize(text: str) -> list[str]:
    # ASCII runs stay as one lowercased token. CJK runs lack natural word
    # boundaries here (no jieba), so emit char unigrams + adjacent bigrams —
    # standard "no segmenter" recipe that lets a query like "筹备会" still
    # overlap with a chunk that says "筹备会议". Bigrams matter because
    # unigrams alone have near-uniform DF across docs and lose ranking signal.
    tokens: list[str] = []
    for match in _TOKEN.findall(text or ""):
        if _CJK.search(match):
            chars = list(match)
            tokens.extend(chars)
            tokens.extend(chars[i] + chars[i + 1] for i in range(len(chars) - 1))
        else:
            tokens.append(match.lower())
    return tokens


@dataclass
class _Posting:
    chunk_id: str
    tf: dict[str, int]
    norm: float


@dataclass
class InMemoryChunkIndex:
    """Compact TF-IDF + cosine in-memory index.

    Trade-off vs a real vector store: deterministic, no external dependency,
    good enough for hundreds of files per user. For tenants going past
    that, swap this implementation behind `ChunkIndex` for a viking-backed
    one — the surface is intentionally narrow.
    """

    clock: Callable[[], float] = field(default=time.time)
    _chunks: dict[str, IndexedChunk] = field(default_factory=dict)
    _postings: dict[str, _Posting] = field(default_factory=dict)
    _df: Counter[str] = field(default_factory=Counter)
    _by_file: dict[tuple[str, str], list[str]] = field(default_factory=dict)
    _by_session: dict[tuple[str, str], list[str]] = field(default_factory=dict)

    def upsert(
        self,
        *,
        account_id: str,
        user_id: str,
        chunks: Iterable[FileChunk],
        session_id: str = "",
    ) -> int:
        count = 0
        now = self.clock()
        for chunk in chunks:
            if not chunk.text.strip():
                continue
            if not chunk.chunk_id:
                raise FileIndexError("chunk_id is required")
            if chunk.chunk_id in self._chunks:
                self._remove_chunk(chunk.chunk_id)
            tokens = _tokenize(chunk.text)
            if not tokens:
                continue
            tf = Counter(tokens)
            norm = math.sqrt(sum(weight * weight for weight in tf.values()))
            self._chunks[chunk.chunk_id] = IndexedChunk(
                chunk=chunk,
                account_id=account_id,
                user_id=user_id,
                indexed_at=now,
            )
            self._postings[chunk.chunk_id] = _Posting(chunk_id=chunk.chunk_id, tf=dict(tf), norm=norm)
            for term in tf:
                self._df[term] += 1
            self._by_file.setdefault((account_id, chunk.file_id), []).append(chunk.chunk_id)
            if session_id:
                self._by_session.setdefault((account_id, session_id), []).append(chunk.chunk_id)
            count += 1
        return count

    def _remove_chunk(self, chunk_id: str) -> None:
        posting = self._postings.pop(chunk_id, None)
        if posting is None:
            return
        for term in posting.tf:
            self._df[term] -= 1
            if self._df[term] <= 0:
                self._df.pop(term, None)
        entry = self._chunks.pop(chunk_id, None)
        if entry is None:
            return
        key = (entry.account_id, entry.chunk.file_id)
        if key in self._by_file:
            self._by_file[key] = [cid for cid in self._by_file[key] if cid != chunk_id]
            if not self._by_file[key]:
                self._by_file.pop(key)

    def delete_file(self, *, account_id: str, file_id: str) -> int:
        chunk_ids = list(self._by_file.get((account_id, file_id), []))
        for cid in chunk_ids:
            self._remove_chunk(cid)
        return len(chunk_ids)

    def list_files(self, *, account_id: str, user_id: str) -> list[str]:
        out: set[str] = set()
        for (acct, file_id), chunk_ids in self._by_file.items():
            if acct != account_id:
                continue
            for cid in chunk_ids:
                entry = self._chunks.get(cid)
                if entry is None:
                    continue
                # owner-shared scope is enforced upstream via FileMetadataStore;
                # the index only filters by the (account_id, user_id) that
                # originally indexed the chunk.
                if entry.user_id == user_id:
                    out.add(file_id)
                    break
        return sorted(out)

    def search(
        self,
        *,
        query: str,
        scope: ChunkScope,
        top_k: int = 5,
    ) -> list[ChunkHit]:
        query_tokens = _tokenize(query)
        if not query_tokens or not self._chunks:
            return []
        n_docs = max(1, len(self._chunks))
        query_tf = Counter(query_tokens)
        query_vec: dict[str, float] = {}
        for term, count in query_tf.items():
            df = self._df.get(term, 0)
            if df == 0:
                continue
            idf = math.log(1 + n_docs / df)
            query_vec[term] = count * idf
        if not query_vec:
            return []
        query_norm = math.sqrt(sum(weight * weight for weight in query_vec.values()))

        now = self.clock()
        accumulator: dict[str, float] = defaultdict(float)
        for term, q_weight in query_vec.items():
            df = self._df.get(term, 0)
            if df == 0:
                continue
            idf = math.log(1 + n_docs / df)
            # Iterate chunks that contain this term by scanning postings whose
            # tf has it. For a small index this is fast enough; a real impl
            # would keep an inverted list.
            for chunk_id, posting in self._postings.items():
                tf = posting.tf.get(term)
                if not tf:
                    continue
                accumulator[chunk_id] += q_weight * tf * idf

        hits: list[ChunkHit] = []
        for chunk_id, raw_score in accumulator.items():
            entry = self._chunks.get(chunk_id)
            if entry is None:
                continue
            if not self._matches_scope(entry, scope, now):
                continue
            posting = self._postings.get(chunk_id)
            if posting is None or posting.norm == 0 or query_norm == 0:
                continue
            score = raw_score / (posting.norm * query_norm)
            hits.append(ChunkHit(chunk=entry.chunk, score=score))

        hits.sort(key=lambda hit: hit.score, reverse=True)
        return hits[:top_k]

    def head_chunks(
        self,
        *,
        scope: ChunkScope,
        per_file: int = 3,
    ) -> list[FileChunk]:
        """Return the first `per_file` chunks of each file in `scope.file_ids`,
        ordered by (page, char_offset).

        Designed as a fallback for the case where TF-IDF search returns
        zero hits (e.g. the user asks "what does this file say" in Chinese
        about a file whose content has only ASCII tokens, giving zero
        query/content overlap). Surfacing the document head lets the
        synthesizer at least describe what's in the file rather than
        emitting an empty-state diagnostic.

        Honours the full ChunkScope (account/user/session/media_kinds).
        Returns `[]` when no file_ids requested.
        """
        if not scope.file_ids:
            return []
        now = self.clock()
        out: list[FileChunk] = []
        for file_id in scope.file_ids:
            chunk_ids = self._by_file.get((scope.account_id, file_id), [])
            collected: list[FileChunk] = []
            for cid in chunk_ids:
                entry = self._chunks.get(cid)
                if entry is None:
                    continue
                if not self._matches_scope(entry, scope, now):
                    continue
                collected.append(entry.chunk)
            collected.sort(key=lambda c: (c.page or 0, c.char_offset or 0))
            out.extend(collected[:per_file])
        return out

    def _matches_scope(
        self,
        entry: IndexedChunk,
        scope: ChunkScope,
        now: float,
    ) -> bool:
        if entry.account_id != scope.account_id:
            return False
        # User isolation is hard by default. The FileMetadataStore is the
        # only place ACL widening can be expressed; at index level we only
        # serve chunks that this user originally indexed.
        if entry.user_id != scope.user_id:
            return False
        if scope.file_ids and entry.chunk.file_id not in scope.file_ids:
            return False
        if scope.media_kinds and entry.chunk.media_kind not in scope.media_kinds:
            return False
        if scope.recent_seconds is not None:
            if (now - entry.indexed_at) > scope.recent_seconds:
                return False
        if scope.session_id:
            chunk_ids = self._by_session.get((entry.account_id, scope.session_id), [])
            if entry.chunk.chunk_id not in chunk_ids:
                return False
        return True


__all__ = [
    "ChunkHit",
    "ChunkIndex",
    "ChunkScope",
    "InMemoryChunkIndex",
    "IndexedChunk",
]
