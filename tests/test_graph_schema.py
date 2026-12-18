from __future__ import annotations

import unittest

from slopekg.graph.graph_builder import matching_stability_evidence, stability_scenario_key
from slopekg.graph.schema import attribute_dictionary_payload, build_completeness, interface_payload, schema_payload


class GraphSchemaTests(unittest.TestCase):
    def test_attribute_writes_are_listed_under_the_library(self) -> None:
        endpoints = {row["path"]: row for row in interface_payload()["interfaces"]}
        self.assertEqual(endpoints["/api/manual/rules"]["method"], "POST")
        self.assertEqual(endpoints["/api/slope-library/form"]["method"], "POST")
        self.assertEqual(endpoints["/api/slope-library/map"]["method"], "GET")
        for path in ("/api/manual/slopes/{slope_id}", "/api/dossier-recognition",
                     "/api/slope-library/batch", "/api/slope-library/merge"):
            self.assertNotIn(path, endpoints)
        for name in ("attributes", "identity", "field-notes"):
            endpoint = endpoints["/api/slope-library/" + name]
            self.assertEqual(endpoint["method"], "GET/POST")
            self.assertEqual(endpoint["status"], "implemented")

    def test_reserved_interfaces_are_visible(self) -> None:
        payload = interface_payload()
        reserved = [row for row in payload["interfaces"] if row["status"] != "implemented"]
        self.assertTrue(any(row["path"] == "/api/monitoring/observations" for row in reserved))
        implemented = [row for row in payload["interfaces"] if row["status"] == "implemented"]
        self.assertTrue(any(row["path"] == "/api/multimodal/assets" for row in implemented))

        paths = {row["path"] for row in implemented}
        self.assertFalse(any(path.startswith("/api/risk/") for path in paths))
        self.assertNotIn("/api/export/risk-standalone", paths)
        self.assertTrue({"/api/professional/" + name for name in ("field", "slopes", "rules", "trial")} <= paths)

    def test_completeness_counts_dossier_fields_only(self):
        from tests.support import sample_graph
        graph = sample_graph()
        graph["nodes"][0]["props"]["slope_height_m"] = 24
        report, = build_completeness(graph)["reports"]
        codes = {r["code"] for r in report["fields"]}
        self.assertIn("slope_height_m", codes)
        self.assertNotIn("slope_height_m", report["blocking_items"])
        self.assertNotIn("risk_rules", codes)
        self.assertIn("stability", report["blocking_items"])

    def test_schema_exposes_missing_semantics(self) -> None:
        payload = schema_payload()
        self.assertIn("unknown", payload["missing_value_semantics"])
        self.assertIn("not_observed", payload["missing_value_semantics"])
        self.assertIn("VisualAsset", payload["node_types"])
        self.assertIn("PointCloudAsset", payload["node_types"])
        self.assertIn("DERIVED_FROM", payload["relation_types"])
        self.assertEqual(payload["multimodal"]["contract_path"], "/api/multimodal/schema")

    def test_dictionary_exposes_only_the_shared_compiled_contract(self) -> None:
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from slopekg.library.attribute_contract import contract
        from tests.support import workspace_paths
        with TemporaryDirectory() as directory:
            paths = workspace_paths(Path(directory))
            payload = attribute_dictionary_payload(paths)
            current = contract(paths)
        self.assertEqual(payload, {"schema_version": current["dictionary_version"], "compiled_contract": current})
        self.assertIn("slope_height_m", {field["code"] for field in current["fields"]})
        self.assertTrue(all(isinstance(field["selectable"], bool) for field in current["fields"]))

    def test_stability_scenario_keys_merge_equivalent_condition_names(self) -> None:
        deterministic = {
            "condition": "饱和状态", "safety_factor": 1.04, "required_factor": None,
            "status": "欠稳定", "analysis_scope": "现状边坡",
        }
        semantic = {
            "condition": "饱水状态", "safety_factor": 1.04, "required_factor": None,
            "status": "欠稳定", "analysis_scope": "现状边坡",
        }

        self.assertEqual(stability_scenario_key(deterministic), stability_scenario_key(semantic))

    def test_semantic_stability_evidence_must_match_its_own_scenario(self) -> None:
        evidence = [
            {"id": "natural", "text": "天然状态稳定性系数为1.20，状态为基本稳定"},
            {"id": "rain", "text": "暴雨工况稳定性系数为1.04，状态为欠稳定"},
        ]
        scenario = {"condition": "暴雨工况", "safety_factor": 1.04, "status": "欠稳定"}

        self.assertEqual(matching_stability_evidence(scenario, ["natural", "rain"], evidence), "rain")


if __name__ == "__main__":
    unittest.main()
