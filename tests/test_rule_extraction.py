from __future__ import annotations

import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch

import fitz
from slopekg.core.storage import read_json
from pypdf import PdfWriter
from tests.support import workspace_paths
from slopekg.assessment.rule_extraction import (
    RuleExtractionPipeline,
    validate_llm_payload,
)
from slopekg.graph.schema import interface_payload


class RuleExtractionTests(unittest.TestCase):
    def test_native_text_quality_only_uses_encoding_errors(self):
        from slopekg.assessment.rule_extraction import mojibake_ratio
        self.assertEqual(mojibake_ratio("犐犆犛狆犲犮犻"), 0)
        self.assertEqual(mojibake_ratio("甲\ufffd乙\x00"), 0.5)

    def test_catalog_searches_nested_source_directories(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            paths = workspace_paths(Path(directory))
            nested_dir = paths.raw_dir / "人工智能资料"
            nested_dir.mkdir(parents=True)
            writer = PdfWriter()
            writer.add_blank_page(width=100, height=100)
            with (nested_dir / "公路工程地质勘察规范.pdf").open("wb") as stream:
                writer.write(stream)
            rows = RuleExtractionPipeline(paths).catalog_documents()
        nested, = rows
        self.assertEqual(nested['code'], "公路工程地质勘察规范")
        self.assertEqual(nested['authority'], "")
        self.assertIn("人工智能资料", nested["path"])
        self.assertEqual(nested["target_pages"], [])

    @patch("slopekg.assessment.rule_extraction.make_paddle_ocr", side_effect=AssertionError("OCR not expected"))
    def test_explicit_selection_and_no_keyword_candidates(self, _ocr):
        with tempfile.TemporaryDirectory() as directory:
            paths = workspace_paths(Path(directory))
            folder = paths.raw_dir / '02_规则来源'
            folder.mkdir(parents=True)
            with fitz.open() as doc:
                for value in (1,2):
                    page = doc.new_page()
                    page.insert_text((20,40), f'Fs={value}.0+delta\n' + 'verified observations.\n'*10)
                doc.save(folder/'公路滑坡防治设计规范.pdf')
            pipeline=RuleExtractionPipeline(paths)
            source,=pipeline.catalog_documents()
            self.assertFalse(source['target_pages'])
            self.assertNotIn('3334', source['code'])
            with self.assertRaises(ValueError):
                pipeline.run()
            self.assertFalse(paths.rules_json.exists())
            selection={source['id']:'2'}
            pipeline.run(use_llm=False,page_selection=selection)
            library=read_json(paths.rules_json)
            self.assertEqual(library['documents'][0]['selected_pages'],[2])
            self.assertEqual(library['rules'],[])
            self.assertEqual(library['formulas'],[])
            self.assertFalse(library['execution_enabled'])
            old=paths.rules_json.read_bytes()
            with self.assertRaises(ValueError):
                pipeline.run(use_llm=False,page_selection={source['id']:'none'})
            self.assertEqual(paths.rules_json.read_bytes(),old)

    @patch("slopekg.assessment.rule_extraction.make_paddle_ocr", side_effect=AssertionError("OCR not expected"))
    @patch("slopekg.models.model_client.CompatibleVisionClient")
    @patch("slopekg.models.settings.resolve")
    def test_only_explicitly_selected_pages_reach_the_model(self, resolve, client, _ocr):
        resolve.return_value.identity.return_value = {}
        resolve.return_value.model = "offline"
        complete = client.return_value.complete
        complete.return_value = ({"rules": [{"title": "sample", "page": 2, "evidence_quote": "source_2"}]}, {})
        with tempfile.TemporaryDirectory() as directory:
            paths = workspace_paths(Path(directory))
            folder = paths.raw_dir / "02_规则来源"
            folder.mkdir(parents=True)
            for name in ("source", "unselected"):
                with fitz.open() as doc:
                    for number in (1, 2):
                        doc.new_page().insert_text((20, 40), f"{name}_{number}\n" + "observations.\n" * 12)
                    doc.save(folder / f"{name}.pdf")
            pipeline = RuleExtractionPipeline(paths)
            with self.assertRaises(ValueError):
                pipeline.run(include_unselected=True)
            client.assert_not_called()
            source = next(d for d in pipeline.catalog_documents() if d["code"] == "source")
            pipeline.run(page_selection={source["id"]: "2"}, include_unselected=True)
            complete.assert_called_once()
            prompt = complete.call_args.kwargs["prompt"]
            self.assertIn("source_2", prompt)
            self.assertNotIn("source_1", prompt)
            self.assertNotIn("unselected", prompt)
            rule, = read_json(paths.rules_json)["rules"]
            self.assertEqual(rule["evidence_quote"], "source_2")
            self.assertFalse(rule["execution_enabled"])

    def test_llm_candidate_requires_quote_from_claimed_page(self) -> None:
        document = {"id": "doc1", "code": "TEST-1"}
        pages = [{
            "id": "doc1_p0002",
            "document_id": "doc1",
            "document_code": "TEST-1",
            "source_type": "official_standard",
            "page": 2,
            "text": "稳定系数 Fs≤1.00 时判定为不稳定状态。",
        }]
        payload = {
            "rules": [
                {
                    "title": "稳定性判定",
                    "page": 2,
                    "evidence_quote": "稳定系数 Fs≤1.00 时判定为不稳定状态。",
                },
                {
                    "title": "被模型改写的错误候选",
                    "page": 2,
                    "evidence_quote": "稳定系数 Fs≤1.05 时判定为不稳定状态。",
                },
            ],
            "formulas": [],
            "threshold_tables": [],
        }

        result = validate_llm_payload(document, pages, payload)

        self.assertEqual(len(result["rules"]), 1)
        self.assertEqual(result["rejected"], 1)
        self.assertEqual(result["rules"][0]["evidence_validation"], "passed")

    def test_formula_requires_expression_in_page_text(self) -> None:
        document = {"id": "doc1", "code": "TEST-1"}
        pages = [{
            "id": "doc1_p0002",
            "document_id": "doc1",
            "document_code": "TEST-1",
            "page": 2,
            "text": "按式计算滑坡推力。\nTi = Ks Wi sinαi − Wi cosαi tanφi",
        }]
        payload = {
            "rules": [],
            "threshold_tables": [],
            "formulas": [
                {
                    "name": "正确公式",
                    "page": 2,
                    "expression_text": "Ti = Ks Wi sinαi − Wi cosαi tanφi",
                    "evidence_quote": "Ti = Ks Wi sinαi − Wi cosαi tanφi",
                },
                {
                    "name": "被模型改写的公式",
                    "page": 2,
                    "expression_text": "Ti = 2 Ks Wi sinαi",
                    "evidence_quote": "按式计算滑坡推力。",
                },
            ],
        }

        result = validate_llm_payload(document, pages, payload)

        self.assertEqual(len(result["formulas"]), 1)
        self.assertEqual(result["rejected"], 1)

    def test_rule_interfaces_are_marked_implemented(self) -> None:
        interfaces = {(row["method"], row["path"]): row["status"] for row in interface_payload()["interfaces"]}
        self.assertEqual(interfaces[("GET", "/api/professional/rules")], "implemented")
        self.assertEqual(interfaces[("GET", "/api/rules/library")], "implemented")

    def test_no_guessing_from_table_titles_or_columns(self) -> None:
        quote="不稳定 F<1.0 欠稳定 1.0≤F<1.05"
        document={"id":"doc1","code":"TEST"}
        pages=[{"id":"p1","page":2,"text":quote}]
        rows=[{"滑坡稳定状态":"不稳定","滑坡稳定系数F":"F<1.0"},
              {"滑坡稳定状态":"欠稳定","滑坡稳定系数F":"1.0≤F<1.05"}]
        for title in ('滑坡稳定状态划分','原表乙','隧道工程注意事项'):
            result=validate_llm_payload(document,pages,dict(threshold_tables=[
                dict(title=title,page=2,rows=rows,evidence_quote=quote)]))
            self.assertEqual(result['threshold_tables'][0]['rows'],rows)
            self.assertFalse(result['threshold_tables'][0]['execution_enabled'])
            self.assertEqual(result['rules'],[])

    def test_shared_evidence_keeps_distinct_rules_and_formula_applicability(self) -> None:
        quote='a=b+c and different applicability conditions'
        result=validate_llm_payload(dict(id='doc1',code='X'),[dict(id='p1',page=1,text=quote)],dict(
            rules=[dict(page=1,title=t,evidence_quote=quote) for t in ('桥梁','边坡')],
            formulas=[dict(page=1,expression_text='a=b+c',applicability=t,evidence_quote=quote)
                      for t in ('一','二')]))
        for kind in ('rules','formulas'):
            self.assertEqual(len({r['id'] for r in result[kind]}),2)
            self.assertTrue(all('system_applicability' not in r for r in result[kind]))


if __name__ == "__main__":
    unittest.main()
