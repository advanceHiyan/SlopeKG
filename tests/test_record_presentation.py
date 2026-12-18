"""Record names and references in the deletion catalog and previews."""
import unittest

from slopekg.core.storage import read_json, write_json
from slopekg.library import deletion
from tests import test_deletion


class RecordPresentationTests(unittest.TestCase):
    setUp = test_deletion.DeletionTests.setUp
    run_data = test_deletion.DeletionTests.run_data
    remove = test_deletion.DeletionTests.remove

    def test_monitoring_catalog_and_delete_keep_the_previous_batch_available(self):
        root = self.paths.monitoring_dir
        first = {'batch_id': 'first', 'site': {'label': '第一处'}}
        latest = {'batch_id': 'latest', 'site': {'label': '北岭 B2'}, 'observations': 8,
                  'series': [{'file_name': '监测表.xlsx', 'first_time': '2026-11-01', 'last_time': '2026-11-30'}]}
        for batch in (first, latest):
            write_json(root / 'snapshots' / batch['batch_id'] / 'catalog.json', batch)
        write_json(root / 'catalog.json', latest)
        target = deletion.ref('monitoring', 'latest')
        item, = [r for r in deletion.catalog(self.paths)['items'] if r['target'] == target]
        self.assertEqual(item['label'], '北岭 B2')
        self.assertEqual(item['source_names'], ['监测表.xlsx'])
        self.assertEqual(item['period'], '2026-11-01 至 2026-11-30')
        self.assertIn('8 条观测', item['result_summary'])
        self.assertIn('/web/monitoring.html?', item['url'])
        self.remove(target)
        self.assertEqual(read_json(root / 'catalog.json'), first)
        self.assertFalse((root / 'snapshots/latest').exists())

    def test_inspection_blocker_shows_the_source_and_links_to_its_record(self):
        run = self.run_data()
        root = self.paths.inspection_history_dir / 'snapshots/batch'
        write_json(root / 'events.json', {'rows': []})
        write_json(root / 'catalog.json', {
            'batch_id': 'batch', 'events_file': 'snapshots/batch/events.json',
            'source': {'path': r'C:\source\巡查表.xlsx', 'run_id': run['run_id']},
            'start': '2026-11-01', 'end': '2026-11-02', 'count': 2,
        })
        task = deletion.ref('task', run['run_id'], 'agent')
        plan = deletion.preview(self.paths, task)
        self.assertFalse(plan['allowed'])
        blocker, = plan['blockers']
        self.assertEqual(blocker['label'], '巡查表.xlsx')
        self.assertEqual(blocker['context'], '2026-11-01 至 2026-11-02')
        self.assertIn('/web/inspection-history.html?', blocker['url'])
        self.remove(blocker['target'])
        self.assertTrue(deletion.preview(self.paths, task)['allowed'])
        self.assertTrue(self.pdf.is_file())


if __name__ == '__main__':
    unittest.main()
