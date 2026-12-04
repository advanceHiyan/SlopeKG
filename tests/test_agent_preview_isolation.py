"""The real check_outputs preview cannot write into its caller's source store."""
import hashlib
from pathlib import Path
import unittest
from unittest.mock import patch

from slopekg.source_catalog import catalog_path, register
from slopekg.standard_assessment.agent_preview import preview_submission
from tests import test_agent_assessment as fixtures
from tests import test_agent_assessment_preview as preview_fixtures


class AgentPreviewIsolationTests(unittest.TestCase):
    setUp = fixtures.AgentAssessmentTests.setUp
    persist = fixtures.AgentAssessmentTests.persist
    workspace = preview_fixtures.AgentPreviewTests.workspace

    def fingerprint(self):
        return {str(p.relative_to(self.paths.root)): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in self.paths.root.rglob('*') if p.is_file()}

    def test_real_preview_leaves_existing_catalog_and_source_files_unchanged(self):
        work = self.workspace()
        register(self.paths.root, self.pdf)
        before = self.fingerprint()
        actual_register = register
        seen_roots = []

        def guarded(root, source):
            root, source = Path(root).resolve(), Path(source).resolve()
            self.assertTrue(root.is_relative_to(work/'scratch'))
            self.assertTrue(source.is_relative_to(root))
            self.assertNotEqual(root, self.paths.root)
            seen_roots.append(root)
            return actual_register(root, source)

        with patch('slopekg.source_catalog.register', side_effect=guarded):
            result = preview_submission(self.paths, work)
        self.assertTrue(seen_roots)
        self.assertEqual(result['persisted_cases'], 0)
        self.assertEqual(result['cases'][0]['table17']['grade'], '危险性中等')
        self.assertEqual(before, self.fingerprint())
        self.assertFalse(list((work/'scratch').iterdir()))

    def test_preview_does_not_create_a_catalog_in_an_unregistered_project(self):
        work = self.workspace()
        self.assertFalse(catalog_path(self.paths.root).exists())
        preview_submission(self.paths, work)
        self.assertFalse(catalog_path(self.paths.root).exists())

    def test_failed_evaluation_also_removes_its_catalog_and_database(self):
        work = self.workspace()
        before = self.fingerprint()
        with patch('slopekg.standard_assessment.agent_preview.StandardAssessmentService.evaluate_assessment',
                   side_effect=ValueError('synthetic evaluation failure')):
            with self.assertRaisesRegex(ValueError, 'synthetic evaluation failure'):
                preview_submission(self.paths, work)
        self.assertEqual(before, self.fingerprint())
        self.assertFalse(list((work/'scratch').iterdir()))


if __name__ == '__main__':
    unittest.main()
