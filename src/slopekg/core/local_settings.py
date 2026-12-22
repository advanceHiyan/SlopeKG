"""Access check for settings which manage credentials on this machine."""
from ipaddress import ip_address


def local_settings_request(handler):
    host = handler.headers.get("Host", "").lower()
    port = handler.server.server_port
    suffix = f":{port}" if port != 80 else ""
    origin = handler.headers.get("Origin")
    # Same-origin GETs, including JSONP, commonly have no Origin header.
    return (ip_address(handler.client_address[0]).is_loopback
            and host in {name + suffix for name in ("localhost", "127.0.0.1", "[::1]")}
            and handler.headers.get("Sec-Fetch-Site", "same-origin") == "same-origin"
            and (origin == "http://" + host or (not origin and handler.command == "GET")))
