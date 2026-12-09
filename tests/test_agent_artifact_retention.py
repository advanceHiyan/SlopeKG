"""Broken delivery artifacts do not erase evidence or silently admit bad rows."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from slopekg.DSHscan.gateway import dump
from slopekg.DSHscan.pipeline import validate_outputs
from tests import test_agent_recognition as fixtures


class ArtifactRetention(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.manifest, self.fact = fixtures.AgentContracts().fixture(self.root)
        self.calls = [{'tool': 'view_image', 'status': 'ok', 'args': {'path': 'inputs/p2.png'}}]

    def facts(self, rows):
        (self.root/'outputs/facts.jsonl').write_text(
            '\n'.join(json.dumps(row, ensure_ascii=False) for row in rows), encoding='utf-8')

    def check(self, **kwargs):
        return validate_outputs(self.root, self.manifest, self.calls, **kwargs)

    def test_missing_report_keeps_candidate_and_source_artifact_unchanged(self):
        file = self.root/'outputs/facts.jsonl'
        original = file.read_bytes()
        (self.root/'outputs/report.md').unlink()
        checked = self.check()
        self.assertEqual(checked['facts'][0]['value'], 2)
        self.assertEqual(checked['facts'][0]['validation_status'], 'valid')
        self.assertEqual(len(checked['usable_facts']), 1)
        self.assertEqual(checked['actual_image_pages'], 1)
        self.assertTrue(checked['errors'])
        self.assertEqual(file.read_bytes(), original)

    def test_missing_objects_keeps_fact_but_disallows_unknown_reference(self):
        (self.root/'outputs/objects.json').unlink()
        checked = self.check()
        self.assertEqual(len(checked['facts']), 1)
        self.assertEqual(checked['facts'][0]['validation_status'], 'quarantined')
        self.assertIn('Unknown fact object: f', checked['facts'][0]['validation_errors'])
        self.assertEqual(checked['usable_facts'], [])

    def test_bad_json_and_bad_utf8_lines_do_not_erase_valid_neighbors(self):
        second = {**self.fact, 'id': 'f2', 'value': 3}
        (self.root/'outputs/facts.jsonl').write_bytes(json.dumps(self.fact).encode()+
            b'\n{unfinished\n\xff\n[]\n'+json.dumps(second).encode()+b'\n')
        checked = self.check()
        self.assertEqual([f['id'] for f in checked['facts']], ['f', 'f2'])
        self.assertEqual([f['source_line'] for f in checked['facts']], [1, 5])
        self.assertEqual(len(checked['usable_facts']), 2)
        self.assertEqual([d['line'] for d in checked['diagnostics'] if d['artifact'] == 'facts.jsonl'], [2, 3, 4])

    def test_duplicate_fact_ids_quarantine_every_ambiguous_row_only(self):
        self.facts([self.fact, {**self.fact, 'value': 3}, {**self.fact, 'id': 'unique'}])
        checked = self.check()
        self.assertEqual(len(checked['facts']), 3)
        self.assertEqual([f['id'] for f in checked['usable_facts']], ['unique'])
        self.assertEqual([f['validation_status'] for f in checked['facts']], ['quarantined', 'quarantined', 'valid'])

    def test_duplicate_object_ids_do_not_silently_choose_one_owner(self):
        dump(self.root/'outputs/objects.json', {'objects': [
            {'id': 'o', 'document_id': 'd'}, {'id': 'o', 'document_id': 'd'}]})
        checked = self.check()
        self.assertEqual(len(checked['objects']), 2)
        self.assertTrue(all(o['validation_status'] == 'quarantined' for o in checked['objects']))
        self.assertEqual(checked['usable_facts'], [])

    def test_malformed_object_and_unknown_owner_do_not_hide_other_candidates(self):
        objects = json.loads((self.root/'outputs/objects.json').read_text())
        objects['objects'].extend([None, {'id': [], 'document_id': 'd'}])
        dump(self.root/'outputs/objects.json', objects)
        self.facts([self.fact, {**self.fact, 'id': 'unknown', 'object': 'absent'}])
        checked = self.check()
        self.assertEqual(len(checked['facts']), 2)
        self.assertEqual([f['id'] for f in checked['usable_facts']], ['f'])
        self.assertEqual(len(checked['objects']), 2)

    def test_bad_coverage_does_not_zero_image_reads_or_candidate_count(self):
        dump(self.root/'outputs/coverage.json', {'pages': [None, {'document_id': []}]})
        checked = self.check()
        self.assertEqual(len(checked['facts']), 1)
        self.assertEqual(len(checked['objects']), 1)
        self.assertEqual(checked['actual_image_pages'], 1)
        self.assertTrue(checked['errors'])

    def test_malformed_figure_record_does_not_drop_facts_or_later_archives(self):
        self.manifest['workflow'] = 'recognition_to_library'
        dump(self.root/'outputs/figures.json', {'figures': [None,
            {'document_id': 'd', 'page': 2, 'bbox': [0, 0, 1, 1]}]})
        checked = self.check()
        self.assertEqual(len(checked['facts']), 1)
        self.assertEqual(len(checked['figures']), 1)
        self.assertTrue(any(d['artifact'] == 'figures.json' and d['item_index'] == 0
                            for d in checked['diagnostics']))

    def test_parent_cycles_and_self_parent_facts_are_quarantined(self):
        for objects in [[{'id': 'o', 'document_id': 'd', 'parent_object': 'o'}],
                        [{'id': 'o', 'document_id': 'd', 'parent_object': 'p'},
                         {'id': 'p', 'document_id': 'd', 'parent_object': 'o'}]]:
            with self.subTest(objects=objects):
                dump(self.root/'outputs/objects.json', {'objects': objects})
                checked = self.check()
                self.assertEqual(checked['usable_facts'], [])
                self.assertTrue(any('cycle' in error for error in checked['errors']))
        dump(self.root/'outputs/objects.json', {'objects': [{'id': 'o', 'document_id': 'd'}]})
        self.facts([{**self.fact, 'parent_object': 'o'}])
        self.assertEqual(self.check()['usable_facts'], [])

    def test_host_override_uses_same_validation_without_mutating_source_or_argument(self):
        self.facts([{**self.fact, 'object': 'missing'}])
        raw = (self.root/'outputs/facts.jsonl').read_bytes()
        overrides = [deepcopy(self.fact)]
        before = deepcopy(overrides)
        checked = self.check(facts_override=overrides)
        self.assertFalse(checked['errors'])
        self.assertEqual(len(checked['usable_facts']), 1)
        self.assertEqual(overrides, before)
        self.assertEqual((self.root/'outputs/facts.jsonl').read_bytes(), raw)
        self.assertTrue(self.check()['errors'])

    def test_override_cannot_conceal_unreadable_original_rows_or_other_deliverables(self):
        (self.root/'outputs/facts.jsonl').write_text('{bad-json', encoding='utf-8')
        (self.root/'outputs/report.md').unlink()
        checked = self.check(facts_override=[self.fact])
        self.assertEqual(len(checked['facts']), 1)
        self.assertEqual({d['artifact'] for d in checked['diagnostics']}, {'facts.jsonl', 'report.md'})
        self.assertTrue(checked['errors'])


if __name__ == '__main__': unittest.main()
