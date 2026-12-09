"""The dictionary compiler is generic: maturity does not erase source wording."""
import unittest

from slopekg.library.attribute_contract import (
    compile_dictionary,
    contract,
    normalize_value,
    resolve_field,
    recognition_metadata,
    recognition_prompt,
)


def dictionary():
    return {'schema_version': 'test', 'sections': [{'code': 'survey', 'label_zh': '调查', 'fields': [
        {'code': 'height', 'label_zh': '坡高', 'data_type': 'number', 'unit': 'm'},
        {'code': 'condition', 'label_zh': '现状', 'data_type': 'enum', 'enum': ['完好', '损坏']},
        {'code': 'items', 'label_zh': '现场部件', 'data_type': 'array<object>', 'item_fields': [
            {'code': 'kind', 'label_zh': '类别', 'data_type': 'string', 'status': 'DEFERRED_TAXONOMY'},
            {'code': 'description', 'label_zh': '原文描述', 'data_type': 'string'},
            {'code': 'frequency', 'label_zh': '频次', 'data_type': 'string', 'status': 'TODO_DEFINE_FORMAT'}]},
        {'code': 'monitor_text', 'label_zh': '监测项目', 'data_type': 'array<string>', 'status': 'TEMPORARY_FIELD'},
        {'code': 'observed', 'label_zh': '是否观测', 'data_type': 'boolean'},
        {'code': 'photo', 'label_zh': '照片', 'data_type': 'array<file_ref>'},
        {'code': 'external', 'label_zh': '外部监测', 'data_type': 'array<uri>', 'status': 'DEFERRED_INTEGRATION'},
        {'code': 'proposal', 'label_zh': '建议项', 'data_type': 'boolean', 'status': 'PROPOSED_EXTENSION'},
    ]}]}


class AttributeContractTests(unittest.TestCase):
    def test_types_and_maturity_drive_collection_without_field_specific_rules(self):
        fields = {f['code']: f for f in compile_dictionary(dictionary())['fields']}
        self.assertTrue(fields['items.kind']['selectable'])
        self.assertTrue(fields['items.frequency']['selectable'])
        self.assertTrue(fields['monitor_text']['selectable'])
        self.assertEqual(fields['items.kind']['repeat_path'], 'items')
        self.assertEqual(fields['photo']['collection_kind'], 'attachment')
        self.assertEqual(fields['external']['collection_kind'], 'external_reference')
        self.assertTrue(fields['proposal']['selectable'])
        self.assertEqual(fields['proposal']['normalization_status'], 'pending_definition')

    def test_arbitrary_new_dictionary_field_needs_no_code_branch(self):
        source = dictionary()
        source['sections'][0]['fields'].append({'code': 'new_description', 'label_zh': '新增描述', 'data_type': 'string'})
        compiled = compile_dictionary(source)
        self.assertEqual(resolve_field('新增描述', compiled)['code'], 'new_description')
        self.assertIsNone(resolve_field('相似的新增描述', compiled))

    def test_duplicate_labels_are_not_forcibly_mapped(self):
        source = dictionary()
        source['sections'][0]['fields'].append({'code': 'other.height', 'label_zh': '坡高', 'data_type': 'number'})
        compiled = compile_dictionary(source)
        self.assertIsNone(resolve_field('坡高', compiled))
        self.assertEqual(resolve_field('height', compiled)['code'], 'height')

    def test_raw_values_are_not_graded_converted_or_coerced(self):
        fields = {f['code']: f for f in compile_dictionary(dictionary())['fields']}
        self.assertEqual(normalize_value(fields['height'], 12)['normalized_value'], 12)
        self.assertIsNone(normalize_value(fields['height'], '约 12～15 米')['normalized_value'])
        self.assertIsNone(normalize_value(fields['condition'], '看起来有些损伤')['normalized_value'])
        self.assertIsNone(normalize_value(fields['items.frequency'], '近三年两次，前年未调查')['normalized_value'])
        self.assertIsNone(normalize_value(fields['observed'], '未核查')['normalized_value'])
        self.assertEqual(normalize_value(fields['observed'], False)['normalized_value'], False)
        with self.assertRaises(ValueError):
            normalize_value(fields['height'], float('nan'))

    def test_real_dictionary_all_eligible_leaves_remain_collectable(self):
        compiled = contract()
        self.assertGreater(len(compiled['fields']), 70)
        for row in compiled['fields']:
            with self.subTest(code=row['code']):
                self.assertEqual(row['selectable'], row['collection_kind'] == 'attribute')
                if row['status'] in {'DEFERRED_TAXONOMY', 'TODO_DEFINE_FORMAT', 'TODO_CONFIRM_ENUM', 'TEMPORARY_FIELD', 'PROPOSED_EXTENSION'}:
                    self.assertTrue(row['selectable'])
        self.assertEqual(sum(f['selectable'] for f in compiled['fields']), 82)
        self.assertTrue(all(f['collection_kind'] in {'attachment', 'external_reference'}
                            for f in compiled['fields'] if not f['selectable']))

    def test_recognition_metadata_preserves_unknown_codes_and_separates_attachments(self):
        compiled = compile_dictionary(dictionary())
        self.assertEqual(recognition_metadata({'field_code': 'unknown', 'field': '坡高'}, compiled),
                         {'attribute_mapping_status': 'unmapped', 'attribute_code': None,
                          'attribute_mapping_review': 'not_applicable', 'attribute_mapping_basis': 'unresolved'})
        self.assertEqual(recognition_metadata({'field': '坡高'}, compiled)['attribute_code'], 'height')
        self.assertEqual(recognition_metadata({'field_code': 'photo'}, compiled)['attribute_mapping_status'], 'not_collectable')
        self.assertEqual(recognition_metadata({'field_code': 'height'}, compiled)['attribute_mapping_status'], 'mapped')
        candidate = recognition_metadata({'field_code': 'height', 'field': '建议', 'value': '下次调查再测量'}, compiled)
        self.assertEqual(candidate['attribute_mapping_review'], 'pending')
        self.assertEqual(candidate['attribute_mapping_basis'], 'supplied_code')
        self.assertEqual(recognition_metadata({'field': '坡高'}, compiled)['attribute_mapping_basis'], 'exact_label')
        sparse = {'fields': [{'code': 'height', 'label_path': '调查 / 坡高', 'selectable': True}]}
        self.assertEqual(recognition_metadata({'field': '未对应自由描述'}, sparse)['attribute_mapping_status'], 'unmapped')
        self.assertEqual(recognition_metadata({'field': '调查 / 坡高'}, sparse)['attribute_code'], 'height')

    def test_mapping_disagreement_cannot_be_washed_out_by_reapplying_metadata(self):
        compiled = compile_dictionary(dictionary())
        raw = {'field_code': 'height', 'classification_candidates': [
            {'field_code': 'height'}, {'field_code': 'condition'}]}
        for _ in range(2):
            raw.update(recognition_metadata(raw, compiled))
            self.assertEqual(raw['attribute_mapping_review'], 'conflict')
            self.assertEqual(raw['attribute_mapping_status'], 'unmapped')
            self.assertIsNone(raw['attribute_code'])

    def test_compact_recognition_prompt_keeps_full_dictionary_and_scope_policy(self):
        compiled = contract()
        prompt = recognition_prompt(compiled)
        self.assertLess(len(prompt), 10000)
        for field in compiled['fields']:
            self.assertIn(field['code'] + ' | ', prompt)
        self.assertIn('不匹配仍保存自由事实', prompt)


if __name__ == '__main__':
    unittest.main()
