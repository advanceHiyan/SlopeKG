"""本机高德 JS API 配置。仅为地图样式、地名查询和坐标转换附加安全密钥。"""
from contextlib import closing
from http.client import HTTPException, HTTPSConnection
from ipaddress import ip_address
import re
from urllib.parse import parse_qsl, urlencode

from .core.storage import read_json, write_json


CONFIG = "/api/amap/config"
PREFIX = "/_AMapService"
UPSTREAMS = {
    "/v3/geocode/geo": "restapi.amap.com",
    "/v4/map/styles": "webapi.amap.com",
    "/v3/assistant/coordinate/convert": "restapi.amap.com",
}
MAX_RESPONSE = 4 * 1024 * 1024


def _local(handler):
    host = handler.headers.get("Host", "").lower()
    port = handler.server.server_port
    suffix = f":{port}" if port != 80 else ""
    origin = handler.headers.get("Origin")
    # Same-origin GETs, including JSONP, commonly have no Origin header.
    return (ip_address(handler.client_address[0]).is_loopback
            and host in {name + suffix for name in ("localhost", "127.0.0.1", "[::1]")}
            and handler.headers.get("Sec-Fetch-Site", "same-origin") == "same-origin"
            and (origin == "http://" + host or (not origin and handler.command == "GET")))


def _credentials(data):
    if not isinstance(data, dict) or set(data) != {"key", "securityJsCode"}:
        raise ValueError
    key, code = data["key"], data["securityJsCode"]
    if key == code or not all(isinstance(v, str) and re.fullmatch(r"[A-Za-z0-9_-]{8,128}", v)
                              for v in (key, code)):
        raise ValueError
    return key, code


def _proxy(handler, path, query, key, code):
    if not key:
        return handler.write_json({"error": "请先设置高德地图。"}, status=409)
    params = parse_qsl(query, keep_blank_values=True, max_num_fields=64)
    for name, value in params:
        if name.lower() == "key" and value != key:
            raise ValueError
        if name.lower() in {"callback", "jsonp", "cb"} and not re.fullmatch(r"[\w$.]+", value):
            raise ValueError
    params = [(k, v) for k, v in params if k.lower() not in {"key", "jscode", "securityjscode"}]
    params.extend([("key", key), ("jscode", code)])
    # Direct TLS connection, no redirects, cookies, client headers or upstream error bodies.
    try:
        with closing(HTTPSConnection(UPSTREAMS[path], timeout=8)) as conn:
            conn.request("GET", path + "?" + urlencode(params))
            response = conn.getresponse()
            if response.status != 200 or response.getheader("Content-Encoding", "identity") != "identity":
                raise HTTPException
            payload = response.read(MAX_RESPONSE + 1)
            mime = response.headers.get_content_type()
            if (len(payload) > MAX_RESPONSE or code.encode() in payload or mime not in {
                    "application/json", "application/javascript", "text/javascript",
                    "text/plain", "application/octet-stream"}):
                raise HTTPException
    except (OSError, HTTPException):
        return handler.write_json({"error": "暂时无法获取高德地图数据，请检查网络和地图配置。"}, status=502)
    handler.send_response(200)
    handler.send_header("Content-Type", mime)
    handler.send_header("Content-Length", str(len(payload)))
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("Cross-Origin-Resource-Policy", "same-origin")
    handler.end_headers()
    handler.wfile.write(payload)


def route(handler, parsed, paths):
    config = parsed.path == CONFIG
    if not config and not parsed.path.startswith(PREFIX + "/"):
        return False
    path = parsed.path.removeprefix(PREFIX)
    if parsed.params or parsed.fragment or (not config and path not in UPSTREAMS):
        handler.write_json({"error": "不支持此地图服务。"}, status=404)
        return True
    if handler.command != "GET" and not (config and handler.command == "POST"):
        handler.write_json({"error": "不支持此操作。"}, status=405)
        return True
    if not _local(handler):
        if config and handler.command == "GET":
            handler.write_json({"key": "", "configured": False, "can_edit": False})
        else:
            handler.write_json({"error": "请在本机打开查边坡页面使用地图。"}, status=403)
        return True
    file = paths.root / ".secrets" / "amap.json"
    try:
        if file.resolve() != paths.root.resolve() / ".secrets" / "amap.json":
            raise OSError
        if handler.command == "POST":
            if handler.headers.get_content_type() != "application/json" or parsed.query:
                raise ValueError
            body = handler.read_json_body()
            if body.get("clear") is True and len(body) == 1:
                file.unlink(missing_ok=True)
            else:
                _credentials(body)
                write_json(file, body)
        data = read_json(file)
        key, code = _credentials(data) if data is not None else ("", "")
        if config:
            handler.write_json({"key": key, "configured": bool(key), "can_edit": True})
        else:
            _proxy(handler, path, parsed.query, key, code)
    except (ValueError, RecursionError):
        message = "请检查高德网页 Key 和安全密钥。" if config else "地图请求参数无效。"
        handler.write_json({"error": message}, status=400)
    except OSError:
        handler.write_json({"error": "无法读写本机地图配置。"}, status=500)
    return True
