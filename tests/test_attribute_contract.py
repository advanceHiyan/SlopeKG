"""The schema drives both the recognition contract and actual typed writes."""
import unittest

from slopekg.library.attribute_contract import (
    compile_dictionary,
    contract,
    normalize_value,
    recognition_metadata,
    recognition_prompt,
)


def dictionary():
    return {'schema_version': 'test', 'sections': [{'code': 'survey', 'label_zh': '调查', 'fields': [
        {'code': 'height', 'label_zh': '坡高', 'data_type': 'number', 'unit': 'm'},
        {'code': 'condition', 'label_zh': '现状', 'data_type': 'enum', 'enum': ['完好', '损坏']},
        {'code': 'items', 'label_zh': '现场部件', 'data_type': 'array<object>', 'item_fields': [
            {'code': 'kind', 'label_zh': '类别', 'data_type': 'string'},
            {'code': 'description', 'label_zh': '原文描述', 'data_type': 'string'},
            {'code': 'frequency', 'label_zh': '频次', 'data_type': 'string'}]},
        {'code': 'monitor_text', 'label_zh': '监测项目', 'data_type': 'array<string>'},
        {'code': 'observed', 'label_zh': '是否观测', 'data_type': 'boolean'},
        {'code': 'photo', 'label_zh': '照片', 'data_type': 'array<file_ref>'},
        {'code': 'external', 'label_zh': '外部监测', 'data_type': 'array<uri>'},
        {'code': 'proposal', 'label_zh': '建议项', 'data_type': 'boolean'},
    ]}]}


