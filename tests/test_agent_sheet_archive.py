"""Original page routing, independent of station names, document order and model OCR."""
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import fitz

from slopekg.DSHscan.pipeline import AgentPipeline, dump, load, validate_outputs
from slopekg.DSHscan.service import agent_workspace, resume_inputs
from slopekg.DSHscan.delivery import verified_run
from slopekg.DSHscan.settings import AgentSettings
from slopekg.recognition.sheet_archive import plan_sheets
from tests.support import workspace_paths


def plot(pdf):
    page = pdf.new_page(width=900, height=600)
    page.draw_rect((35, 25, 865, 575))
    page.draw_line((35, 545), (865, 545))
    for x in range(45, 860, 60):
        page.draw_line((x, 545), (x, 575))
    # A slanting hatched layer, with one PDF path per pen stroke.
    strokes = page.new_shape()
    for i in range(1100):
        x = 120+i % 220*2
        y = 100+i//220*60
        strokes.draw_line((x, y), (x+.6, y+.8))
        strokes.finish(width=.4)
    strokes.commit()
    for i in range(8):
        page.draw_line((90, 220+i*28), (755, 80+i*28))
    return page


class SheetRouting(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.paths = workspace_paths(Path(tmp.name).resolve())
        self.paths.raw_dir.mkdir(parents=True)
        self.source = self.paths.raw_dir / 'arbitrary.pdf'
        self.config = self.paths.root / 'profile.json'
        dump(self.config, dict(name='fake', base_url='https://api.deepseek.com',
             credential_endpoint='https://api.deepseek.com', model='deepseek-flash',
             api_key_file='unused', max_output_tokens=393216))
        with fitz.open() as pdf:
            plot(pdf)
            plot(pdf).insert_text((160, 122), 'ID     layer     depth: 4.5 m')
            plot(pdf)
            pdf.set_toc([[1, 'K200+010 drawing', 1]])
            pdf.save(self.source)

    def test_vector_mixed_scan_and_vector_table_do_not_bypass_reading(self):
        with fitz.open(self.source) as pdf:
            page = plot(pdf)
            page.insert_image((70, 60, 800, 530), stream=pdf[1].get_pixmap().tobytes())
            page = plot(pdf)
            for x in range(100, 430, 60):
                page.draw_line((x, 50), (x, 350))
            for y in range(50, 351, 30):
                page.draw_line((100, y), (400, y))
            self.assertEqual(set(plan_sheets(pdf, [1, 2, 3, 4, 5])), {1, 3})
            self.assertEqual(plan_sheets(pdf, [3])[3]['bookmark'], '')
            self.assertEqual(plan_sheets(pdf, [1])[1]['caption'], '')
            with patch('slopekg.recognition.sheet_archive._framed_plot', side_effect=RuntimeError), \
                    self.assertLogs('slopekg.recognition.sheet_archive', 'WARNING'):
                self.assertEqual(plan_sheets(pdf, [1]), {})

    def test_mixed_manifest_preserves_physical_numbers_and_excludes_sheet_citations(self):
        run = AgentPipeline(self.paths, self.config).run([self.source], prepare_only=True)
        doc = run['documents'][0]
        self.assertEqual(doc['selection']['selected_pages'], [1, 2, 3])
        self.assertEqual(doc['selection']['archived_sheet_pages'], [1, 3])
        ws = Path(run['run_directory'])/'workspace'
        manifest = load(ws/'manifest.json')
        self.assertEqual(manifest['documents'][0]['selected_physical_pages'], [2])
        self.assertEqual([p.name for p in ws.rglob('*.png')], ['p2.png'])
        self.assertEqual([r['page'] for r in agent_workspace(self.paths, run_id=run['run_id'])['pages']], [1, 2, 3])
        run['processing_status'] = 'failed'
        self.assertEqual(resume_inputs(self.paths, run)[1][str(self.source)], [1, 2, 3])
        out = ws/'outputs'
        dump(out/'objects.json', {'objects': [{'id':'A','document_id':doc['id'],'name':'project','type':'project',
                                              'source':{'physical_page':2,'locator':'header'}}]})
        dump(out/'coverage.json', {'pages': [{'document_id':doc['id'], 'physical_page':2,
                                              'status':'complete','image_viewed':True}]})
        dump(out/'figures.json', {'figures': []})
        (out/'report.md').write_text('test')
        fact=dict(id='1',document_id=doc['id'],object='A',parent_object='',field='depth',
                  field_code='@source',scope='',time='',item_key='',scope_kind='unknown',scenario='',stage='',
                  value=4.5,unit='m',condition='',role='observed',status='ok',uncertainty='',
                  evidence=dict(physical_page=1,quote='depth: 4.5 m',locator='row'))
        (out/'facts.jsonl').write_text(json.dumps(fact))
        errors=validate_outputs(ws, manifest)['errors']
        self.assertTrue(any('Invalid evidence' in e for e in errors))
        self.assertTrue(any('not actually viewed' in e for e in errors))
        fact['evidence']['physical_page']=2
        (out/'facts.jsonl').write_text(json.dumps(fact))
        audited=[dict(tool='read_text', args={'path':'attribute-dictionary.txt'},status='ok'),
                 dict(tool='view_image', args={'path':manifest['documents'][0]['files'][0]['path']},status='ok',
                      full_page=True,image_sha256='page',time='2026-12-11T10:00:00Z')]
        self.assertTrue(validate_outputs(ws, manifest, audited)['errors'])
        dump(ws.parent/'control/exchanges/receipts.json',[dict(status='complete',number=1,
             image_hashes=['page'],finished_at='2026-12-11T10:00:01Z')])
        self.assertEqual(validate_outputs(ws, manifest, audited)['errors'], [])

    def test_archive_only_does_not_claim_a_model_read_and_can_be_reviewed(self):
        pages = {str(self.source):[3, 1]}
        with patch('slopekg.DSHscan.pipeline.AgentGateway', side_effect=AssertionError('model called')):
            run = AgentPipeline(self.paths, self.config).run([self.source],page_selections=pages)
        self.assertEqual(run['processing_status'], 'completed', run['errors'])
        self.assertEqual(run['summary']['calls'], 0)
        self.assertEqual(run['summary']['actual_image_pages'], 0)
        self.assertEqual([p['physical_page'] for p in run['coverage']['pages']], [1, 3])
        self.assertTrue(all(not p['image_viewed'] for p in run['coverage']['pages']))
        effective=verified_run(self.paths, run)
        self.assertEqual(effective['coverage'],run['coverage'])
        run['documents'][0]['selection']['selected_pages']=[1,2,3]
        with self.assertRaisesRegex(ValueError,'选页'):
            verified_run(self.paths,run)

    def test_explicit_page_keys_cannot_silently_expand_to_the_entire_pdf(self):
        agent = AgentPipeline(self.paths, self.config)
        run = agent.run([self.source], page_selections={self.source: [2]}, prepare_only=True)
        self.assertEqual(run['documents'][0]['selection']['selected_pages'], [2])
        for invalid in ({}, {self.source.with_name('other.pdf'): [2]}, {str(self.source): [2], self.source: [1]}):
            run = agent.run([self.source], page_selections=invalid, prepare_only=True)
            self.assertEqual(run['processing_status'], 'failed')
            self.assertFalse(list(Path(run['run_directory']).rglob('*.png')))

    def test_opt_out_and_text_mode(self):
        run = AgentPipeline(self.paths,self.config,settings=AgentSettings(archive_sheets=False)).run(
            [self.source], prepare_only=True)
        self.assertEqual(run['summary']['archived_sheet_pages'], 0)
        self.assertEqual(len(list(Path(run['run_directory']).rglob('*.png'))), 3)
        with self.assertRaises(ValueError):
            AgentSettings(archive_sheets='false')
        config=load(self.config)
        dump(self.config, dict(config, input_modalities=['text']))
        with patch('slopekg.models.settings.resolve') as resolve:
            resolve.return_value.identity.return_value={'model':'test-ocr'}
            run=AgentPipeline(self.paths,self.config).run([self.source],prepare_only=True)
        manifest=load(Path(run['run_directory'])/'workspace/manifest.json')
        self.assertEqual(manifest['reading_mode'],'ocr')
        self.assertEqual(manifest['documents'][0]['selected_physical_pages'],[2])
