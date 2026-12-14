"""The retired inbox must stay inaccessible through both HTTP and the catalog."""
import io
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from slopekg import server
from tests.support import workspace_paths


class RetiredFeedbackTests(unittest.TestCase):
    def test_old_form_cannot_submit(self):
        body = b'{"action":"submit","kind":"bug","page":"field","message":"test","id":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"}'
        request = io.BytesIO(
            b"POST /api/feedback HTTP/1.0\r\nHost: 127.0.0.1:8766\r\n"
            b"Origin: http://127.0.0.1:8766\r\nContent-Type: application/json\r\n"
            + f"Content-Length: {len(body)}\r\n\r\n".encode() + body
        )
        response = io.BytesIO()
        socket = SimpleNamespace(makefile=lambda *_: request, sendall=response.write)
        listener = SimpleNamespace(server_address=("127.0.0.1", 8766), server_port=8766)
        with TemporaryDirectory() as root:
            paths = workspace_paths(Path(root))
            with patch.object(server, "PATHS", paths), patch.object(server.SlopeKGHandler, "log_request"):
                server.SlopeKGHandler(socket, ("127.0.0.1", 1234), listener)
            self.assertEqual(response.getvalue().split()[1], b"404")
            self.assertFalse((paths.output_dir / "feedback").exists())

    def test_inbox_is_not_public(self):
        self.assertNotIn("/api/feedback", {row["path"] for row in server.interface_payload()["interfaces"]})
        self.assertEqual(server.safe_static_path("/output/demo/feedback/desktop.sqlite3").name, server.DENIED_STATIC_PATH)
