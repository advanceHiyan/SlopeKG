"""Route-name compatibility and dispatch safety; never call a model."""
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest
from unittest.mock import patch

from slopekg.pipeline import DemoPipeline
from slopekg.recognition.recognition_routes import normalize_recognizer
from slopekg.server import SlopeKGHandler
from tests.support import workspace_paths


class RecognitionRouteNamesTests(unittest.TestCase):
    def test_old_identifiers_resolve_to_named_routes_without_reviving_deep(self):
        for value, expected in (('basic', 'basic'), ('legacy', 'basic'),
                                ('agent', 'agent'), ('document', 'document')):
            self.assertEqual(normalize_recognizer(value), expected)
        for value in ('knowledge', 'visual', 'multimodal', 'deep', 'semantic', '', None):
            with self.assertRaises(ValueError):
                normalize_recognizer(value)

    def test_dispatch_and_default_keep_their_original_implementations(self):
        with TemporaryDirectory() as directory:
            pipeline = DemoPipeline(workspace_paths(Path(directory)))
            with patch('slopekg.basic_scan.legacy_pipeline.LegacyPipeline.run', return_value={'marker': 'local'}) as basic:
                self.assertEqual(pipeline.run()['route']['id'], 'basic')
                self.assertEqual(pipeline.run(recognizer='legacy')['marker'], 'local')
                self.assertEqual(basic.call_count, 2)
            for route, module in [('agent','DSHscan.service'), ('document','document_scan.document_service')]:
                with patch(f'slopekg.{module}.run_{route}_recognition',return_value={}) as handler:
                    result = pipeline.run(recognizer=route, input_pdfs=['sample.pdf'], model_profile='test.json')
                    self.assertEqual(result['route']['id'],route)
                    handler.assert_called_once()
            for route in ('knowledge', 'visual', 'multimodal'):
                with self.subTest(route=route), self.assertRaises(ValueError):
                    pipeline.run(recognizer=route, resume_from='old-task')
            for key in ('visual_settings','knowledge_settings'):
                with self.assertRaises(ValueError):
                    SlopeKGHandler.pipeline_options(None, {key:{}})

    def test_model_routes_preserve_external_send_confirmation(self):
        with TemporaryDirectory() as directory:
            paths = workspace_paths(Path(directory))
            paths.raw_dir.mkdir(parents=True)
            (paths.raw_dir / 'sample.pdf').write_bytes(b'not opened by option validation')
            profiles = paths.root / 'config/models'
            profiles.mkdir(parents=True)
            (profiles / 'test.json').write_text(json.dumps({
                'name': 'test', 'model': 'fixture', 'supports_tools':True, 'base_url': 'https://fixture.invalid',
                'api_key_file': '.secrets/fake.txt', 'credential_endpoint': 'https://fixture.invalid'}), encoding='utf-8')
            with patch('slopekg.server.PATHS', paths):
                for value in ('document', 'agent'):
                    body = {'recognizer': value, 'input_pdfs': ['sample.pdf'], 'model_profile': 'test'}
                    options = SlopeKGHandler.pipeline_options(None, body)
                    self.assertTrue(options['prepare_only'])
                    self.assertEqual(normalize_recognizer(options['recognizer']), normalize_recognizer(value))
                    with self.assertRaises(ValueError):
                        SlopeKGHandler.pipeline_options(None, {**body, 'prepare_only': False})


if __name__ == '__main__':
    unittest.main()
