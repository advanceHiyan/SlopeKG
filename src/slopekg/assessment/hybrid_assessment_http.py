"""Small HTTP surface for revisioned rules and source-backed hybrid assessment."""
from urllib.parse import parse_qs
import math

from .hybrid_assessment import HybridAssessment, get_job, start_job
from ..standard_assessment.contract import VersionConflict
from ..library.deletion import CleanupPending, error_response


GET = {"/api/rules/entries", "/api/rules/entry", "/api/slope-assessment/methods",
       "/api/slope-assessment/library-sources", "/api/slope-assessment/hybrid-case",
       "/api/slope-assessment/hybrid-history", "/api/slope-assessment/hybrid-job"}
POST = {"/api/rules/entries", "/api/slope-assessment/hybrid-create", "/api/slope-assessment/hybrid-run",
        "/api/slope-assessment/hybrid-review", "/api/slope-assessment/hybrid-supplement", "/api/slope-assessment/calculate"}


def _trial(paths, body):
    """A rule link must never silently fall back to an unbound method or a newer revision."""
    from .assessment_calculations import calculate
    from .assessment_rule_library import get_entry

    method, inputs = body.get("method_id"), body.get("inputs")
    if "rule_id" not in body and "rule_revision" not in body:
        return calculate(method, inputs)
    rid, revision = body.get("rule_id"), body.get("rule_revision")
    if not isinstance(rid, str) or not rid.strip() or type(revision) is not int or revision < 1:
        raise ValueError("试算缺少有效的规则和版本，请从规则库重新进入。")
    rule = get_entry(paths, rid)
    if rule["revision"] != revision:
        raise VersionConflict("规则已有新版本，请返回规则库核对后重新试算。")
    if not rule["executable"] or method != rule["method_id"]:
        raise ValueError("该规则的来源、启用状态或计算方法已变化，请返回规则库核对。")
    fixed = rule.get("method_parameters", {})
    if not isinstance(inputs, dict) or inputs.keys() & fixed.keys():
        raise ValueError("请只填写本次测量参数，规则固定项不能更改。")
    if method == "interval_score":
        if set(fixed) != {"unit", "bands"} or not fixed["bands"] or not fixed["unit"]:
            raise ValueError("规则未设置完整的分档与单位，请联系规则维护人。")
        x = inputs.get("x")
        if set(inputs) != {"x"} or type(x) not in (float, int) or not math.isfinite(x):
            raise ValueError("请填写一个有效数值，分档与单位由规则提供。")
        if fixed["unit"] == "deg" and not 0 <= x <= 90:
            raise ValueError("坡度应在 0° 到 90° 之间。")
    result = calculate(method, {**inputs, **fixed})
    return {**result, "rule_id": rid, "rule_revision": revision}


def route(handler, parsed, paths):
    allowed = GET if handler.command == "GET" else POST if handler.command == "POST" else set()
    if parsed.path not in allowed:
        return False
    try:
        from .assessment_rule_library import catalog, get_entry, save_entry
        from .assessment_calculations import methods
        query = parse_qs(parsed.query)
        q = lambda name: query.get(name, [""])[0]
        if handler.command == "GET":
            if parsed.path == "/api/rules/entries":
                result = catalog(paths)
            elif parsed.path == "/api/rules/entry":
                result = get_entry(paths, q("id"), int(q("revision")) if q("revision") else None)
            elif parsed.path.endswith("/methods"):
                result = {"methods": methods()}
            elif parsed.path.endswith("/library-sources"):
                api = HybridAssessment(paths)
                result = (api.field_report(q("slope_id")) if q("view") == "field"
                          else api.sources(q("slope_id")))
            elif parsed.path.endswith("/hybrid-case"):
                result = HybridAssessment(paths).get(q("case_id"))
            elif parsed.path.endswith("/hybrid-history"):
                result = {"cases": HybridAssessment(paths).history(q("slope_id"))}
            else:
                result = get_job(paths, q("job_id"))
        else:
            body = handler.read_json_body()
            if not isinstance(body, dict):
                raise ValueError("请求必须为对象")
            if parsed.path == "/api/rules/entries":
                result = save_entry(paths, body)
            elif parsed.path.endswith("/calculate"):
                result = _trial(paths, body)
            elif parsed.path.endswith("/hybrid-create"):
                result = HybridAssessment(paths).create(body)
            elif parsed.path.endswith("/hybrid-review"):
                result = HybridAssessment(paths).review(body)
            elif parsed.path.endswith("/hybrid-supplement"):
                result = HybridAssessment(paths).supplement(body)
            else:
                result = start_job(paths, body)
        handler.write_json(result)
    except CleanupPending as exc:
        handler.write_json(error_response(exc), status=409)
    except VersionConflict as exc:
        handler.write_json({"error": str(exc), "code": "version_conflict"}, status=409)
    except KeyError as exc:
        handler.write_json({"error": str(exc), "code": "not_found"}, status=404)
    except (OSError, ValueError, TypeError) as exc:
        handler.write_json({"error": str(exc), "code": "invalid_request"}, status=400)
    return True
