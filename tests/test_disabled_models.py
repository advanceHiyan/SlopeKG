"""Inactive provider registrations must never become billable selections."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from slopekg.models.model_client import ModelProfile
from slopekg.recognition.recognition import profile_catalog, profile_path
from tests.support import workspace_paths


class DisabledModelTests(unittest.TestCase):
    def test_disabled_profile_is_rejected_before_pending_settings(self):
        with self.assertRaisesRegex(ValueError, '暂未启用'):
            ModelProfile('pending', 'http://example.invalid/v1', 'pending',
                         'http://example.invalid/v1', api_key_file='.secrets/missing.txt',
                         max_output_tokens=None, enabled=False)

    def test_catalog_omits_disabled_and_job_selection_rejects_it(self):
        with TemporaryDirectory() as folder:
            paths = workspace_paths(Path(folder))
            profiles = paths.root / 'config/models'
            profiles.mkdir(parents=True)
            current = dict(name='current', base_url='https://example.invalid/v1',
                           credential_endpoint='https://example.invalid/v1', model='fixture',
                           api_key_file='.secrets/fixture.txt', max_output_tokens=1000)
            (profiles / 'current.json').write_text(json.dumps(current), encoding='utf-8-sig')
            (profiles / 'pending.json').write_text(json.dumps({**current, 'enabled': False,
                'max_output_tokens': None}), encoding='utf-8')
            self.assertEqual([p['id'] for p in profile_catalog(paths)['profiles']], ['current'])
            self.assertEqual(profile_path(paths, 'current'), profiles / 'current.json')
            with self.assertRaisesRegex(ValueError, '暂未启用'):
                profile_path(paths, 'pending')
            with self.assertRaisesRegex(ValueError, '暂未启用'):
                ModelProfile.load(profiles / 'pending.json')

    def test_enabling_does_not_bypass_transport_or_output_validation(self):
        active = ModelProfile('x', 'https://example.invalid', 'm',
                              'https://example.invalid', api_key_file='.secrets/key.txt')
        with self.assertRaisesRegex(ValueError, 'HTTPS'):
            replace(active, base_url='http://example.invalid', credential_endpoint='http://example.invalid')
        with self.assertRaisesRegex(ValueError, 'output/timeout'):
            replace(active, max_output_tokens=None)
        with self.assertRaisesRegex(ValueError, 'boolean'):
            replace(active, enabled='false')


if __name__ == '__main__':
    unittest.main()
