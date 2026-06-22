from __future__ import annotations

import os
import tempfile
import unittest

from test_support import install_test_stubs

install_test_stubs()

from console_threads import (  # noqa: E402
    SqliteThreadStore,
    ThreadAccessDenied,
    ThreadNotFound,
)


class SqliteThreadStoreSurvivesRestart(unittest.TestCase):
    """The console claimed to persist chat history, but the default
    InMemoryThreadStore silently dropped everything on restart — which
    rendered the share-link feature unable to reproduce context after
    the process recycled. These tests pin the SQLite-backed store to that
    survival guarantee.
    """

    def setUp(self) -> None:
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.tmp.close()
        self.db_path = self.tmp.name

    def tearDown(self) -> None:
        try:
            os.unlink(self.db_path)
        except OSError:
            pass

    def _fresh_store(self) -> SqliteThreadStore:
        return SqliteThreadStore(db_path=self.db_path)

    def test_thread_messages_survive_process_restart(self):
        s = self._fresh_store()
        thread = s.create_thread(account_id="acct", user_id="alice", title="供应商对账")
        s.append_message(
            account_id="acct",
            user_id="alice",
            thread_id=thread.thread_id,
            role="user",
            content="VendorA 的付款条款？",
        )
        s.append_message(
            account_id="acct",
            user_id="alice",
            thread_id=thread.thread_id,
            role="assistant",
            content="Net 30 days，10 天内提前结算可享 2% 折扣。",
        )
        del s

        reborn = self._fresh_store()
        again = reborn.get_thread(
            account_id="acct",
            user_id="alice",
            thread_id=thread.thread_id,
        )
        self.assertEqual(thread.thread_id, again.thread_id)
        self.assertEqual(thread.session_id, again.session_id)

        messages = reborn.list_messages(
            account_id="acct",
            user_id="alice",
            thread_id=thread.thread_id,
        )
        self.assertEqual(2, len(messages))
        self.assertEqual("user", messages[0].role)
        self.assertEqual("VendorA 的付款条款？", messages[0].content)

    def test_share_snapshot_resolvable_after_restart(self):
        s = self._fresh_store()
        thread = s.create_thread(account_id="acct", user_id="alice")
        s.append_message(
            account_id="acct",
            user_id="alice",
            thread_id=thread.thread_id,
            role="user",
            content="hi",
        )
        s.append_message(
            account_id="acct",
            user_id="alice",
            thread_id=thread.thread_id,
            role="assistant",
            content="hi back",
        )
        token, snapshot = s.create_share_snapshot(
            account_id="acct",
            user_id="alice",
            thread_id=thread.thread_id,
        )
        self.assertEqual(2, len(snapshot["messages"]))
        del s

        reborn = self._fresh_store()
        restored = reborn.get_share_snapshot(share_token=token)
        # ↑ the share-link viewer bug: in-memory store dropped this after
        # restart, so /console/share/<token> returned 404. SQLite holds.
        self.assertEqual(2, len(restored["messages"]))
        self.assertNotIn("account_id", restored["thread"])
        self.assertNotIn("user_id", restored["thread"])

    def test_feedback_persists(self):
        s = self._fresh_store()
        thread = s.create_thread(account_id="acct", user_id="alice")
        msg = s.append_message(
            account_id="acct",
            user_id="alice",
            thread_id=thread.thread_id,
            role="assistant",
            content="answer",
        )
        s.set_message_feedback(
            account_id="acct",
            user_id="alice",
            thread_id=thread.thread_id,
            message_id=msg.message_id,
            rating="down",
            comment="off topic",
        )
        del s

        reborn = self._fresh_store()
        msgs = reborn.list_messages(
            account_id="acct",
            user_id="alice",
            thread_id=thread.thread_id,
        )
        self.assertEqual("down", msgs[0].metadata["feedback"]["rating"])
        self.assertEqual("off topic", msgs[0].metadata["feedback"]["comment"])

    def test_auto_title_from_first_user_message(self):
        s = self._fresh_store()
        thread = s.create_thread(account_id="acct", user_id="alice")
        s.append_message(
            account_id="acct",
            user_id="alice",
            thread_id=thread.thread_id,
            role="user",
            content="帮我对比 VendorA 和 VendorB 的合同条款",
        )
        again = s.get_thread(
            account_id="acct",
            user_id="alice",
            thread_id=thread.thread_id,
        )
        self.assertTrue(again.title.startswith("帮我对比"))

    def test_each_thread_gets_unique_session_id(self):
        s = self._fresh_store()
        a = s.create_thread(account_id="acct", user_id="alice")
        b = s.create_thread(account_id="acct", user_id="alice")
        self.assertTrue(a.session_id)
        self.assertTrue(b.session_id)
        self.assertNotEqual(a.session_id, b.session_id)

    def test_other_user_cannot_access_thread(self):
        s = self._fresh_store()
        thread = s.create_thread(account_id="acct", user_id="alice")
        with self.assertRaises(ThreadAccessDenied):
            s.get_thread(account_id="acct", user_id="bob", thread_id=thread.thread_id)

    def test_soft_delete_excludes_from_list(self):
        s = self._fresh_store()
        thread = s.create_thread(account_id="acct", user_id="alice")
        s.soft_delete_thread(
            account_id="acct",
            user_id="alice",
            thread_id=thread.thread_id,
        )
        listed = s.list_threads(account_id="acct", user_id="alice")
        self.assertEqual([], [t.thread_id for t in listed])
        with self.assertRaises(ThreadNotFound):
            s.get_thread(account_id="acct", user_id="alice", thread_id=thread.thread_id)


if __name__ == "__main__":
    unittest.main()
