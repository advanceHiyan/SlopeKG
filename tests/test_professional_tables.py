import unittest

from slopekg.assessment.professional_tables import catalog
from slopekg.library.attribute_contract import contract, normalize_value
from slopekg.library.quantities import check_excerpt


class AnnexTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fields = {f["code"]: f for f in contract()["fields"]}

    def test_catalog_matches_contract(self):
        nine, ten = catalog()
        self.assertEqual([len(nine["criteria"]), len(ten["criteria"])], [15, 13])
        for table in [nine, ten]:
            self.assertFalse(set(table["fields"]) - set(self.fields))
        field = self.fields["daily_rainfall_mm"]
        check_excerpt(field, "48", ["日降雨量48 mm/d"])
        with self.assertRaises(ValueError):
            normalize_value(field, "48 mm", "")
