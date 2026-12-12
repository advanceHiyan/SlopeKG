"""Exercise the actual HTTP handler in memory with an isolated, fake AMap key."""
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from slopekg import amap, server
from tests.support import workspace_paths


HOST = "127.0.0.1:8766"
CONFIG = "/api/amap/config"
CONVERT = "/_AMapService/v3/assistant/coordinate/convert"
STYLE = "/_AMapService/v4/map/styles"
PAIR = {"key": "fixture-web-key", "securityJsCode": "fixture-secret-code"}


class AmapTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.file = self.root / ".secrets" / "amap.json"
        paths = patch.object(server, "PATHS", workspace_paths(self.root))
        paths.start()
        self.addCleanup(paths.stop)
        transport = patch.object(amap, "HTTPSConnection")
        self.https = transport.start()
        self.addCleanup(transport.stop)

    def request(self, path=CONFIG, body=None, *, host=HOST, origin="http://" + HOST,
                peer="127.0.0.1", site="same-origin", status=200):
        method = "GET" if body is None else "POST"
        data = b"" if body is None else json.dumps(body).encode()
        headers = [f"{method} {path} HTTP/1.0", f"Host: {host}", f"Sec-Fetch-Site: {site}",
                   "Content-Type: application/json", f"Content-Length: {len(data)}"]
        if origin:
            headers.append("Origin: " + origin)
        request = io.BytesIO(("\r\n".join(headers) + "\r\n\r\n").encode() + data)
        wire = io.BytesIO()
        sock = SimpleNamespace(makefile=lambda *_: request, sendall=wire.write)
        with patch("sys.stderr", new_callable=io.StringIO) as logs:
            server.SlopeKGHandler(sock, (peer, 10000), SimpleNamespace(server_port=8766))
        reply, _, payload = wire.getvalue().partition(b"\r\n\r\n")
        self.assertEqual(int(reply.split()[1]), status, wire.getvalue())
        self.assertNotIn(PAIR["securityJsCode"].encode(), wire.getvalue())
        self.assertNotIn(PAIR["key"], logs.getvalue())
        self.assertNotIn(PAIR["securityJsCode"], logs.getvalue())
        self.assertNotIn(b"Location:", reply)
        return json.loads(payload) if path == CONFIG and payload else payload

    def test_configuration_is_local_and_clear_only_removes_its_own_file(self):
        empty = {"key": "", "configured": False, "can_edit": True}
        self.assertEqual(self.request(origin=None), empty)
        self.assertFalse(self.file.exists())
        expected = {"key": PAIR["key"], "configured": True, "can_edit": True}
        self.assertEqual(self.request(body=PAIR), expected)
        self.assertEqual(self.request(origin=None), expected)
        other = self.file.with_name("other.json")
        other.write_text("preserve")
        for body in [{"clear": 1}, {"key": "missing"}, {**PAIR, "extra": 1},
                     {**PAIR, "key": PAIR["securityJsCode"]}, {**PAIR, "securityJsCode": "invalid&value"}]:
            self.request(body=body, status=400)
            self.assertEqual(json.loads(self.file.read_text()), PAIR)
        self.assertEqual(self.request(body={"clear": True}), empty)
        self.assertFalse(self.file.exists())
        self.assertEqual(other.read_text(), "preserve")
        self.https.assert_not_called()

    def test_reject_foreign_requests_and_unsupported_services(self):
        self.request(body=PAIR)
        for options in [{"peer": "192.168.1.10"}, {"host": "example.org", "origin": "http://example.org"},
                        {"origin": "http://localhost:8766"}, {"site": "cross-site", "origin": None}]:
            self.request(body={"clear": True}, status=403, **options)
            self.request(CONVERT, status=403, **options)
            self.assertEqual(self.request(**options), {"key": "", "configured": False, "can_edit": False})
        self.request(body={"clear": True}, status=403, origin=None)
        self.request(STYLE, {}, status=405)
        self.request("/_AMapService/v3/place/text", status=404)
        self.request(STYLE + "/../other", status=404)
        self.request(STYLE + "?key=wrong", status=400)
        self.request(CONVERT + "?callback=fn()", status=400)
        self.https.assert_not_called()

    def test_proxy_replaces_untrusted_code_and_does_not_log_the_query(self):
        self.request(CONVERT, status=409)
        self.https.assert_not_called()
        self.request(body=PAIR)
        conn = self.https.return_value
        reply = conn.getresponse.return_value
        reply.status = 200
        reply.getheader.return_value = "identity"
        reply.headers.get_content_type.return_value = "application/javascript"
        reply.read.return_value = b"AMap._cb({})"
        for path, host in [(STYLE, "webapi.amap.com"), (CONVERT, "restapi.amap.com")]:
            query = "?key=" + PAIR["key"] + "&locations=110,31&callback=AMap._cb&JsCode=ignore"
            self.assertEqual(self.request(path + query, origin=None), b"AMap._cb({})")
            self.https.assert_called_with(host, timeout=8)
            method, target = conn.request.call_args.args
            self.assertEqual((method, urlsplit(target).path), ("GET", path.removeprefix("/_AMapService")))
            self.assertEqual(parse_qs(urlsplit(target).query), {
                "jscode": [PAIR["securityJsCode"]], "key": [PAIR["key"]],
                "locations": ["110,31"], "callback": ["AMap._cb"]})
        self.assertEqual(conn.close.call_count, 2)

    def test_upstream_errors_redirects_and_reflected_secrets_are_never_forwarded(self):
        self.request(body=PAIR)
        reply = self.https.return_value.getresponse.return_value
        reply.getheader.return_value = "identity"
        reply.headers.get_content_type.return_value = "application/json"
        for status, payload in [(302, b"redirect"), (500, b"failed"), (200, PAIR["securityJsCode"].encode()),
                                (200, b"1" * (amap.MAX_RESPONSE + 1))]:
            reply.status, reply.read.return_value = status, payload
            self.request(STYLE, status=502)
        self.https.return_value.request.side_effect = TimeoutError(PAIR["securityJsCode"])
        self.request(CONVERT, status=502)
        self.assertEqual(self.https.call_count, 5)
