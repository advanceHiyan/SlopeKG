"""No business files required. Guard against score inflation in offline pairing."""
import unittest

from slopekg.library.recognition_cells import NativePage
from tests.compare_agent_open import checks, locations, same_part, same_site, same_value


class OfflinePairingTests(unittest.TestCase):
    def test_ranges_units_operators_and_boolean_are_not_interchangeable(self):
        ref = dict(raw_value='约5-10cm', field_code='plane.length_m', unit='cm',
                   normalized_value={'unit': 'cm', 'range': ['5', '10'], 'about': True})
        self.assertTrue(same_value(ref, dict(value='约0.05-0.10', unit='m')))
        for value in ('5-10cm', '约5cm', '约5-10m', '约5-10°', '约10cm'):
            self.assertFalse(same_value(ref, dict(value=value)))
        self.assertFalse(same_value(dict(value=True, raw_value='是'), dict(value=1)))

    def test_do_not_share_an_owner_between_adjacent_sections_or_their_identical_joint_ids(self):
        self.assertTrue(same_site('K100+020-K100+210左侧', 'K100+020~+210左侧边坡'))
        self.assertFalse(same_site('K100+020-K100+210右侧', 'K100+020~+210左侧边坡'))
        self.assertFalse(same_site('K100+020-K100+210左侧', 'K100+210~+250左侧边坡'))
        e = dict(object='小里程侧L1', field_code='plane.direction_deg', check='plane')
        for wrong in ('小里程侧L10', '大里程侧L1', '小里程侧组合交线L1-L2'):
            self.assertFalse(same_part(e, {'anchor': wrong}))

    def test_evidence_from_another_page_cannot_supply_value_or_conflicting_scenario(self):
        e = dict(object='W5', doc='survey', page=3, field_code='stability.factor', check='stability',
                 stage='current', role='computed', scenario='天然', raw_value='1.22',
                 unit='1', normalized_value={'unit': '1', 'value': '1.22'}, site='K1+025-K1+100右侧')
        doc = {'objects': [{'id': 'body', 'parent_object': 's', 'name': 'W5', 'type': 'body'},
                           {'id': 's', 'name': e['site'], 'type': 'slope'}],
               'facts': [dict(object='body', document_id='survey', value=1.22, unit='1', role='computed',
                              status='ok', stage='current', condition='天然', scenario='saturated',
                              attribute_mapping_status='mapped', validation_status='valid',
                              evidence=[dict(physical_page=3, quote='天然'), dict(physical_page=4, quote='1.22')])]}
        f, = locations(doc)
        pages = {('survey', 3): NativePage('天然'), ('survey', 4): NativePage('1.22')}
        self.assertEqual(checks(e, f, pages), ['工况未对齐', '同页引句不含目标数值或量纲'])
        f['scenario'] = 'natural'
        self.assertEqual(checks({**e, 'also_pages': [4]}, f, pages), [])
