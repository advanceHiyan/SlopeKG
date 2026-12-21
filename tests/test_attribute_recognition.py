"""The same frozen field definition governs validation and canonical source records."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from slopekg.DSHscan.pipeline import AgentPipeline, sha, validate_outputs
from slopekg.DSHscan.gateway import dump
from slopekg.library.attribute_contract import (
    recognition_contract,
    recognition_prompt,
    recognition_metadata,
)
from slopekg.document_scan.document_contract import consolidate, extract_claims, reconcile
from slopekg.document_scan.document_pipeline import extraction_batches, fits
from slopekg.document_scan.document_settings import DocumentSettings
from slopekg.models.prompts import Document as document_prompts
from slopekg.document_scan.document_workflow import wire_claim, audit_index, apply_review
from slopekg.library.slope_library import basic_documents, normalize_objects
from slopekg.core.storage import write_jsonl
from tests import test_agent_recognition as agent_fixtures
from tests.test_document_pipeline import block, claim, group
from tests.support import workspace_paths


class AttributeRecognitionTests(unittest.TestCase):
    def test_agent_unknown_code_keeps_raw_but_requires_correction_before_admission(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            manifest, fact = agent_fixtures.AgentContracts().fixture(root)
            compiled = recognition_contract()
            dump(root / 'attribute-contract.json', compiled)
            manifest['attribute_contract_sha256'] = sha(root / 'attribute-contract.json')
            fact.update(field_code='not.in.the.dictionary', item_key='local-row-1', scope='west', time='last spring')
            (root / 'outputs/facts.jsonl').write_text(json.dumps(fact), encoding='utf-8')
            calls = [{'tool': 'view_image', 'status': 'ok', 'args': {'path': './inputs/p2.png'}}]
            result = validate_outputs(root, manifest, calls)
            self.assertTrue(result['errors'])
            self.assertEqual(result['facts'][0]['attribute_mapping_status'], 'invalid')
            self.assertEqual(result['facts'][0]['validation_status'], 'quarantined')
            for key in ('field', 'value', 'field_code', 'item_key', 'scope', 'time'):
                self.assertEqual(result['facts'][0][key], fact[key])
            dump(root / 'attribute-contract.json', {'fields': []})
            self.assertTrue(validate_outputs(root, manifest, calls)['errors'])

    def test_new_contract_distinguishes_notes_missing_fields_and_actual_business_cells(self):
        with TemporaryDirectory() as td:
            root=Path(td)
            manifest,fact=agent_fixtures.AgentContracts().fixture(root)
            calls=[{'tool':'view_image','status':'ok','args':{'path':'./inputs/p2.png'}}]
            objects = json.loads((root/'outputs/objects.json').read_text(encoding='utf8'))
            objects['objects'].append(dict(id='body',name='W1',type='body',document_id='d',parent_object='o',
                                           source=dict(physical_page=2,locator='body')))
            dump(root/'outputs/objects.json',objects)
            for changes,valid in [
                ({'field_code':'@source'},True),
                ({'field_code':'@gap','gap_reason':'缺少结构分类'},True),
                ({'field_code':'@gap'},False),({'field_code':''},False),
                ({'field_code':'slope_height_m','value':12},False),
                ({'field_code':'slope_height_m','value':'约2'},True),
                ({'field_code':'body.height_m','item_key':''},False),
                ({'field_code':'body.height_m','item_key':'W1'},False),
                ({'field_code':'body.height_m','item_key':'W1','object':'body','parent_object':'o','scope_kind':'local'},True),
                ({'field_code':'stability.factor','value':'2','unit':'1','item_key':'A','role':'requirement'},False),
                ({'field_code':'stability.requirement','value':'2','unit':'1','item_key':'A','role':'requirement'},True)]:
                with self.subTest(changes=changes):
                    row={**fact,**changes}
                    if row['unit']=='1':
                        row['evidence']={**fact['evidence'],'quote':'Fs 2'}
                    (root/'outputs/facts.jsonl').write_text(json.dumps(row),encoding='utf-8')
                    checked=validate_outputs(root,manifest,calls)
                    self.assertEqual(not checked['errors'],valid,checked['errors'])
                    self.assertEqual(checked['facts'][0]['value'],row['value'])

    def test_agent_prepare_freezes_complete_contract_without_a_model_call(self):
        import fitz
        with TemporaryDirectory() as td:
            root = Path(td)
            paths = workspace_paths(root)
            model = root / 'profile.json'
            dump(model, agent_fixtures.profile().__dict__)
            source = root / 'source.pdf'
            with fitz.open() as pdf:
                pdf.new_page().insert_text((30, 30), 'Open synthetic document')
                pdf.save(source)
            with patch('slopekg.DSHscan.pipeline.AgentGateway', side_effect=AssertionError('no model')):
                result = AgentPipeline(paths, model).run([source], prepare_only=True)
            self.assertEqual(result['processing_status'], 'prepared')
            workspace = Path(result['run_directory']) / 'workspace'
            compiled = json.loads((workspace / 'attribute-contract.json').read_text(encoding='utf-8'))
            manifest = json.loads((workspace / 'manifest.json').read_text(encoding='utf-8'))
            self.assertEqual(compiled, recognition_contract(paths))
            self.assertEqual(manifest['attribute_contract_sha256'], sha(workspace / 'attribute-contract.json'))

    def test_document_generated_keys_do_not_duplicate_the_same_source_record(self):
        raw = [claim(field_code='slope_height_m', item_key='record-a'),
               claim(field_code='slope_height_m', item_key='record-b')]
        claims = extract_claims({'claims': raw}, [block()], [group()], 'doc')['claims']
        merged = consolidate(claims)
        self.assertEqual(len(merged), 1)
        self.assertEqual([c['item_key'] for c in merged[0]['classification_candidates']], ['record-a', 'record-b'])
        for row in claims:
            self.assertEqual(wire_claim(row)['item_key'], row['item_key'])
            self.assertEqual(wire_claim(row)['field_code'], 'slope_height_m')
        wire = audit_index(claims, [group()], [])
        index = [dict(zip(wire['claim_columns'], row, strict=True)) for row in wire['claim_index']]
        self.assertEqual([r['item_key'] for r in index], ['record-a', 'record-b'])
        review = reconcile({'reviews': [{'claim_id': c['id'], 'verdict': 'supported', 'reason': 'literal source',
                                         'supporting_evidence': [], 'correction': {}} for c in claims],
                            'additions': [], 'issues': []}, claims, [block()], [group()], 'doc')
        apply_review(claims, review)
        self.assertEqual(len(consolidate(claims)), 1)
        self.assertEqual(claims[0]['value'], raw[0]['value'])

    def test_unknown_codes_and_free_fields_remain_and_malformed_metadata_is_retained(self):
        raw = claim(field_code='unlisted.field', item_key='local', field='A new observation')
        result = extract_claims({'claims': [raw, claim(item_key={'not': 'a string'})]}, [block()], [group()], 'doc')
        self.assertEqual(len(result['claims']), 1)
        self.assertEqual(result['claims'][0]['field_code'], 'unlisted.field')
        self.assertEqual(result['invalid_claims'][0]['raw_claim']['item_key'], {'not': 'a string'})
        compiled = recognition_contract()
        self.assertEqual(recognition_metadata(raw, compiled)['attribute_mapping_status'], 'invalid')
        self.assertEqual(recognition_metadata({'field': 'unlisted free observation'}, compiled)['attribute_mapping_status'], 'invalid')

    def test_compact_dictionary_is_in_every_bounded_extraction_and_review_context(self):
        compiled = recognition_contract()
        dictionary = {'version': compiled['version'], 'fingerprint': compiled['fingerprint'],
                      'instructions': recognition_prompt(compiled)}
        batches = list(extraction_batches([group()], [block()], DocumentSettings(), attribute_dictionary=dictionary))
        self.assertEqual(len(batches), 1)
        self.assertEqual(batches[0]['attribute_dictionary'], dictionary)
        review = {**batches[0], 'claims': [wire_claim(extract_claims({'claims': [claim()]}, [block()], [group()], 'doc')['claims'][0])]}
        self.assertTrue(fits(document_prompts.RECONCILE, review, DocumentSettings()))
        for field in compiled['fields']:
            self.assertIn(field['code'], dictionary['instructions'])

    def test_basic_adapter_replay_preserves_scoped_candidates_without_new_extraction(self):
        with TemporaryDirectory() as td:
            paths = workspace_paths(Path(td))
            paths.parsed_dir.mkdir(parents=True)
            paths.extracted_dir.mkdir(parents=True)
            write_jsonl(paths.parsed_dir / 'documents.jsonl', [{'id': 'doc'}])
            write_jsonl(paths.parsed_dir / 'text_blocks.jsonl', [
                {'id': 'b', 'document_id': 'doc', 'page': 1, 'text': 'West: cloudy. Later: clear.'}])
            rows = [{'id': 'a', 'subject_key': 'test-slope', 'field': '渗水观察',
                     'field_code': 'piping_or_seepage.items.turbidity', 'item_key': 'west-before',
                     'value': 'cloudy', 'scope': 'west', 'time': 'before',
                     'evidence': [{'block_id': 'b', 'quote': 'West: cloudy.'}]},
                    {'id': 'b', 'subject_key': 'test-slope', 'field': '渗水观察',
                     'field_code': 'piping_or_seepage.items.turbidity', 'item_key': 'west-after',
                     'value': 'clear', 'scope': 'west', 'time': 'later',
                     'evidence': [{'block_id': 'b', 'quote': 'Later: clear.'}]}]
            write_jsonl(paths.extracted_dir / 'property_assertions.basic.jsonl', rows)
            documents = basic_documents(paths)
            facts = normalize_objects(documents[0])[0]['facts']
            self.assertEqual(len(facts), 2)
            self.assertTrue(all(f['attribute_mapping_status'] == 'mapped' for f in facts))
            for source, fact in zip(rows, facts):
                for key in ('value', 'field_code', 'item_key', 'scope', 'time'):
                    self.assertEqual(source[key], fact['raw'][key])
            self.assertFalse((paths.output_dir / 'assessment-workspace').exists())


if __name__ == '__main__':
    unittest.main()
