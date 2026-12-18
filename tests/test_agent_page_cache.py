"""Offline archive round trips with an actual PDF and a synthetic completed delivery."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import fitz

from slopekg.core.storage import read_json
from slopekg.DSHscan.delivery import verified_run
from slopekg.DSHscan.gateway import dump
from slopekg.DSHscan.page_cache import archived_pdf, release
from slopekg.DSHscan.service import agent_artifact
from slopekg.library import slope_library as lib
from slopekg.library.source_catalog import register
from tests.support import workspace_paths
from tests.test_agent_library_intake import agent_fixture


class AgentPageCacheTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.paths = workspace_paths(Path(temp.name))
        self.paths.raw_dir.mkdir(parents=True)
        self.original = self.paths.raw_dir/'a.pdf'
        with fitz.open() as pdf:
            pdf.new_page(width=500,height=600).insert_text((24,36),'Site A height 12 m')
            pdf.save(self.original)
        run = agent_fixture(self.paths,self.original,[dict(id='a',type='slope',name='Site A')],
                            [('a','slope_height_m',12,'m','Site A height 12 m')])
        self.root = Path(run['run_directory'])
        self.work = self.root/'workspace'
        self.protocol = self.root/'control/protocol.json'
        doc_id = 'pdf_'+lib.file_hash(self.original)[:20]
        self.name = f'workspace/inputs/{doc_id}/p1.png'
        self.image = self.root/self.name
        self.image.parent.mkdir()
        with fitz.open(self.original) as pdf:
            pdf[0].get_pixmap(matrix=fitz.Matrix(2,2),alpha=False).save(self.image)
        self.content = self.image.read_bytes()
        for path in [self.root/'run.json',self.protocol,self.work/'manifest.json',
                     self.root/'control/tool_calls.jsonl',self.work/'outputs/objects.json',
                     self.work/'outputs/facts.jsonl',self.work/'outputs/coverage.json']:
            data = path.read_text(encoding='utf8').replace('"d1"',f'"{doc_id}"')
            path.write_text(data.replace('inputs/page.png',self.name[10:]),encoding='utf8')
        manifest = read_json(self.work/'manifest.json',{})
        manifest['documents'][0]['files'][0]['sha256'] = lib.file_hash(self.image)
        dump(self.work/'manifest.json',manifest)
        self.data = read_json(self.root/'run.json',{})
        self.doc = self.data['documents'][0]
        self.doc.update(register(self.paths.root,self.original))
        settings = dict(page_edge=1200)
        self.data.update(settings=settings,cache_cleanup=dict(status='complete'))
        dump(self.root/'run.json',self.data)
        dump(self.protocol,read_json(self.protocol,{}) | dict(settings=settings,page_cache='archived-pdf-v1',
            manifest_sha256=lib.file_hash(self.work/'manifest.json')))

    def archive(self):
        receipt = lib.ingest_saved(self.paths,dict(route='agent',run=self.data['run_id']))
        self.assertEqual(receipt['status'],'stored',receipt)
        self.assertFalse(self.image.exists(),receipt)
        self.assertTrue((self.work/'inputs/page.png').exists())

    def preview(self):
        target = agent_artifact(self.paths,self.name,self.data['run_id'])
        self.assertEqual(target.stat().st_size,len(self.content))
        with target.open('rb') as stream:
            self.assertEqual(stream.read(),self.content)
        self.assertFalse(self.image.exists())

    def test_moved_original_and_missing_other_input(self):
        self.archive()
        self.original.rename(self.original.with_name('moved.pdf'))
        self.preview()
        verified_run(self.paths,self.data)
        (self.work/'inputs/page.txt').unlink()
        with self.assertRaises(ValueError):
            verified_run(self.paths,self.data)

    def test_corrupt_or_missing_managed_pdf(self):
        self.archive()
        managed = archived_pdf(self.paths,self.doc)
        managed.write_bytes(b'corrupt')
        for _ in range(2):
            with self.assertRaises(ValueError):
                self.preview()
            with self.assertRaises(ValueError):
                verified_run(self.paths,self.data)
            managed.unlink(missing_ok=True)

    def test_missing_release_receipt_never_masks_loss(self):
        self.archive()
        (self.root/'control/released-pages.json').unlink()
        with self.assertRaises(ValueError):
            self.preview()
        with self.assertRaises(ValueError):
            verified_run(self.paths,self.data)

    def test_unmanaged_copy_keeps_render(self):
        lib.ingest(self.paths,self.data)
        with lib.database(self.paths) as db:
            db.execute('UPDATE sources SET managed=0')
            db.commit()
        with self.assertRaisesRegex(ValueError,'受管理'):
            release(self.paths,self.data)
        self.assertEqual(self.image.read_bytes(),self.content)

    def test_setting_mismatch_and_unrecorded_loss(self):
        with self.assertRaises(ValueError):
            release(self.paths,self.data)
        self.assertTrue(self.image.exists())
        self.image.rename(self.image.with_suffix('.bak'))
        with self.assertRaises(ValueError):
            verified_run(self.paths,self.data)
        self.image.with_suffix('.bak').rename(self.image)
        self.archive()
        self.data['settings']['page_edge'] = 1300
        with self.assertRaises(ValueError):
            verified_run(self.paths,self.data)

    def test_no_release_for_legacy_or_unreaped_or_wrong_render(self):
        lib.ingest(self.paths,self.data)
        release(self.paths,self.data | dict(cache_cleanup={'status':'pending'}))
        self.assertTrue(self.image.exists())
        protocol = read_json(self.protocol,{})
        dump(self.protocol,protocol | dict(page_cache='retain'))
        release(self.paths,self.data)
        self.assertTrue(self.image.exists())
        protocol['settings']['page_edge'] = 1300
        dump(self.protocol,protocol)
        self.data['settings']['page_edge'] = 1300
        with self.assertRaisesRegex(ValueError,'重绘'):
            release(self.paths,self.data)
        self.assertTrue(self.image.exists())
