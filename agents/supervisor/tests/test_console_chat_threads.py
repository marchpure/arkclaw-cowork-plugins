from __future__ import annotations

import os
import unittest
from typing import Any

from test_support import install_test_stubs

install_test_stubs()

# Force the in-memory backend for the API tests — exercising SQLite would
# either touch ~/.arkclaw or require tempdir bookkeeping. SqliteThreadStore
# has its own dedicated test below.
os.environ["CONSOLE_THREAD_STORE_BACKEND"] = "memory"

import console_state  # noqa: E402
import console_threads  # noqa: E402

console_state._STATE = None
console_threads._STORE = None

from fastapi.testclient import TestClient  # noqa: E402
from test_console_server import app  # noqa: E402

HEADERS_ALICE = {"X-Acct-Id": "acct-chat", "X-User-Id": "alice", "X-Session-Id": "test"}
HEADERS_BOB = {"X-Acct-Id": "acct-chat", "X-User-Id": "bob", "X-Session-Id": "test"}


def _alice_headers_for_thread(thread: dict) -> dict:
    """Build a request-header dict whose X-Session-Id matches the thread's
    minted session_id.

    `POST /api/threads` mints a unique session_id per thread (the store
    falls back to thread_id when no session_id is supplied in the body).
    The session-isolation check on `POST /api/threads/{tid}/messages`
    now rejects mismatches with 409, so every test that posts a message
    must pin its session header to the thread's actual session_id rather
    than the static "test" placeholder in HEADERS_ALICE.
    """
    return {**HEADERS_ALICE, "X-Session-Id": thread["session_id"]}


class DeprecatedChatSendRouteTests(unittest.TestCase):
    """@deprecated — exercises `POST /api/chat/send`, which is retained for
    backwards compatibility but is no longer the path the SPA uses. The
    SPA now goes through `POST /api/submit` (+ `GET /api/chat/stream/{tid}`
    for sync chat). Delete this class along with the route once no caller
    is observed in metrics.
    """

    def setUp(self) -> None:
        self.client = TestClient(app)

    def test_chat_without_llm_returns_echo_with_intent(self):
        # No CONSOLE_CHAT_LLM_KEY / MODEL_AGENT_API_KEY (test env is clean
        # unless the developer's shell has one — that's fine; assert the
        # shape, not the exact backend).
        res = self.client.post(
            "/api/chat/send",
            headers=HEADERS_ALICE,
            json={"prompt": "你好"},
        )
        self.assertEqual(200, res.status_code, res.text)
        # Deprecation hint headers should accompany every response.
        self.assertEqual("true", res.headers.get("Deprecation"))
        body = res.json()
        self.assertIn("intent_type", body)
        self.assertIn("backend", body)
        self.assertIn("answer", body)
        self.assertEqual("chat", body["mode"])

    def test_chat_with_uploaded_file_routes_to_file_qa(self):
        upload = self.client.post(
            "/api/files/upload",
            headers=HEADERS_ALICE,
            files={"file": ("policy.md", b"# Policy\n\nVendor net 30 days.", "text/markdown")},
        )
        self.assertEqual(200, upload.status_code, upload.text)

        res = self.client.post(
            "/api/chat/send",
            headers=HEADERS_ALICE,
            json={"prompt": "policy 里面文档说回款条款是什么？"},
        )
        self.assertEqual(200, res.status_code, res.text)
        body = res.json()
        # The IntentAgent routes "文档" / "文件" prompts to file_qa.
        self.assertEqual("file_qa", body["capability_type"])