class AttributeContractTests(unittest.TestCase):
    def test_typed_items_references_and_generic_additions(self):
        source = dictionary()
        source['sections'][0]['fields'].append({'code':'other.height','label_zh':'坡高','data_type':'number'})
        compiled = compile_dictionary(source)
        fields = {f['code']: f for f in compiled['fields']}
        self.assertEqual(fields['items.kind']['repeat_path'],'items')
        self.assertEqual(fields['photo']['collection_kind'],'attachment')
        self.assertEqual(fields['external']['collection_kind'],'external_reference')
        self.assertEqual(recognition_metadata({'field_code':'other.height'},compiled)['attribute_code'],'other.height')
        for code,status in [('height','mapped'),('photo','reference'),('@source','source'),('@gap','gap'),
                            ('unknown','invalid'),('坡高','invalid'),('','invalid')]:
            with self.subTest(code=code):
                self.assertEqual(recognition_metadata({'field':'坡高','field_code':code},compiled)['attribute_mapping_status'],status)
        self.assertIsNone(recognition_metadata({'field':'坡高'},compiled)['attribute_code'])
        with self.assertRaisesRegex(ValueError,'重复'):
            source['sections'][0]['fields'].append({'code':'height'})
            compile_dictionary(source)

    def test_fields_and_constraints_are_identical_for_the_model(self):
        compiled = contract()
        prompt = recognition_prompt(compiled)
        self.assertEqual(sum(f['identity'] for f in compiled['fields']),6)
        self.assertEqual(sum(not f['selectable'] for f in compiled['fields']),3)
        for f in compiled['fields']:
            self.assertTrue(f['description'].strip())
            self.assertIn(f['code']+' | ',prompt)
            self.assertIn(f['description'].splitlines()[0],prompt)
            self.assertEqual(f['selectable'],f['collection_kind']=='attribute')
            for cond in f['conditions']:
                self.assertIn(cond['field'],[s['code'] for s in compiled['fields']])
        self.assertIn('stability.factor',prompt)
        self.assertIn('stability.requirement',prompt)
        self.assertIn('cracks.items.offset_mm',prompt)
        self.assertIn('@source',prompt)
        self.assertIn('@gap',prompt)

    def test_no_lossy_value_conversions(self):
        fields = {f['code']:f for f in compile_dictionary(dictionary())['fields']}
        self.assertEqual(normalize_value(fields['height'],'最大约28米')['normalized_value'],
                         {'value':'28','unit':'m','stat':'最大','about':True})
        self.assertEqual(normalize_value(fields['height'],'约 12～15 米')['normalized_value'],
                         {'range':['12','15'],'unit':'m','about':True})
        self.assertEqual(normalize_value(fields['observed'],False)['normalized_value'],False)
        self.assertEqual(normalize_value(fields['items.frequency'],'近三年两次，前年未调查')['normalized_value'],'近三年两次，前年未调查')
        for code,raw in [('height',float('nan')),('condition','看起来有些损伤'),('observed','未核查'),
                         ('height',True),('height','0 8'),('height','工程量 2 米'),('height','<5～10')]:
            with self.subTest(code=code,raw=raw), self.assertRaises(ValueError):
                normalize_value(fields[code],raw)

    def test_equalities_respect_dimensions_and_qualifiers(self):
        from slopekg.library.quantities import equal,check_excerpt
        s = {f['code']:f for f in contract()['fields']}
        def quantity(code,raw,unit=''):
            return normalize_value(s[code],raw,unit)['normalized_value']
        a = quantity('slope_height_m','约28.00米')
        self.assertTrue(equal(a,quantity('slope_height_m','约2800','cm')))
        for text in ('28','最大约28','28以上','>28','28～30'):
            self.assertFalse(equal(a,quantity('slope_height_m',text)))
        self.assertEqual(quantity('cracks.items.width_mm','5-20','cm')['range'],['50','200'])
        self.assertEqual(quantity('slope_gradient','1∶0.8')['ratio'],['1','0.8'])
        self.assertEqual(quantity('stability.requirement','不小于1.150')['op'],'>=')
        self.assertEqual(quantity('stability.factor',1.235)['value'],'1.235')
        for code,raw,unit in [('slope_height_m','28m','cm'),('slope_gradient',23,''),('slope_gradient','1:0.8','°'),
                              ('construction_year','2026.5',''),('stability.factor','1.2','m'),
                              ('start_coordinate.y_or_latitude','91','°'),('slope_height_m','0.2km','°')]:
            with self.subTest(code=code,raw=raw), self.assertRaises(ValueError):
                quantity(code,raw,unit)
        with self.assertRaisesRegex(ValueError,'引句'):
            check_excerpt(s['slope_height_m'],'28',['高度128米'])
        check_excerpt(s['slope_height_m'],'28.0',['高度28米'])

    def test_page_text_and_source_units_do_not_relabel_numbers(self):
        from slopekg.library.recognition_cells import NativePage
        from slopekg.library.quantities import check_excerpt
        height = next(f for f in contract()['fields'] if f['code']=='slope_height_m')
        for text in ['高度 128 米','高度 28.9 米','高度 2.28 米']:
            self.assertFalse(NativePage(text).matches('28'))
        self.assertTrue(NativePage('列1\n28\n2').matches('28'))
        self.assertTrue(NativePage('上 边 坡\n高度为２８米').matches('高度为28米'))
        check_excerpt(height,'5 - 20',['坡高 5m-20m'],'m')
        with self.assertRaisesRegex(ValueError,'单位'):
            check_excerpt(height,'28',['高度28cm'],'m')

    def test_explicit_conditions_are_preserved_without_guessing_from_text(self):
        from slopekg.library.recognition_cells import check_scope
        def check(raw,code):
            scope={'scenario':{'raw':raw,'code':code,'status':'known'},'role':'computed'}
            check_scope('stability.factor',scope)
            return scope['scenario']['code']
        self.assertEqual(check('暴雨工况',''),'')
        self.assertEqual(check('天然','natural'),'natural')
        self.assertEqual(check('暴雨叠加地震','other'),'other')
        with self.assertRaisesRegex(ValueError,'工况'):
            check('暴雨','invalid_code')

    def test_conflicting_assignment_cannot_become_mapped_on_reapplication(self):
        compiled = compile_dictionary(dictionary())
        raw = {'field_code':'height','classification_candidates':[{'field_code':'height'},{'field_code':'condition'}]}
        for _ in range(2):
            raw.update(recognition_metadata(raw,compiled))
            self.assertEqual(raw['attribute_mapping_status'],'conflict')
            self.assertIsNone(raw['attribute_code'])
