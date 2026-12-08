import unittest
from unittest.mock import patch

from server import ClientSession, RemoteDesktopServer


class FakeSocket:
    def sendall(self, data):
        pass


class ServerConsentTests(unittest.TestCase):
    def setUp(self):
        self.server = RemoteDesktopServer()
        for username in ("viewer", "target"):
            self.server.clients[username] = ClientSession(
                name=username,
                sock=FakeSocket(),
                addr=("127.0.0.1", 0),
            )
        self.sent = []
        self.safe_send = patch.object(
            self.server,
            "safe_send",
            side_effect=lambda session, header, payload=b"": self.sent.append(
                (session.name, header, payload)
            ),
        )
        self.safe_send.start()
        self.addCleanup(self.safe_send.stop)
        self.send_to = patch.object(
            self.server,
            "send_to",
            side_effect=lambda username, header, payload=b"": self.sent.append(
                (username, header, payload)
            ),
        )
        self.send_to.start()
        self.addCleanup(self.send_to.stop)

    def test_selection_waits_for_target_consent(self):
        self.server.handle_select("viewer", "target", 500)

        self.assertEqual(self.server.pending_selections["viewer"], ("target", 500))
        self.assertNotIn("viewer", self.server.viewer_to_target)
        self.assertIn(("viewer", {"type": "select_pending", "target": "target"}, b""), self.sent)
        self.assertIn(
            ("target", {"type": "consent_request", "viewer": "viewer", "interval_ms": 500}, b""),
            self.sent,
        )
        self.assertFalse(any(message["type"] == "start_stream" for _, message, _ in self.sent))

    def test_acceptance_starts_stream(self):
        self.server.handle_select("viewer", "target", 500)
        self.server.handle_consent_response("target", "viewer", True)

        self.assertEqual(self.server.viewer_to_target["viewer"], "target")
        self.assertIn("viewer", self.server.target_to_viewers["target"])
        self.assertNotIn("viewer", self.server.pending_selections)
        self.assertIn(("viewer", {"type": "select_ok", "target": "target", "interval_ms": 500}, b""), self.sent)
        self.assertIn(
            ("target", {"type": "start_stream", "viewer": "viewer", "interval_ms": 500}, b""),
            self.sent,
        )

    def test_decline_does_not_start_stream(self):
        self.server.handle_select("viewer", "target", 500)
        self.server.handle_consent_response("target", "viewer", False)

        self.assertNotIn("viewer", self.server.viewer_to_target)
        self.assertNotIn("viewer", self.server.pending_selections)
        self.assertIn(
            (
                "viewer",
                {"type": "select_deny", "reason": "target declined the screen-sharing request"},
                b"",
            ),
            self.sent,
        )
        self.assertFalse(any(message["type"] == "start_stream" for _, message, _ in self.sent))

    def test_unrelated_client_cannot_answer_consent_request(self):
        self.server.clients["other"] = ClientSession(
            name="other",
            sock=FakeSocket(),
            addr=("127.0.0.1", 0),
        )
        self.server.handle_select("viewer", "target", 500)
        self.server.handle_consent_response("other", "viewer", True)

        self.assertIn("viewer", self.server.pending_selections)
        self.assertNotIn("viewer", self.server.viewer_to_target)
        self.assertFalse(any(message["type"] == "start_stream" for _, message, _ in self.sent))

    def test_unselect_cancels_pending_consent_request(self):
        self.server.handle_select("viewer", "target", 500)
        self.server.handle_unselect("viewer")

        self.assertNotIn("viewer", self.server.pending_selections)
        self.assertIn(("target", {"type": "consent_cancel", "viewer": "viewer"}, b""), self.sent)
        self.assertIn(("viewer", {"type": "unselect_ok", "target": None}, b""), self.sent)


if __name__ == "__main__":
    unittest.main()