class ThreadStoreApiTests(unittest.TestCase):
    def setUp(self) -> None:
        console_threads._STORE = None
        self.client = TestClient(app)

    def test_create_list_and_load_thread(self):
        created = self.client.post(
            "/api/threads",
            headers=HEADERS_ALICE,
            json={"title": "supplier"},
        )
        self.assertEqual(200, created.status_code, created.text)
        thread = created.json()["thread"]
        thread_id = thread["thread_id"]
        headers = _alice_headers_for_thread(thread)

        # appending a user message auto-fills title from "新对话" but our
        # explicit title wins.
        msg = self.client.post(
            f"/api/threads/{thread_id}/messages",
            headers=headers,
            json={"role": "user", "content": "vendor A vs vendor B?"},
        )
        self.assertEqual(200, msg.status_code, msg.text)

        listed = self.client.get("/api/threads", headers=HEADERS_ALICE)
        titles = [t["title"] for t in listed.json()["threads"]]
        self.assertIn("supplier", titles)

        full = self.client.get(f"/api/threads/{thread_id}", headers=HEADERS_ALICE)
        self.assertEqual(200, full.status_code, full.text)
        self.assertEqual(1, len(full.json()["messages"]))

    def test_auto_title_from_first_user_message(self):
        created = self.client.post("/api/threads", headers=HEADERS_ALICE, json={})
        thread = created.json()["thread"]
        thread_id = thread["thread_id"]
        self.client.post(
            f"/api/threads/{thread_id}/messages",
            headers=_alice_headers_for_thread(thread),
            json={"role": "user", "content": "对比供应商 A 和 B 的回款条款"},
        )
        listed = self.client.get("/api/threads", headers=HEADERS_ALICE)
        titles = [t["title"] for t in listed.json()["threads"] if t["thread_id"] == thread_id]
        self.assertTrue(titles[0].startswith("对比供应商"))

    def test_other_user_cannot_access_thread(self):
        created = self.client.post("/api/threads", headers=HEADERS_ALICE, json={})
        thread_id = created.json()["thread"]["thread_id"]
        res = self.client.get(f"/api/threads/{thread_id}", headers=HEADERS_BOB)
        # ThreadAccessDenied → 404 (we wrap it via the generic Exception handler).
        self.assertEqual(404, res.status_code)

    def test_delete_thread_excludes_from_list(self):
        created = self.client.post("/api/threads", headers=HEADERS_ALICE, json={})
        thread_id = created.json()["thread"]["thread_id"]
        self.client.delete(f"/api/threads/{thread_id}", headers=HEADERS_ALICE)
        listed = self.client.get("/api/threads", headers=HEADERS_ALICE)
        ids = {t["thread_id"] for t in listed.json()["threads"]}
        self.assertNotIn(thread_id, ids)

    def test_rename_thread(self):
        created = self.client.post("/api/threads", headers=HEADERS_ALICE, json={})
        thread_id = created.json()["thread"]["thread_id"]
        renamed = self.client.patch(
            f"/api/threads/{thread_id}",
            headers=HEADERS_ALICE,
            json={"title": "renamed"},
        )
        self.assertEqual(200, renamed.status_code)
        self.assertEqual("renamed", renamed.json()["thread"]["title"])

    def test_each_thread_gets_a_unique_session_id(self):
        first = self.client.post("/api/threads", headers=HEADERS_ALICE, json={}).json()["thread"]
        second = self.client.post("/api/threads", headers=HEADERS_ALICE, json={}).json()["thread"]
        # Both fall back to their own thread_id; just assert uniqueness +
        # that the field is non-empty (so it never collapses to the legacy
        # global "default-session" namespace).
        self.assertTrue(first["session_id"])
        self.assertTrue(second["session_id"])
        self.assertNotEqual(first["session_id"], second["session_id"])

    def test_messages_include_citations_when_persisted(self):
        created = self.client.post("/api/threads", headers=HEADERS_ALICE, json={})
        thread = created.json()["thread"]
        thread_id = thread["thread_id"]
        self.client.post(
            f"/api/threads/{thread_id}/messages",
            headers=_alice_headers_for_thread(thread),
            json={
                "role": "assistant",
                "content": "净 30 天 [1]",
                "citations": [{"file_id": "f1", "page": 3, "snippet": "Net 30"}],
                "metadata": {"backend": "llm:test"},
            },
        )
        full = self.client.get(f"/api/threads/{thread_id}", headers=HEADERS_ALICE)
        msg = full.json()["messages"][0]
        self.assertEqual(1, len(msg["citations"]))
        self.assertEqual("Net 30", msg["citations"][0]["snippet"])


class MessageFeedbackTests(unittest.TestCase):
    def setUp(self) -> None:
        console_threads._STORE = None
        self.client = TestClient(app)

    def _seed_message(self) -> tuple[str, str]:
        created = self.client.post("/api/threads", headers=HEADERS_ALICE, json={})
        thread = created.json()["thread"]
        thread_id = thread["thread_id"]
        msg_res = self.client.post(
            f"/api/threads/{thread_id}/messages",
            headers=_alice_headers_for_thread(thread),
            json={"role": "assistant", "content": "answer"},
        )
        return thread_id, msg_res.json()["message"]["message_id"]

    def test_feedback_round_trip_persists_rating(self):
        thread_id, message_id = self._seed_message()
        res = self.client.patch(
            f"/api/threads/{thread_id}/messages/{message_id}/feedback",
            headers=HEADERS_ALICE,
            json={"rating": "up", "comment": "useful"},
        )
        self.assertEqual(200, res.status_code, res.text)
        feedback = res.json()["message"]["metadata"]["feedback"]
        self.assertEqual("up", feedback["rating"])
        self.assertEqual("useful", feedback["comment"])

        # Reload the thread and verify rating survives.
        full = self.client.get(f"/api/threads/{thread_id}", headers=HEADERS_ALICE)
        m = next(m for m in full.json()["messages"] if m["message_id"] == message_id)
        self.assertEqual("up", m["metadata"]["feedback"]["rating"])

    def test_feedback_clear_with_empty_rating(self):
        thread_id, message_id = self._seed_message()
        self.client.patch(
            f"/api/threads/{thread_id}/messages/{message_id}/feedback",
            headers=HEADERS_ALICE,
            json={"rating": "down"},
        )
        cleared = self.client.patch(
            f"/api/threads/{thread_id}/messages/{message_id}/feedback",
            headers=HEADERS_ALICE,
            json={"rating": ""},
        )
        self.assertEqual(200, cleared.status_code, cleared.text)
        self.assertNotIn("feedback", cleared.json()["message"]["metadata"])

    def test_feedback_rejects_unknown_rating(self):
        thread_id, message_id = self._seed_message()
        res = self.client.patch(
            f"/api/threads/{thread_id}/messages/{message_id}/feedback",
            headers=HEADERS_ALICE,
            json={"rating": "meh"},
        )
        self.assertEqual(400, res.status_code)

    def test_feedback_other_user_denied(self):
        thread_id, message_id = self._seed_message()
        res = self.client.patch(
            f"/api/threads/{thread_id}/messages/{message_id}/feedback",
            headers=HEADERS_BOB,
            json={"rating": "up"},
        )
        self.assertEqual(404, res.status_code)


