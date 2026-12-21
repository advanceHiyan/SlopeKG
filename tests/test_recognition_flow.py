"""Transport error diagnostics must not expose document contents."""
import json
from pathlib import Path
import unittest

from slopekg.models.model_client import CompatibleVisionClient, ModelProfile, ModelError


class JsonDiagnosticTests(unittest.TestCase):
    def test_completed_invalid_json_has_safe_shape_and_parser_diagnostics(self):
        profile=ModelProfile(name='offline',base_url='https://api.deepseek.com',
            credential_endpoint='https://api.deepseek.com',model='deepseek-flash',api_key_file='.secrets/unused.txt')
        for body in ['private-source {',[],None,'[]']:
            with self.subTest(body_type=type(body).__name__):
                result={'id':'receipt','usage':{'total_tokens':2},'choices':[
                    {'finish_reason':'stop','message':{'content':body}}]}
                client=CompatibleVisionClient(profile,Path('.'),transport=lambda payload:result)
                with self.assertRaises(ModelError) as caught:client.complete(system='test',prompt='test',images=[])
                receipt=caught.exception.receipt
                self.assertEqual(receipt['failure_kind'],'invalid_json_contract')
                self.assertEqual(receipt['response_diagnostic']['content_type'],type(body).__name__)
                self.assertNotIn('private-source',str(caught.exception)+json.dumps(receipt))
                self.assertEqual(receipt['requested_max_output_tokens'],393216)
                if body=='private-source {':
                    self.assertEqual(receipt['response_diagnostic']['json_error_position'],0)


if __name__=='__main__':unittest.main()
