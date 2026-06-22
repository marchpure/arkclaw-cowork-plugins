from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from test_support import install_test_stubs

install_test_stubs()

from files import (  # noqa: E402
    FileACL,
    FileLifecycle,
    FileLifecycleState,
    FileNotFound,
    FilePermissionDenied,
    FileRecord,
    FileShareScope,
    InMemoryFileMetadataStore,
    build_file_id,
    build_idriver_path,
)


def _record(
    *,
    account_id: str = "acct",
    owner: str = "alice",
    share_scope: FileShareScope = FileShareScope.PRIVATE,
    shared_user_ids: tuple[str, ...] = (),
    name: str = "report.txt",
    session_id: str = "sess-1",
    state: FileLifecycleState = FileLifecycleState.UPLOADED,
    expires_at: datetime | None = None,
) -> FileRecord:
    file_id = build_file_id()
    acl = FileACL(
        owner_user_id=owner,
        account_id=account_id,
        share_scope=share_scope,
        shared_user_ids=shared_user_ids,
    )
    lifecycle = FileLifecycle(state=state, expires_at=expires_at)
    return FileRecord(
        file_id=file_id,
        name=name,
        mime_type="text/plain",
        size_bytes=42,
        sha256="deadbeef",
        idriver_path=build_idriver_path(
            root="/idriver",
            account_id=account_id,
            user_id=owner,
            file_id=file_id,
            name=name,
        ),
        acl=acl,
        lifecycle=lifecycle,
        session_id=session_id,
    )


class AclVisibilityTests(unittest.TestCase):
    def test_private_only_owner(self):
        rec = _record()
        self.assertTrue(rec.acl.can_access(account_id="acct", user_id="alice"))
        self.assertFalse(rec.acl.can_access(account_id="acct", user_id="bob"))
        self.assertFalse(rec.acl.can_access(account_id="acct-b", user_id="alice"))

    def test_project_owner_and_collaborators(self):
        rec = _record(share_scope=FileShareScope.PROJECT, shared_user_ids=("bob",))
        self.assertTrue(rec.acl.can_access(account_id="acct", user_id="alice"))
        self.assertTrue(rec.acl.can_access(account_id="acct", user_id="bob"))
        self.assertFalse(rec.acl.can_access(account_id="acct", user_id="eve"))

    def test_account_scope_open_within_account(self):
        rec = _record(share_scope=FileShareScope.ACCOUNT)
        self.assertTrue(rec.acl.can_access(account_id="acct", user_id="anyone"))
        self.assertFalse(rec.acl.can_access(account_id="acct-b", user_id="alice"))


class StoreCrudTests(unittest.TestCase):
    def test_get_isolates_across_accounts(self):
        store = InMemoryFileMetadataStore()
        rec = _record(account_id="acct-a")
        store.put(rec)
        with self.assertRaises(FilePermissionDenied):
            store.get(file_id=rec.file_id, account_id="acct-b", user_id="alice")

    def test_get_missing_raises_not_found(self):
        store = InMemoryFileMetadataStore()
        with self.assertRaises(FileNotFound):
            store.get(file_id="nope", account_id="acct", user_id="alice")

    def test_list_for_user_filters_by_session_and_active(self):
        store = InMemoryFileMetadataStore()
        active = _record(session_id="s1")
        other_session = _record(session_id="s2")
        deleted = _record(session_id="s1", state=FileLifecycleState.SOFT_DELETED)
        store.put(active)
        store.put(other_session)
        store.put(deleted)

        ids = {r.file_id for r in store.list_for_user(account_id="acct", user_id="alice", session_id="s1")}
        self.assertEqual({active.file_id}, ids)

    def test_transition_enforces_state_machine(self):
        store = InMemoryFileMetadataStore()
        rec = _record(state=FileLifecycleState.INDEXED)
        store.put(rec)
        with self.assertRaises(Exception):
            # INDEXED -> PARSING is illegal
            store.transition(
                file_id=rec.file_id,
                account_id="acct",
                user_id="alice",
                new_state=FileLifecycleState.PARSING,
            )

    def test_soft_delete_only_owner_can_delete(self):
        store = InMemoryFileMetadataStore()
        rec = _record(share_scope=FileShareScope.PROJECT, shared_user_ids=("bob",))
        store.put(rec)
        with self.assertRaises(FilePermissionDenied):
            store.soft_delete(file_id=rec.file_id, account_id="acct", user_id="bob")
        deleted = store.soft_delete(file_id=rec.file_id, account_id="acct", user_id="alice")
        self.assertEqual(FileLifecycleState.SOFT_DELETED, deleted.lifecycle.state)

    def test_purge_expired_marks_purged(self):
        store = InMemoryFileMetadataStore()
        long_gone = _record(expires_at=datetime.now(timezone.utc) - timedelta(days=1))
        store.put(long_gone)
        purged = store.purge_expired()
        self.assertEqual([long_gone.file_id], purged)


if __name__ == "__main__":
    unittest.main()
