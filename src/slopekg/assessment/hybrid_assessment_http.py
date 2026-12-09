"""Small HTTP surface for revisioned rules and source-backed hybrid assessment."""
from urllib.parse import parse_qs

from .hybrid_assessment import HybridAssessment, get_job, start_job
from ..standard_assessment.contract import VersionConflict
from ..library.deletion import CleanupPending, error_response


GET = {"/api/rules/entries", "/api/rules/entry", "/api/slope-assessment/methods",
       "/api/slope-assessment/library-sources", "/api/slope-assessment/hybrid-case",
       "/api/slope-assessment/hybrid-history", "/api/slope-assessment/hybrid-job"}
POST = {"/api/rules/entries", "/api/slope-assessment/hybrid-create", "/api/slope-assessment/hybrid-run",
        "/api/slope-assessment/hybrid-review", "/api/slope-assessment/hybrid-supplement", "/api/slope-assessment/calculate"}


def route(handler, parsed, paths):
    allowed = GET if handler.command == "GET" else POST if handler.command == "POST" else set()
    if parsed.path not in allowed:
        return False
    try:
        from .assessment_rule_library import catalog, get_entry, save_entry
        from .assessment_calculations import calculate, methods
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
                result = HybridAssessment(paths).sources(q("slope_id"))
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
                result = calculate(body.get("method_id"), body.get("inputs"))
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