class ShareSnapshotTests(unittest.TestCase):
    def setUp(self) -> None:
        console_threads._STORE = None
        self.client = TestClient(app)

    def _seed_thread_with_two_messages(self) -> str:
        created = self.client.post("/api/threads", headers=HEADERS_ALICE, json={"title": "demo"})
        thread = created.json()["thread"]
        thread_id = thread["thread_id"]
        # Pin the post headers to the thread's actual session_id so the
        # backend's 4-tuple session check (now strict) does not 409.
        headers = _alice_headers_for_thread(thread)
        self.client.post(
            f"/api/threads/{thread_id}/messages",
            headers=headers,
            json={"role": "user", "content": "你好"},
        )
        self.client.post(
            f"/api/threads/{thread_id}/messages",
            headers=headers,
            json={"role": "assistant", "content": "你也好"},
        )
        return thread_id

    def test_share_snapshot_returns_token_and_url(self):
        thread_id = self._seed_thread_with_two_messages()
        res = self.client.post(f"/api/threads/{thread_id}/share", headers=HEADERS_ALICE)
        self.assertEqual(200, res.status_code, res.text)
        body = res.json()
        self.assertTrue(body["share_token"])
        self.assertIn(body["share_token"], body["share_url"])

    def test_share_snapshot_is_frozen_against_later_edits(self):
        thread_id = self._seed_thread_with_two_messages()
        # Pull the thread to learn its session_id for the post header.
        full = self.client.get(f"/api/threads/{thread_id}", headers=HEADERS_ALICE).json()
        headers = _alice_headers_for_thread(full["thread"])
        token = self.client.post(
            f"/api/threads/{thread_id}/share",
            headers=HEADERS_ALICE,
        ).json()["share_token"]
        # Append a third message after the share was minted.
        self.client.post(
            f"/api/threads/{thread_id}/messages",
            headers=headers,
            json={"role": "user", "content": "再补一句"},
        )
        snap = self.client.get(f"/api/share/{token}").json()["snapshot"]
        self.assertEqual(2, len(snap["messages"]))

    def test_share_snapshot_strips_identity_fields(self):
        thread_id = self._seed_thread_with_two_messages()
        token = self.client.post(
            f"/api/threads/{thread_id}/share",
            headers=HEADERS_ALICE,
        ).json()["share_token"]
        snap = self.client.get(f"/api/share/{token}").json()["snapshot"]
        self.assertNotIn("account_id", snap["thread"])
        self.assertNotIn("user_id", snap["thread"])

    def test_share_token_unknown_returns_404(self):
        res = self.client.get("/api/share/nonexistent")
        self.assertEqual(404, res.status_code)


