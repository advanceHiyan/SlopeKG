"""Build single-file monitoring reports from the same markup as the live pages."""

import json
from pathlib import Path
import re

from ..core.storage import _atomic_write_text


def write_report(destination: Path, web: Path, page: str, data_key: str, payload: dict) -> None:
    """Replace explicit template regions, independent of URLs, versions or tag order."""
    def read(name):
        return (web / name).read_text(encoding="utf-8")

    template = read(page + ".html")
    css = "\n".join(read(name) for name in ("theme.css", "pages.css", "monitoring.css"))
    data = json.dumps(payload, ensure_ascii=False, allow_nan=False)
    data = data.replace("<", "\\u003c").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    scripts = [f"window.{data_key}={data};", read("api.js"), read(page + ".js")]
    slots = {
        "styles": f"<style>{css}</style>",
        "scripts": "\n".join("<script>" + js.replace("</script", "<\\/script") + "</script>" for js in scripts),
    }

    def render(match):
        region = match[1]
        if region == "online":
            return ""
        if region not in slots:
            raise ValueError(f"{page} 离线报告模板区域重复或未知：{region}")
        return slots.pop(region)

    html = re.sub(r"<!-- report:(\w+) -->.*?<!-- /report -->", render, template, flags=re.DOTALL)
    if slots:
        raise ValueError(f"{page} 离线报告模板缺少区域：{', '.join(slots)}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write_text(destination, html)
