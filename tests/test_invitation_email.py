"""No external mail is sent in tests."""
import os
import unittest
from unittest.mock import patch

from app import invitation_email as mail


class InvitationEmailTests(unittest.TestCase):
    def test_mode_and_key_fail_closed(self):
        with patch.dict(os.environ, {"TRAMITIA_INVITATION_MODE": "typo"}):
            with self.assertRaises(mail.InvitationDeliveryUnavailable):
                mail.email_mode()
        with patch.dict(os.environ, {"TRAMITIA_INVITATION_PROOF_KEY": "invalid"}):
            with self.assertRaises(mail.InvitationDeliveryUnavailable):
                mail.proof("a"*64, 1, "person@example.invalid")

    def test_proof_binds_token_tenant_and_recipient(self):
        with patch.dict(os.environ, {"TRAMITIA_INVITATION_PROOF_KEY": "ab"*32}):
            code = mail.proof("a"*64, 1, "person@example.invalid")
            self.assertTrue(mail.matches(code, "a"*64, 1, "person@example.invalid"))
            self.assertFalse(mail.matches(code, "b"*64, 1, "person@example.invalid"))
            self.assertFalse(mail.matches(code, "a"*64, 2, "person@example.invalid"))
            self.assertFalse(mail.matches(code, "a"*64, 1, "other@example.invalid"))

    def test_tls_transport_only_sends_to_stored_recipient(self):
        env = {"TRAMITIA_SMTP_HOST": "smtp.example.invalid",
               "TRAMITIA_SMTP_USER": "synthetic", "TRAMITIA_SMTP_PASSWORD": "fake",
               "TRAMITIA_SMTP_FROM": "sender@example.invalid"}
        with patch.dict(os.environ, env), patch("app.invitation_email.smtplib.SMTP_SSL") as smtp:
            client = smtp.return_value.__enter__.return_value
            client.send_message.return_value = {}
            mail.send_proof("person@example.invalid", "a"*64)
            self.assertEqual(smtp.call_args.args, ("smtp.example.invalid", 465))
            client.login.assert_called_once_with("synthetic", "fake")
            args, kwargs = client.send_message.call_args
            self.assertEqual(kwargs["to_addrs"], ["person@example.invalid"])
            self.assertIn("a"*64, args[0].get_content())
            with self.assertRaises(mail.InvitationDeliveryUnavailable):
                mail.send_proof("person@example.invalid,other@example.invalid", "a"*64)


if __name__ == "__main__":
    unittest.main()