class HistoryThreadingTests(unittest.TestCase):
    """`/api/submit` must hand the prior thread messages to the LLM call so
    follow-up turns ("再展开一下" / "那 Q3 呢") have antecedents. We don't
    have a real LLM in tests, so we patch `_llm_chat` to record the
    messages it would have sent.
    """

    def setUp(self) -> None:
        console_threads._STORE = None
        self.client = TestClient(app)
        # Make `_compose_answer` take the LLM-chat branch by giving it a key.
        os.environ["CONSOLE_CHAT_LLM_KEY"] = "test-key-for-history"

    def tearDown(self) -> None:
        os.environ.pop("CONSOLE_CHAT_LLM_KEY", None)

    def test_submit_forwards_thread_history_to_llm(self):
        """After the streaming refactor `/api/submit` no longer calls
        `_llm_chat` synchronously on the direct-answer path — it stashes
        the messages array on `task.deferred_llm` so the SSE route can
        do the actual streaming call. The contract this test pins is
        still 'history reaches the LLM call': verify it via the messages
        that get forwarded when the SSE route fires `_llm_chat_stream`.
        """
        import console_chat
        from console_threads import get_thread_store

        captured: dict[str, object] = {}

        async def _fake_llm_chat_stream(*, messages=None, **_kwargs):
            captured["messages"] = list(messages or [])
            # New signature yields (piece, finish_reason). Single-shot
            # "stop" so the SSE route doesn't try to auto-continue.
            yield "(stubbed answer)", "stop"

        original_stream = console_chat._llm_chat_stream
        console_chat._llm_chat_stream = _fake_llm_chat_stream  # type: ignore[assignment]
        try:
            thread = self.client.post(
                "/api/threads",
                headers=HEADERS_ALICE,
                json={"title": "history-test"},
            ).json()["thread"]
            tid = thread["thread_id"]
            # /api/submit will check that the request session matches
            # this thread's persisted session_id. Use the live store to
            # learn the real value rather than hard-coding "test".
            stored = get_thread_store().get_thread(
                account_id=HEADERS_ALICE["X-Acct-Id"],
                user_id=HEADERS_ALICE["X-User-Id"],
                thread_id=tid,
            )
            headers = {**HEADERS_ALICE, "X-Session-Id": stored.session_id}

            # Seed two turns by hand so /api/submit sees real prior context.
            self.client.post(
                f"/api/threads/{tid}/messages",
                headers=headers,
                json={"role": "user", "content": "第一轮问题"},
            )
            self.client.post(
                f"/api/threads/{tid}/messages",
                headers=headers,
                json={"role": "assistant", "content": "第一轮回答"},
            )

            res = self.client.post(
                "/api/submit",
                headers=headers,
                json={"prompt": "再展开一下", "thread_id": tid},
            )
            self.assertEqual(200, res.status_code, res.text)
            task_id = res.json()["task_id"]
            # Trigger the SSE route to consume the deferred_llm payload.
            self.client.get(f"/api/chat/stream/{task_id}", headers=headers)

            messages = captured.get("messages") or []
            self.assertIsInstance(messages, list)
            # Final shape: [...two prior turns, {role:user, content: current prompt}].
            self.assertEqual(3, len(messages))  # type: ignore[arg-type]
            self.assertEqual("user", messages[0]["role"])  # type: ignore[index]
            self.assertEqual("第一轮问题", messages[0]["content"])  # type: ignore[index]
            self.assertEqual("assistant", messages[1]["role"])  # type: ignore[index]
            self.assertEqual("user", messages[2]["role"])  # type: ignore[index]
            self.assertEqual("再展开一下", messages[2]["content"])  # type: ignore[index]
        finally:
            console_chat._llm_chat_stream = original_stream  # type: ignore[assignment]

    def test_history_normalizer_drops_error_bubbles_and_clips(self):
        import console_chat

        oversized = "x" * (console_chat._MAX_TURN_CHARS + 50)
        history = [
            {"role": "user", "content": "ok turn"},
            {"role": "assistant", "content": "⚠ adapter failed", "metadata": {"error": True}},
            {"role": "user", "content": ""},  # empty → dropped
            {"role": "system", "content": "ignored marker"},  # kept
            {"role": "assistant", "content": oversized, "metadata": {}},
        ]
        norm = console_chat._normalize_history(history)
        # Error bubble + empty turn dropped → 3 entries left.
        self.assertEqual(3, len(norm))
        self.assertNotIn("adapter failed", " ".join(m["content"] for m in norm))
        # The oversized turn is clipped, not truncated to empty.
        oversized_norm = norm[-1]["content"]
        self.assertLess(len(oversized_norm), console_chat._MAX_TURN_CHARS + 1)
        self.assertTrue(oversized_norm.endswith("…"))


class SubmitSessionScopeTests(unittest.TestCase):
    """`/api/submit` validates the (account, user, session, thread) tuple
    via SessionContextManager. These tests pin the four hard-fail paths."""

    def setUp(self) -> None:
        console_threads._STORE = None
        self.client = TestClient(app)

    def _make_thread(self, headers):
        return self.client.post(
            "/api/threads",
            headers=headers,
            json={"title": "scope-test"},
        ).json()["thread"]

    def test_session_mismatch_returns_409(self):
        thread = self._make_thread(HEADERS_ALICE)
        bad_headers = {**HEADERS_ALICE, "X-Session-Id": "definitely-not-the-thread-session"}
        res = self.client.post(
            "/api/submit",
            headers=bad_headers,
            json={"prompt": "ping", "thread_id": thread["thread_id"]},
        )
        # Distinguishable from 403/404 so the SPA can prompt a thread reload.
        self.assertEqual(409, res.status_code, res.text)

    def test_other_account_cannot_submit_to_my_thread(self):
        thread = self._make_thread(HEADERS_ALICE)
        # bob lives in acct-other; he tries to drive alice's thread.
        bad_headers = {"X-Acct-Id": "acct-other", "X-User-Id": "bob", "X-Session-Id": "anything"}
        res = self.client.post(
            "/api/submit",
            headers=bad_headers,
            json={"prompt": "leak?", "thread_id": thread["thread_id"]},
        )
        self.assertEqual(403, res.status_code, res.text)

    def test_unknown_thread_returns_404(self):
        res = self.client.post(
            "/api/submit",
            headers=HEADERS_ALICE,
            json={"prompt": "x", "thread_id": "thread-does-not-exist"},
        )
        self.assertEqual(404, res.status_code, res.text)


