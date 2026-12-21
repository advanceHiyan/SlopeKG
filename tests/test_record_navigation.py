"""Business page routing and stable historical result reads."""
from pathlib import Path
from urllib.parse import urlsplit, parse_qs
import unittest
from tests import test_deletion
from slopekg.library import deletion
from slopekg.debug.recognition_debug import debug_catalog, debug_records

class RecordNavigationTests(unittest.TestCase):
    setUp=test_deletion.DeletionTests.setUp
    run_data=test_deletion.DeletionTests.run_data

    def test_every_record_target_links_to_its_owning_page(self):
        expected={'source':'slope-library','slope':'slope-library','attribute':'slope-library',
                  'adopted':'slope-library',
                  'monitoring':'monitoring','inspection':'inspection-history'}
        for kind,page in expected.items():
            url=deletion.target_url(deletion.ref(kind,'含空格 / & id'))
            self.assertEqual(urlsplit(url).path,'/web/'+page+'.html')
            self.assertEqual(parse_qs(urlsplit(url).query)['record_id'],['含空格 / & id'])
        for route,page in {'agent':'pdf-ingestion','document':'document-recognition','knowledge':'pdf-ingestion','visual':'pdf-ingestion','basic':'basic-recognition'}.items():
            url=deletion.target_url(deletion.ref('task','t',route))
            self.assertEqual(urlsplit(url).path,'/web/'+page+'.html')
            self.assertEqual(parse_qs(urlsplit(url).query)['record_route'], [route])
            self.assertTrue((Path(__file__).resolve().parents[1]/'web'/(page+'.html')).is_file())

    def test_saved_task_id_reads_that_task_instead_of_latest(self):
        first=self.run_data('document-first',route='document')
        self.run_data('document-latest',route='document')
        result=debug_catalog(self.paths,'document',first['run_id'])
        self.assertEqual(result['run_id'],'document-first')
        self.assertEqual(result['documents'][0]['id'],'d1')
        rows=debug_records(self.paths,route='document',run_id=first['run_id'],document='d1',stage='facts')
        self.assertEqual(rows['run_id'],'document-first')
        self.assertEqual(rows['count'],1)

if __name__=='__main__':unittest.main()
