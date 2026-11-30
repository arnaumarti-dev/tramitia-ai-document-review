"""Synthetic real-PostgreSQL invitation concurrency regressions."""
from concurrent.futures import ThreadPoolExecutor
import os
import threading
import time
import unittest
from unittest.mock import patch
import uuid

from app.db import get_conn
from app.invitations import create_invitation, accept_invitation, InvalidInvitation
from app.staff import StaffForbidden

PASSWORD = "fictional-test-password-123"


@unittest.skipUnless(os.getenv("TRAMITIA_TEST_POSTGRES") == "1", "Requires test PostgreSQL")
class InvitationConcurrencyTests(unittest.TestCase):
    def setUp(self):
        if (os.getenv("POSTGRES_DB") != "tramitia_test"
                or os.getenv("POSTGRES_HOST") not in ("localhost", "127.0.0.1")):
            self.fail("Refusing fixtures outside disposable local test database")
        self.conn = get_conn()
        self.org = None
        self.emails = []
        self.addCleanup(self.cleanup_fixtures)
        prefix = uuid.uuid4().hex
        with self.conn.cursor() as cur:
            cur.execute("INSERT INTO organizations (slug,name) VALUES (%s,%s) RETURNING id",
                        ("invite-" + prefix, "Fictional invitation trial"))
            self.org = cur.fetchone()[0]
            self.managers = []
            for role in ("owner", "admin"):
                email = prefix + "-" + role + "@example.invalid"
                self.emails.append(email)
                cur.execute("INSERT INTO users (email,password_hash) VALUES (%s,'unused') RETURNING id",
                            (email,))
                actor = cur.fetchone()[0]
                self.managers.append(actor)
                cur.execute("INSERT INTO memberships (organization_id,user_id,role) VALUES (%s,%s,%s)",
                            (self.org, actor, role))
        self.conn.commit()
        self.email = prefix + "-recipient@example.invalid"
        self.emails.append(self.email)

    def cleanup_fixtures(self):
        self.conn.rollback()
        try:
            if self.org is not None:
                with self.conn.cursor() as cur:
                    cur.execute("DELETE FROM staff_invitations WHERE organization_id=%s", (self.org,))
                    cur.execute("DELETE FROM memberships WHERE organization_id=%s", (self.org,))
                    cur.execute("DELETE FROM users WHERE email=ANY(%s)", (self.emails,))
                    cur.execute("DELETE FROM organizations WHERE id=%s", (self.org,))
                self.conn.commit()
        finally:
            self.conn.close()

    def test_email_proof_required_and_bound_to_reissue(self):
        with patch.dict(os.environ, {"TRAMITIA_INVITATION_MODE": "email",
                                     "TRAMITIA_INVITATION_PROOF_KEY": "ab" * 32}), \
                patch("app.invitation_email.send_proof") as mailbox:
            first = create_invitation(self.org, self.managers[0], self.email, "employee")
            code1 = mailbox.call_args.args[1]
            self.assertEqual(mailbox.call_args.args[0], self.email)
            second = create_invitation(self.org, self.managers[0], self.email, "employee")
            code2 = mailbox.call_args.args[1]
            self.assertNotEqual(code1, code2)
            for token, code in ((second, None), (second, code1), (first, code1),
                                (second, "0" * 64)):
                with self.assertRaises(InvalidInvitation):
                    accept_invitation(token, PASSWORD, code)
            with patch.dict(os.environ, {"TRAMITIA_INVITATION_MODE": "legacy"}):
                for token in (second, second[3:]):
                    with self.assertRaises(InvalidInvitation):
                        accept_invitation(token, PASSWORD)
            with self.conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) FROM users WHERE email=%s", (self.email,))
                self.assertEqual(cur.fetchone()[0], 0)
            self.conn.rollback()
            accept_invitation(second, PASSWORD, code2)
            with self.assertRaises(InvalidInvitation):
                accept_invitation(second, PASSWORD, code2)

    def test_email_delivery_failure_does_not_return_token(self):
        from app.invitation_email import InvitationDeliveryUnavailable
        with patch.dict(os.environ, {"TRAMITIA_INVITATION_MODE": "email",
                                     "TRAMITIA_INVITATION_PROOF_KEY": "ab" * 32}), \
                patch("app.invitation_email.send_proof", side_effect=InvitationDeliveryUnavailable):
            with self.assertRaises(InvitationDeliveryUnavailable):
                create_invitation(self.org, self.managers[0], self.email, "employee")
        with self.conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM users WHERE email=%s", (self.email,))
            self.assertEqual(cur.fetchone()[0], 0)
        self.conn.rollback()

    def test_concurrent_reissue_leaves_exactly_one_valid_token(self):
        barrier = threading.Barrier(2)
        def issue(actor):
            barrier.wait(timeout=5)
            return create_invitation(self.org, actor, self.email, "employee")
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(issue, actor) for actor in self.managers]
            tokens = [future.result(timeout=15) for future in futures]
        self.assertNotEqual(tokens[0], tokens[1])
        with self.conn.cursor() as cur:
            cur.execute("""SELECT COUNT(*) FROM staff_invitations WHERE organization_id=%s
                           AND email=%s AND consumed_at IS NULL AND revoked_at IS NULL""",
                        (self.org, self.email))
            self.assertEqual(cur.fetchone()[0], 1)
        self.conn.rollback()
        successes = 0
        for token in tokens:
            try:
                accept_invitation(token, PASSWORD)
                successes += 1
            except InvalidInvitation:
                pass
        self.assertEqual(successes, 1)
        for token in tokens:
            with self.assertRaises(InvalidInvitation):
                accept_invitation(token, PASSWORD)

    def test_accept_waits_for_inviter_revocation_and_denies(self):
        token = create_invitation(self.org, self.managers[1], self.email, "employee")
        ready = threading.Event()
        backend = []
        def tracked_connection():
            conn = get_conn()
            backend.append(conn.get_backend_pid())
            ready.set()
            return conn
        # The inviter's membership is changed but not yet committed. Observe
        # the accepting transaction actually blocked on this transaction.
        with self.conn.cursor() as cur:
            cur.execute("UPDATE memberships SET is_active=FALSE WHERE organization_id=%s AND user_id=%s",
                        (self.org, self.managers[1]))
        with ThreadPoolExecutor(max_workers=1) as pool, patch(
            "app.invitations.get_conn", side_effect=tracked_connection
        ):
            future = pool.submit(accept_invitation, token, PASSWORD)
            try:
                self.assertTrue(ready.wait(5))
                observer = get_conn()
                try:
                    deadline = time.monotonic() + 5
                    blocked = False
                    while time.monotonic() < deadline:
                        with observer.cursor() as cur:
                            cur.execute("SELECT pg_blocking_pids(%s)", (backend[0],))
                            blocked = self.conn.get_backend_pid() in cur.fetchone()[0]
                        observer.rollback()
                        if blocked:
                            break
                        time.sleep(0.05)
                    self.assertTrue(blocked, "Acceptance did not wait for inviter revocation")
                finally:
                    observer.close()
            finally:
                # Release even if the assertion fails, avoiding a hung test.
                self.conn.commit()
            with self.assertRaises(InvalidInvitation):
                future.result(timeout=10)
        with self.conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM users WHERE email=%s", (self.email,))
            self.assertEqual(cur.fetchone()[0], 0)
        self.conn.rollback()
        with self.assertRaises(StaffForbidden):
            create_invitation(self.org, self.managers[1], self.email, "employee")


if __name__ == "__main__":
    unittest.main()