class CrossSessionWriteRejectionTests(unittest.TestCase):
    """The four leaky routes that used to silently accept cross-session
    requests because they only checked (account, user). After hardening:

      * POST /api/threads/{tid}/messages → 409 on mismatch (write side)
      * GET  /api/chat/stream/{task_id}  → 403 (read side; refuse-to-disclose)
      * GET  /api/tasks/{tid}/status     → 403
      * POST /api/tasks/{tid}/confirm    → 403

    The 409 vs 403 split is intentional: writes get a recoverable
    "session changed, retry after thread sync" hint; reads silently
    refuse so a wrong-session client can't probe task lifecycle.
    """

    def setUp(self) -> None:
        console_threads._STORE = None
        self.client = TestClient(app)

    def _create_task_in_session(self, prompt: str) -> tuple[str, dict]:
        """Create a thread + submit a prompt → returns (task_id, thread)."""
        thread = self.client.post(
            "/api/threads",
            headers=HEADERS_ALICE,
            json={"title": "task-test"},
        ).json()["thread"]
        headers = _alice_headers_for_thread(thread)
        res = self.client.post(
            "/api/submit",
            headers=headers,
            json={"prompt": prompt, "thread_id": thread["thread_id"]},
        )
        self.assertEqual(200, res.status_code, res.text)
        return res.json()["task_id"], thread

    # ---- POST /api/threads/{tid}/messages ----

    def test_append_message_rejects_cross_session(self):
        thread = self.client.post(
            "/api/threads",
            headers=HEADERS_ALICE,
            json={"title": "msg-test"},
        ).json()["thread"]
        bad_headers = {**HEADERS_ALICE, "X-Session-Id": "wrong-session"}
        res = self.client.post(
            f"/api/threads/{thread['thread_id']}/messages",
            headers=bad_headers,
            json={"role": "user", "content": "this should not persist"},
        )
        self.assertEqual(409, res.status_code, res.text)

    def test_append_message_passes_with_matching_session(self):
        """Positive case so the new check isn't blanket-failing."""
        thread = self.client.post(
            "/api/threads",
            headers=HEADERS_ALICE,
            json={"title": "msg-positive"},
        ).json()["thread"]
        res = self.client.post(
            f"/api/threads/{thread['thread_id']}/messages",
            headers=_alice_headers_for_thread(thread),
            json={"role": "user", "content": "matching session"},
        )
        self.assertEqual(200, res.status_code, res.text)

    def test_append_message_other_account_still_returns_403(self):
        """The new session check (409) must not collapse the existing
        tenant ACL response (403). Cross-tenant stays 403."""
        thread = self.client.post(
            "/api/threads",
            headers=HEADERS_ALICE,
            json={"title": "msg-acl"},
        ).json()["thread"]
        bob_headers = {"X-Acct-Id": "acct-other", "X-User-Id": "bob", "X-Session-Id": thread["session_id"]}
        res = self.client.post(
            f"/api/threads/{thread['thread_id']}/messages",
            headers=bob_headers,
            json={"role": "user", "content": "trespass"},
        )
        self.assertEqual(403, res.status_code, res.text)

    # ---- GET /api/chat/stream/{task_id} ----

    def test_chat_stream_rejects_cross_session(self):
        task_id, _thread = self._create_task_in_session("test stream")
        bad_headers = {**HEADERS_ALICE, "X-Session-Id": "wrong-session"}
        res = self.client.get(f"/api/chat/stream/{task_id}", headers=bad_headers)
        self.assertEqual(403, res.status_code, res.text)

    # ---- GET /api/tasks/{tid}/status ----

    def test_task_status_rejects_cross_session(self):
        task_id, _thread = self._create_task_in_session("test status")
        bad_headers = {**HEADERS_ALICE, "X-Session-Id": "wrong-session"}
        res = self.client.get(f"/api/tasks/{task_id}/status", headers=bad_headers)
        self.assertEqual(403, res.status_code, res.text)

    # ---- POST /api/tasks/{tid}/confirm ----

    def test_task_confirm_rejects_cross_session(self):
        task_id, _thread = self._create_task_in_session("test confirm")
        bad_headers = {**HEADERS_ALICE, "X-Session-Id": "wrong-session"}
        res = self.client.post(f"/api/tasks/{task_id}/confirm", headers=bad_headers)
        # Wrong session → 403, regardless of whether the task is in
        # awaiting_confirmation. Must fire BEFORE the status-409.
        self.assertEqual(403, res.status_code, res.text)

    def test_task_confirm_session_check_runs_before_status_check(self):
        """Pin the order: session 403 must come before status 409, so a
        wrong-session client can't probe task lifecycle by guessing
        whether the task is in awaiting_confirmation."""
        task_id, _thread = self._create_task_in_session("test ordering")
        bad_headers = {**HEADERS_ALICE, "X-Session-Id": "wrong-session"}
        res = self.client.post(f"/api/tasks/{task_id}/confirm", headers=bad_headers)
        # Must NOT be the 409 ("task not awaiting confirmation"). 403 is
        # the session-check response code.
        self.assertEqual(403, res.status_code, res.text)
        self.assertNotIn("awaiting_confirmation", res.text)


