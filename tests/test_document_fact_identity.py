"""Facts keep their source identity independently of dictionary proposals."""
from copy import deepcopy
import unittest

from slopekg.library.attribute_contract import compile_dictionary, recognition_metadata
from slopekg.document_scan.document_contract import consolidate, extract_claims
from slopekg.document_scan.document_workflow import apply_review
from tests.test_document_pipeline import block, claim, group


class DocumentFactIdentityTests(unittest.TestCase):
    def row(self, text='Pump A flow 12 L', block_id='p1_b1', **changes):
        data = claim(evidence=[{'block_id': block_id, 'quote': text}], **changes)
        row = extract_claims({'claims': [data]}, [block(block_id, text)],
                             [group(ids=[block_id])], 'doc')['claims'][0]
        row.update(status='source_aligned')
        return row

    def test_omitted_code_and_different_generated_keys_are_one_fact(self):
        a = self.row(field_code='', item_key='generated-a')
        b = self.row(field_code='height', item_key='generated-b')
        original = deepcopy([a, b])
        rows = consolidate([a, b])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['field_code'], 'height')
        self.assertEqual(len(rows[0]['classification_candidates']), 2)
        self.assertEqual([a, b], original)

    def test_disagreeing_codes_are_preserved_for_mapping_review(self):
        rows = consolidate([self.row(field_code='height'), self.row(field_code='width')])
        self.assertEqual(len(rows), 1)
        self.assertEqual({c['field_code'] for c in rows[0]['classification_candidates']}, {'height', 'width'})
        self.assertEqual(rows[0]['status'], 'pending')
        self.assertIn('attribute_mapping_conflict', rows[0]['quality_issues'])
        rows[0].update(recognition_metadata(rows[0], {'fields': []}))
        self.assertEqual(rows[0]['attribute_mapping_review'], 'conflict')
        self.assertIsNone(rows[0]['attribute_code'])

    def test_codes_and_generated_keys_cannot_hide_conflicting_values(self):
        a = self.row('Pump A flow 10 L', value='10', field_code='', item_key='local-a')
        b = self.row('Pump A flow 11 L', value='11', field_code='height', item_key='local-b')
        rows = consolidate([a, b])
        self.assertEqual(len(rows), 2)
        self.assertTrue(all('possible_conflict' in r['quality_issues'] for r in rows))
        self.assertTrue(all(r['status'] == 'pending' for r in rows))

    def test_distinct_source_rows_with_equal_values_survive(self):
        a = self.row('Pump A record R1: flow 12 L', item_key='generated-a')
        b = self.row('Pump A record R2: flow 12 L', item_key='generated-b')
        self.assertEqual(len(consolidate([a, b])), 2)
        # A separate physical block is still a separate source occurrence.
        c = self.row(block_id='p1_b2')
        self.assertEqual(len(consolidate([self.row(), c])), 2)

    def test_distinct_literal_record_ids_can_separate_parallel_values(self):
        a = self.row('Pump A record R1: flow 10 L', value='10', item_key='R1')
        b = self.row('Pump A record R2: flow 11 L', value='11', item_key='R2')
        rows = consolidate([a, b])
        self.assertEqual(len(rows), 2)
        self.assertTrue(all('possible_conflict' not in r['quality_issues'] for r in rows))

    def test_whole_table_or_values_as_keys_do_not_prove_distinct_records(self):
        text = 'Pump A record R1: flow 10 L; record R2: flow 11 L'
        for a_key, b_key in [('R1', 'R2'), ('10', '11')]:
            with self.subTest(keys=(a_key, b_key)):
                rows = consolidate([self.row(text, value='10', item_key=a_key),
                                    self.row(text, value='11', item_key=b_key)])
                self.assertTrue(all('possible_conflict' in r['quality_issues'] for r in rows))

    def test_different_parts_times_and_conditions_remain_separate(self):
        for dimension, first, second in [('scope', 'west', 'east'), ('time', 'Monday', 'Tuesday'),
                                          ('condition', 'dry', 'wet')]:
            with self.subTest(dimension=dimension):
                a = self.row('Pump A flow 10 L', value='10', **{dimension: first})
                b = self.row('Pump A flow 11 L', value='11', **{dimension: second})
                rows = consolidate([a, b])
                self.assertEqual(len(rows), 2)
                self.assertTrue(all('possible_conflict' not in r['quality_issues'] for r in rows))

    def test_self_parent_cannot_be_promoted_by_model_review(self):
        row = self.row(parent_subject='Pump A', parent_evidence=[{'block_id': 'p1_b1', 'quote': 'Pump A flow 12 L'}])
        self.assertIn('self_parent', row['quality_issues'])
        apply_review([row], {'reviews': [{'claim_id': row['id'], 'verdict': 'supported', 'reason': 'fixture'}],
                             'additions': []})
        self.assertEqual(row['status'], 'pending')
        self.assertEqual(row['parent_subject'], 'Pump A')

    def test_parent_cycle_stays_pending_and_does_not_mutate_raw_rows(self):
        a = self.row(parent_subject='Pump B')
        b = self.row('Pump B flow 12 L', subject='Pump B', parent_subject='Pump A')
        rows = consolidate([a, b])
        self.assertTrue(all('parent_cycle' in r['quality_issues'] for r in rows))
        self.assertTrue(all(r['status'] == 'pending' for r in rows))
        self.assertNotIn('parent_cycle', a['quality_issues'])

    def test_unknown_or_missing_observation_cannot_support_invented_boolean(self):
        for description, value in [('Pump A inspection pending', 'no'), ('Pump A has a mesh', 'yes')]:
            with self.subTest(description=description):
                row = self.row(description, value=value, unit='', unit_basis='', field_code='observed')
                self.assertIn('value_not_literal_in_evidence', row['quality_issues'])
                self.assertEqual(row['value'], value)
                self.assertEqual(row['quote'], description)

    def test_original_unknown_wording_is_not_coerced_into_false(self):
        row = self.row('Pump A inspection pending', value='inspection pending', unit='', unit_basis='',
                       field_code='observed')
        self.assertNotIn('value_not_literal_in_evidence', row['quality_issues'])
        self.assertEqual(row['value'], 'inspection pending')

    def collection_contract(self):
        return compile_dictionary({'schema_version':'test','sections': [{'code': 'synthetic', 'fields': [
            {'code': 'height', 'data_type': 'number'},
            {'code': 'members', 'data_type': 'array<object>', 'item_fields': [
                {'code': 'observation', 'data_type': 'string'}]},
            {'code': 'materials', 'data_type': 'array<string>'}]}]})

    def test_collection_members_are_not_declared_conflicting_or_auto_adopted(self):
        for code in ('members.observation', 'materials'):
            with self.subTest(code=code):
                source = 'Pump A has copper and steel parts'
                a = self.row(source, value='copper', unit='', unit_basis='', field_code=code, item_key='generated-a')
                b = self.row(source, value='steel', unit='', unit_basis='', field_code=code, item_key='generated-b')
                rows = consolidate([a, b], self.collection_contract())
                self.assertEqual(len(rows), 2)
                for row in rows:
                    self.assertIn('repeat_identity_requires_review', row['quality_issues'])
                    self.assertNotIn('possible_conflict', row['quality_issues'])
                    self.assertEqual(row['status'], 'pending')

    def test_same_source_record_in_a_collection_still_reports_conflicting_values(self):
        a = self.row('Pump A record R1: flow 10 L', value='10', field_code='members.observation', item_key='R1')
        b = self.row('Pump A record R1: flow 11 L', value='11', field_code='members.observation', item_key='R1')
        rows = consolidate([a, b], self.collection_contract())
        self.assertTrue(all('possible_conflict' in r['quality_issues'] for r in rows))
        self.assertTrue(all('repeat_identity_requires_review' not in r['quality_issues'] for r in rows))

    def test_ambiguous_record_identity_never_bypasses_review_for_numeric_collections(self):
        a = self.row('Pump A flow 10 L', value='10', field_code='members.observation', item_key='generated-a')
        b = self.row('Pump A flow 11 L', value='11', field_code='members.observation', item_key='generated-b')
        rows = consolidate([a, b], self.collection_contract())
        self.assertTrue(all(r['status'] == 'pending' and r['quality_issues'] for r in rows))
        self.assertTrue(all('repeat_identity_requires_review' in r['quality_issues'] for r in rows))

    def test_scalar_or_unresolved_coding_does_not_get_collection_exemption(self):
        for codes in (('height', 'height'), ('', 'members.observation'), ('height', 'members.observation')):
            with self.subTest(codes=codes):
                a = self.row('Pump A flow 10 L', value='10', field_code=codes[0], item_key='generated-a')
                b = self.row('Pump A flow 11 L', value='11', field_code=codes[1], item_key='generated-b')
                rows = consolidate([a, b], self.collection_contract())
                self.assertTrue(all('possible_conflict' in r['quality_issues'] for r in rows))

    def test_disputed_mapping_cannot_turn_scalar_conflict_into_collection_members(self):
        a = self.row('Pump A flow 10 L', value='10', field_code='members.observation')
        a['attribute_mapping_review'] = 'conflict'
        b = self.row('Pump A flow 11 L', value='11', field_code='members.observation')
        rows = consolidate([a, b], self.collection_contract())
        self.assertTrue(all('possible_conflict' in r['quality_issues'] for r in rows))


if __name__ == '__main__':
    unittest.main()
