"""Read-time classification must not rewrite an archived prediction."""
import unittest

from slopekg.DSHscan.gateway import dump
from slopekg.library import slope_attributes as attrs, slope_library as lib
from tests import test_slope_library as fixture
from tests.test_attribute_contract import dictionary


class LibraryFieldLabelTests(unittest.TestCase):
    setUp = fixture.SlopeLibraryTests.setUp
    run_data = fixture.SlopeLibraryTests.run_data
    confirm_first = fixture.SlopeLibraryTests.confirm_first

    def test_unqualified_child_labels_are_not_object_codes(self):
        source = dictionary()
        source['sections'][0]['fields'].append({
            'code': 'cracks', 'label_zh': '裂缝', 'data_type': 'array<object>',
            'item_fields': [{'code': 'length_m', 'label_zh': '长度'},
                            {'code': 'width_mm', 'label_zh': '宽度'}]})
        dump(self.paths.attribute_dictionary_file, source)
        run = self.run_data()
        doc = run['documents'][0]
        entries = [('长度', ''), ('宽度', ''), ('类别', ''), ('长度', 'cracks.length_m'),
                   ('裂缝 / 宽度', ''), ('items.kind', ''), ('坡高', '')]
        doc['facts'] = [dict(doc['facts'][0], id=str(i), field=field, field_code=code)
                        for i, (field, code) in enumerate(entries)]
        lib.ingest(self.paths, run)
        slope = self.confirm_first()['id']

        def snapshot():
            with lib.database(self.paths) as db:
                return db.execute('SELECT payload FROM records').fetchone()[0]

        original = snapshot()
        facts = lib.detail(self.paths, slope_id=slope)['sources'][0]['snapshot']['object']['facts']
        view = attrs.view(self.paths, slope)
        self.assertEqual([f['attribute_code'] for f in facts], [None]*3 + ['cracks.length_m'] + [None]*3)
        self.assertEqual([f['field_label'] for f in facts[:3]], ['长度', '宽度', '类别'])
        self.assertEqual([f['attribute_mapping_status'] for f in facts], ['invalid']*3 + ['mapped'] + ['invalid']*3)
        self.assertNotIn('candidates', view)
        self.assertEqual(view['records'], [])
        self.assertEqual(facts[0]['raw'], doc['facts'][0])
        self.assertEqual(snapshot(), original)