class ChatStreamLiveLLMTests(unittest.TestCase):
    """`chat_stream_route` branches on `task.deferred_llm`: when set, it
    opens a real streaming chat-completion and forwards token deltas;
    otherwise it chunks the cached `task.answer`. Pin both branches so
    the wire format stays identical and a future refactor doesn't quietly
    regress one path."""

    def setUp(self) -> None:
        console_threads._STORE = None
        self.client = TestClient(app)
        # Direct-answer + LLM-key path → /api/submit returns a task with
        # deferred_llm so /api/chat/stream/{tid} fires the live branch.
        os.environ["CONSOLE_CHAT_LLM_KEY"] = "test-key-for-stream"

    def tearDown(self) -> None:
        os.environ.pop("CONSOLE_CHAT_LLM_KEY", None)

    def _create_chat_task(self) -> tuple[str, dict]:
        thread = self.client.post(
            "/api/threads",
            headers=HEADERS_ALICE,
            json={"title": "live-stream-test"},
        ).json()["thread"]
        headers = _alice_headers_for_thread(thread)
        res = self.client.post(
            "/api/submit",
            headers=headers,
            json={"prompt": "say hi", "thread_id": thread["thread_id"]},
        )
        self.assertEqual(200, res.status_code, res.text)
        return res.json()["task_id"], thread

    def test_live_stream_forwards_llm_deltas_as_chunks(self):
        import console_chat

        async def _fake_stream(**_kwargs):
            # _llm_chat_stream now yields (piece, finish_reason) tuples;
            # tests patch with the same shape so the route can detect
            # natural-stop vs length-truncation.
            pieces = ["你好", "，", "我是 AI", " 助手", "。"]
            for i, piece in enumerate(pieces):
                last = i == len(pieces) - 1
                yield piece, ("stop" if last else None)

        original = console_chat._llm_chat_stream
        console_chat._llm_chat_stream = _fake_stream  # type: ignore[assignment]
        try:
            task_id, thread = self._create_chat_task()
            headers = _alice_headers_for_thread(thread)
            res = self.client.get(f"/api/chat/stream/{task_id}", headers=headers)
            self.assertEqual(200, res.status_code, res.text)
            body = res.text
            self.assertIn('"streaming": "live"', body)
            for piece in ["你好", "，", "我是 AI", " 助手", "。"]:
                self.assertIn(piece, body)
            self.assertIn("event: done", body)
            self.assertIn("你好，我是 AI 助手。", body)
        finally:
            console_chat._llm_chat_stream = original  # type: ignore[assignment]

    def test_live_stream_finishes_task_with_accumulated_answer(self):
        import console_chat
        from console_tasks import get_task_store

        async def _fake_stream(**_kwargs):
            yield "答案", "stop"

        original = console_chat._llm_chat_stream
        console_chat._llm_chat_stream = _fake_stream  # type: ignore[assignment]
        try:
            task_id, thread = self._create_chat_task()
            headers = _alice_headers_for_thread(thread)
            self.client.get(f"/api/chat/stream/{task_id}", headers=headers)
            task = get_task_store().get(
                account_id=HEADERS_ALICE["X-Acct-Id"],
                user_id=HEADERS_ALICE["X-User-Id"],
                task_id=task_id,
            )
            self.assertEqual("completed", task.status)
            self.assertEqual("答案", task.answer)
        finally:
            console_chat._llm_chat_stream = original  # type: ignore[assignment]

    def test_live_stream_empty_response_falls_back_to_failure_string(self):
        """When the model returns nothing (timeout, empty response) the
        stream finishes with the user-visible failure string rather than
        leaving the task answer empty."""
        import console_chat
        from console_tasks import get_task_store

        async def _fake_stream(**_kwargs):
            if False:
                yield "", None  # never executes — empty generator

        original = console_chat._llm_chat_stream
        console_chat._llm_chat_stream = _fake_stream  # type: ignore[assignment]
        try:
            task_id, thread = self._create_chat_task()
            headers = _alice_headers_for_thread(thread)
            res = self.client.get(f"/api/chat/stream/{task_id}", headers=headers)
            self.assertIn("（LLM 调用失败）", res.text)
            task = get_task_store().get(
                account_id=HEADERS_ALICE["X-Acct-Id"],
                user_id=HEADERS_ALICE["X-User-Id"],
                task_id=task_id,
            )
            self.assertEqual("（LLM 调用失败）", task.answer)
        finally:
            console_chat._llm_chat_stream = original  # type: ignore[assignment]

    def test_live_stream_auto_continues_on_length_finish_reason(self):
        """When the model emits finish_reason='length' (still wanted to
        write more), the SSE route should append a 继续 follow-up and
        re-stream until the model returns finish_reason='stop' or the
        auto-continue budget runs out. The SPA sees one continuous
        chunk stream and one final done event."""
        import console_chat
        from console_tasks import get_task_store

        call_count = {"n": 0}

        async def _fake_stream(**_kwargs):
            call_count["n"] += 1
            if call_count["n"] == 1:
                yield "第一段", None
                yield "未写完", "length"  # truncated
            else:
                yield "续上的", None
                yield "结尾。", "stop"

        original = console_chat._llm_chat_stream
        console_chat._llm_chat_stream = _fake_stream  # type: ignore[assignment]
        try:
            task_id, thread = self._create_chat_task()
            headers = _alice_headers_for_thread(thread)
            res = self.client.get(f"/api/chat/stream/{task_id}", headers=headers)
            self.assertEqual(200, res.status_code, res.text)
            self.assertEqual(2, call_count["n"], "expected exactly one auto-continue")
            self.assertIn("第一段", res.text)
            self.assertIn("未写完", res.text)
            self.assertIn("续上的", res.text)
            self.assertIn("结尾。", res.text)
            # `continued: 1` reported in the done payload.
            self.assertIn('"continued": 1', res.text)
            task = get_task_store().get(
                account_id=HEADERS_ALICE["X-Acct-Id"],
                user_id=HEADERS_ALICE["X-User-Id"],
                task_id=task_id,
            )
            self.assertEqual("第一段未写完续上的结尾。", task.answer)
        finally:
            console_chat._llm_chat_stream = original  # type: ignore[assignment]

    def test_live_stream_auto_continue_caps_at_max_budget(self):
        """A misbehaving model that always reports length-truncation
        should NOT loop forever — auto-continue is hard-capped at 2."""
        import console_chat

        call_count = {"n": 0}

        async def _fake_stream(**_kwargs):
            call_count["n"] += 1
            yield f"段{call_count['n']}", "length"  # always truncated

        original = console_chat._llm_chat_stream
        console_chat._llm_chat_stream = _fake_stream  # type: ignore[assignment]
        try:
            task_id, thread = self._create_chat_task()
            headers = _alice_headers_for_thread(thread)
            self.client.get(f"/api/chat/stream/{task_id}", headers=headers)
            # Initial call + 2 auto-continues = 3 total.
            self.assertEqual(3, call_count["n"])
        finally:
            console_chat._llm_chat_stream = original  # type: ignore[assignment]

    def test_cached_branch_still_works_for_adapter_tasks(self):
        """Adapter-fronted tasks land an eager answer at submit time and
        have NO deferred_llm. The SSE route must keep chunking that
        cached answer rather than trying to call the LLM."""
        import console_chat
        from console_tasks import MockTaskStore, get_task_store

        # Inject a task with a baked answer and no deferred_llm, mimicking
        # what file_qa / multimodal adapter paths produce.
        store: MockTaskStore = get_task_store()  # type: ignore[assignment]
        # Use the thread shape so the session check passes.
        thread = self.client.post("/api/threads", headers=HEADERS_ALICE, json={}).json()["thread"]
        task = store.create(
            account_id=HEADERS_ALICE["X-Acct-Id"],
            user_id=HEADERS_ALICE["X-User-Id"],
            session_id=thread["session_id"],
            thread_id=thread["thread_id"],
            prompt="x",
            intent_type="single_capability",
            grounding_status="allowed",
            capability_type="file_qa",
            capability_name="file_qa",
            notes=[],
            answer="adapter answer 123",
            citations=[],
            status="running",
            deferred_llm=None,
        )

        # Patch streaming to fail loudly if called — adapter tasks must
        # not touch the LLM in the SSE route.
        async def _should_not_call(**_kwargs):
            raise AssertionError("cached branch must not invoke _llm_chat_stream")
            yield ""  # unreachable

        original = console_chat._llm_chat_stream
        console_chat._llm_chat_stream = _should_not_call  # type: ignore[assignment]
        try:
            headers = _alice_headers_for_thread(thread)
            res = self.client.get(f"/api/chat/stream/{task.task_id}", headers=headers)
            self.assertEqual(200, res.status_code)
            self.assertIn('"streaming": "cached"', res.text)
            self.assertIn("adapter answer 123", res.text)
        finally:
            console_chat._llm_chat_stream = original  # type: ignore[assignment]


