from __future__ import annotations

import re
from datetime import datetime
from typing import Any


STATION_PATTERN = re.compile(r"^K\d+\+\d{3}-K\d+\+\d{3}$")


def evaluate_automatic_pipeline(
    extracted: dict[str, Any],
) -> dict[str, Any]:
    slopes = extracted.get("slopes", [])
    total = len(slopes)
    stations = [row.get("station") for row in slopes]
    valid_stations = sum(bool(STATION_PATTERN.match(str(value or ""))) for value in stations)
    increasing_stations = sum(station_range_is_increasing(value) for value in stations)
    unique_stations = len(set(stations))
    slope_keys = [(str(row.get("route_code") or "ROUTE"), row.get("station")) for row in slopes]
    unique_slope_keys = len(set(slope_keys))
    multi_source = sum(len(row.get("sources", [])) >= 2 for row in slopes)
    assertions = extracted.get("document_assertions", [])
    with_evidence = sum(bool(row.get("evidence")) for row in assertions)
    coverage = {
        "registry": field_coverage(slopes, "source_alias"),
        "coordinates": field_coverage(slopes, "start_coordinate"),
        "survey_control_points": field_coverage(slopes, "control_points"),
        "treatment": field_coverage(slopes, "safety_factor_pairs"),
        "geometry": field_coverage(slopes, "slope_height_min_m"),
        "slope_type": field_coverage(slopes, "slope_type"),
        "material_nature": field_coverage(slopes, "material_nature"),
        "slope_aspect": field_coverage(slopes, "slope_aspect_deg"),
        "slope_structure": field_coverage(slopes, "slope_structure_code"),
        "lithology": field_coverage(slopes, "lithology_terms"),
        "stratum": field_coverage(slopes, "stratum_terms"),
        "structural_plane": field_coverage(slopes, "structural_planes"),
        "vegetation": field_coverage(slopes, "vegetation_condition"),
        "historical_deformation": field_coverage(slopes, "deformation_observations"),
        "hydrology_baseline": field_coverage(slopes, "hydrology_observations"),
        "stability": field_coverage(slopes, "stability_scenarios"),
        "multi_source": ratio_metric(multi_source, total),
    }
    gates = {
        "slope_discovery_nonempty": total > 0,
        "station_syntax_valid": valid_stations == total and total > 0,
        "station_ranges_increasing": increasing_stations == total and total > 0,
        "route_station_identity_unique": unique_slope_keys == total and total > 0,
        "registry_coverage_at_least_95pct": coverage["registry"]["coverage"] >= 0.95,
        "coordinate_coverage_at_least_80pct": coverage["coordinates"]["coverage"] >= 0.80,
        "treatment_coverage_at_least_80pct": coverage["treatment"]["coverage"] >= 0.80,
        "assertion_evidence_coverage_at_least_95pct": (with_evidence / len(assertions) if assertions else 0) >= 0.95,
        "geometry_coverage_at_least_50pct": coverage["geometry"]["coverage"] >= 0.50,
        "structural_plane_coverage_at_least_40pct": coverage["structural_plane"]["coverage"] >= 0.40,
    }
    return {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "evaluation_mode": "automatic_internal_quality_no_manual_seed",
        "manual_seed_used": False,
        "discovery": {
            "slopes": total,
            "valid_station_syntax": valid_stations,
            "increasing_station_ranges": increasing_stations,
            "unique_stations": unique_stations,
            "unique_slope_keys": unique_slope_keys,
            "multi_source_slopes": multi_source,
        },
        "automatic_coverage": coverage,
        "evidence": {
            "assertions": len(assertions),
            "assertions_with_evidence": with_evidence,
            "coverage": round(with_evidence / len(assertions), 4) if assertions else 0,
        },
        "quality_gates": gates,
        "quality_gate_pass_rate": round(sum(gates.values()) / len(gates), 4),
        "parser": extracted.get("stats", {}),
        "engineering_tables": {
            "tables": len(extracted.get("engineering_records", [])),
            "parameter_values": sum(len(r["material_parameters"]) for r in extracted.get("engineering_records", [])),
            "stability_results": sum(len(r["stability_results"]) for r in extracted.get("engineering_records", [])),
            "review_candidates": [{k: r[k] for k in ("source_file", "page", "station", "quality_issues", "caption")}
                                  for r in extracted.get("engineering_records", []) if r.get("quality_issues")],
            "boundary": "表格提取数量不是准确率。未确定适用范围或存在原文冲突的结果不自动参与筛查。",
        },
        "source_issues": extracted.get("registry_issues", []),
        "accuracy_status": "requires_independent_gold_set_for_periodic_audit",
        "limitations": [
            "运行时不依赖人工种子；内部指标衡量覆盖、证据和一致性，不等同于真实语义准确率。",
            "独立人工金标准仅用于定期离线审计，不参与生产提取。",
            "扫描页OCR引擎不可用时会降级到原生文本和其他文档来源，并显式记录缺口。",
        ],
    }


def station_range_is_increasing(value: Any) -> bool:
    match = STATION_PATTERN.match(str(value or ""))
    if not match:
        return False
    start, end = str(value).split("-")

    def station_metres(token: str) -> int:
        kilometre, metre = token.removeprefix("K").split("+")
        return int(kilometre) * 1000 + int(metre)

    return station_metres(start) < station_metres(end)


def field_coverage(rows: list[dict[str, Any]], field: str) -> dict[str, Any]:
    available = sum(row.get(field) not in (None, "", [], {}) for row in rows)
    return ratio_metric(available, len(rows))


def ratio_metric(available: int, total: int) -> dict[str, Any]:
    return {"available": available, "total": total, "coverage": round(available / total, 4) if total else 0}