class CompactRouteTests(unittest.TestCase):
    """`POST /api/threads/{tid}/compact`.

    The default NoopSummarizer keeps the route honest: it returns
    `compacted=false` rather than minting a junk checkpoint. Injecting a
    deterministic summarizer flips that to `compacted=true` so the
    persistence path is exercised."""

    def setUp(self) -> None:
        console_threads._STORE = None
        import console_routes
        from session_context import NoopSummarizer

        console_routes._reset_session_context_manager()
        # Pin Noop explicitly — the runtime default now picks LLMSummarizer
        # whenever MODEL_AGENT_API_KEY is set, which would make this test
        # call out to the real LLM (and pollute deterministic CI runs).
        console_routes._set_session_summarizer(NoopSummarizer())
        self.client = TestClient(app)

    def tearDown(self) -> None:
        import console_routes

        console_routes._set_session_summarizer(None)
        console_routes._reset_session_context_manager()

    def _make_thread_with_session(self, headers):
        thread = self.client.post(
            "/api/threads",
            headers=headers,
            json={},
        ).json()["thread"]
        # session_id is generated server-side; use it on subsequent calls.
        return thread["thread_id"], {**headers, "X-Session-Id": thread["session_id"]}

    def test_compact_returns_false_with_no_summarizer(self):
        tid, hdrs = self._make_thread_with_session(HEADERS_ALICE)
        # Seed some history first so there's something to compact.
        for i in range(4):
            self.client.post(
                f"/api/threads/{tid}/messages",
                headers=hdrs,
                json={"role": "user", "content": f"msg {i}"},
            )
        res = self.client.post(f"/api/threads/{tid}/compact", headers=hdrs)
        self.assertEqual(200, res.status_code, res.text)
        body = res.json()
        self.assertFalse(body["compacted"])
        self.assertEqual(tid, body["context"]["thread_id"])

    def test_compact_persists_with_real_summarizer(self):
        import console_routes
        from session_context import SummaryResult

        class _Always(object):
            async def summarize(self, **_kwargs):
                return SummaryResult(
                    summary_text="fake-summary-of-prior-context",
                    retained_facts=[{"goal": "test"}],
                )

        console_routes._set_session_summarizer(_Always())

        tid, hdrs = self._make_thread_with_session(HEADERS_ALICE)
        # Compaction needs at least one message older than the recent
        # window — defaults are 12 recent + ~16KB trigger, so seed ~20
        # turns to guarantee the older slice is non-empty.
        for i in range(20):
            self.client.post(
                f"/api/threads/{tid}/messages",
                headers=hdrs,
                json={"role": "user", "content": f"q-{i}" + ("x" * 200)},
            )
        res = self.client.post(f"/api/threads/{tid}/compact", headers=hdrs)
        self.assertEqual(200, res.status_code, res.text)
        body = res.json()
        self.assertTrue(body["compacted"], body)
        self.assertTrue(body["context"]["checkpoint_id"])

    def test_compact_refuses_session_mismatch(self):
        tid, hdrs = self._make_thread_with_session(HEADERS_ALICE)
        bad = {**hdrs, "X-Session-Id": "stale-tab-session"}
        res = self.client.post(f"/api/threads/{tid}/compact", headers=bad)
        self.assertEqual(409, res.status_code, res.text)

    def test_compact_refuses_other_account(self):
        tid, _ = self._make_thread_with_session(HEADERS_ALICE)
        other = {"X-Acct-Id": "acct-other", "X-User-Id": "bob", "X-Session-Id": "x"}
        res = self.client.post(f"/api/threads/{tid}/compact", headers=other)
        self.assertEqual(403, res.status_code, res.text)


class AdapterNotLeakingHistoryTests(unittest.TestCase):
    """When intent routing dispatches to an MCP / sandbox / file_qa
    adapter, the AdapterRequest must carry only the current prompt —
    NOT the prior chat history."""

    def setUp(self) -> None:
        console_threads._STORE = None
        import console_routes

        console_routes._reset_session_context_manager()
        self.client = TestClient(app)

    def test_adapter_receives_only_current_prompt(self):
        # Build state once and stub the file_qa adapter to capture what
        # arrives.
        import console_state

        state = console_state.get_state()
        captured: dict[str, Any] = {}

        original_execute = state.file_qa.execute

        async def _spy_execute(request, **kwargs):
            captured["task_prompt"] = request.task_prompt
            captured["root_goal"] = request.root_goal
            captured["context"] = request.context
            return await original_execute(request, **kwargs)

        state.file_qa.execute = _spy_execute  # type: ignore[method-assign]
        try:
            thread = self.client.post(
                "/api/threads",
                headers=HEADERS_ALICE,
                json={},
            ).json()["thread"]
            tid = thread["thread_id"]
            hdrs = {**HEADERS_ALICE, "X-Session-Id": thread["session_id"]}

            # Make prior history reasonably long, then upload a file so
            # the file_qa adapter is routed.
            for i in range(3):
                self.client.post(
                    f"/api/threads/{tid}/messages",
                    headers=hdrs,
                    json={"role": "user", "content": f"prior-{i}"},
                )
            up = self.client.post(
                "/api/files/upload",
                headers=hdrs,
                files={"file": ("p.md", b"# Policy\n\nNet 30 days.", "text/markdown")},
            )
            self.assertEqual(200, up.status_code, up.text)
            res = self.client.post(
                "/api/submit",
                headers=hdrs,
                json={"prompt": "policy 文档里付款条款是什么", "thread_id": tid},
            )
            self.assertEqual(200, res.status_code, res.text)
            # The adapter must NOT have seen any prior history text in
            # its task_prompt / root_goal / context fields.
            self.assertEqual("policy 文档里付款条款是什么", captured["task_prompt"])
            self.assertEqual("policy 文档里付款条款是什么", captured["root_goal"])
            self.assertEqual("", captured["context"])
            for field_name in ("task_prompt", "root_goal", "context"):
                self.assertNotIn("prior-0", captured[field_name])
                self.assertNotIn("prior-1", captured[field_name])
                self.assertNotIn("prior-2", captured[field_name])
        finally:
            state.file_qa.execute = original_execute  # type: ignore[method-assign]


class ProjectsApiTests(unittest.TestCase):
    def setUp(self) -> None:
        console_threads._STORE = None
        self.client = TestClient(app)

    def test_create_and_list_projects(self):
        created = self.client.post(
            "/api/projects",
            headers=HEADERS_ALICE,
            json={"name": "Phoenix", "description": "Migration project"},
        )
        self.assertEqual(200, created.status_code)
        listed = self.client.get("/api/projects", headers=HEADERS_ALICE)
        names = [p["name"] for p in listed.json()["projects"]]
        self.assertIn("Phoenix", names)

    def test_create_project_requires_name(self):
        res = self.client.post("/api/projects", headers=HEADERS_ALICE, json={})
        self.assertEqual(400, res.status_code)


if __name__ == "__main__":
    unittest.main()
