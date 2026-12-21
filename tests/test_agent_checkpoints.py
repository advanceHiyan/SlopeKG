"""Host-side evidence gates for page-level continuation. No live SDK or provider."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from slopekg.DSHscan.gateway import dump
from slopekg.DSHscan.pipeline import validate_outputs, load, sha
from slopekg.DSHscan import checkpoints as cp
from slopekg.models.prompts import FormFeedback


class PageCheckpointTests(TestCase):
    def setUp(self):
        td=TemporaryDirectory()
        self.addCleanup(td.cleanup)
        root=Path(td.name)
        self.ws=root/'one'/'workspace'
        self.control=self.ws.parent/'control'
        self.dest=root/'two'/'workspace'
        self.manifest={'workflow':'recognition_to_library','documents':[{
            'document_id':'d','selected_physical_pages':[1,2,3],'original_source_sha256':'x',
            'files':[{'path':f'inputs/p{n}.png','physical_page':n,'kind':'source_page_image',
                      'sha256':str(n)} for n in (1,2,3)]}]}
        from tests.support import write_form_contract
        write_form_contract(self.ws,self.manifest)
        write_form_contract(self.dest,self.manifest)
        self.sig=cp.contract(self.manifest,'v',{'model':'m'},{},'system','task')
        self.calls=[{'tool':'view_image','args':{'path':f'inputs/p{n}.png'},'time':'2026-12-11T10:00:00Z',
                     'status':'ok','full_page':True,'image_sha256':str(n),'call_id':'id'+str(n),
                     'attachment_id':'att'+str(n),'call_seq':n} for n in (1,2,3)]
        self.receipts=[{'number':1,'status':'complete','image_hashes':['1','2','3'],
                        'finished_at':'2026-12-11T10:00:03Z'}]
        self.facts=[{'id':f'f{n}','object':'s','document_id':'d','parent_object':'','field':'height',
                     'field_code':'slope_height_m','item_key':'','time':'','scope':'','scope_kind':'unknown','scenario':'not_applicable','stage':'',
                     'unit':'m','condition':'','value':n,'status':'ok','role':'observed','uncertainty':'',
                     'evidence':{'physical_page':n,'locator':'table','quote':f'{n}m'}} for n in (1,2,3)]
        self.pages=[{'document_id':'d','physical_page':n,'status':'complete','image_viewed':True,
                     'remaining':[]} for n in (1,2,3)]
        self.write(self.ws)
        self.write(self.dest)
        self.protocol={'manifest_sha256':sha(self.ws/'manifest.json'),'checkpoint_contract':self.sig}
        dump(self.control/'protocol.json',self.protocol)

    def write(self, ws):
        dump(ws/'manifest.json',self.manifest)
        out=ws/'outputs'
        dump(out/'objects.json',{'objects':[{'id':'s','name':'slope','type':'slope','document_id':'d','parent_object':'',
                                             'source':{'physical_page':1}}]})
        dump(out/'figures.json',{'figures':[]})
        dump(out/'coverage.json',{'pages':self.pages})
        (out/'report.md').write_text('test',encoding='utf8')
        (out/'facts.jsonl').write_text(''.join(json.dumps(f)+'\n' for f in self.facts),encoding='utf8')

    def checkpoint(self):
        self.write(self.ws)
        (self.control/'tool_calls.jsonl').write_text(''.join(json.dumps(e)+'\n' for e in self.calls),encoding='utf8')
        dump(self.control/'exchanges/receipts.json',self.receipts)
        result=validate_outputs(self.ws,self.manifest,self.calls)
        return cp.verified_pages(self.ws,self.manifest,result,self.calls,save=True)[1]

    def resume(self):
        self.write(self.dest)
        inherited=cp.restore(self.ws.parent,self.dest,self.manifest,self.sig)
        if inherited:
            dump(self.dest.parent/'control/protocol.json',{**self.protocol,'inherited_sha256':cp.digest(inherited)})
        return inherited

    def test_only_extracted_delivered_pages_can_be_carried(self):
        self.pages[1].update(status='partial',remaining=['continue table'])
        self.calls[-1]['args']['left']=0
        record=self.checkpoint()
        self.assertEqual([r['physical_page'] for r in record['pages']],[1])
        self.assertEqual([r['call_id'] for r in record['release']],['id1'])
        self.assertEqual(len(self.resume()['unverified']),2)
        self.pages[1].update(status='complete',remaining=[])
        del self.calls[-1]['args']['left']
        self.write(self.dest)
        dump(self.dest.parent/'control/exchanges/receipts.json',self.receipts)
        checked=validate_outputs(self.dest,self.manifest,self.calls[1:])
        self.assertFalse(checked['errors'])
        self.assertEqual(checked['inherited_pages'],1)
        self.assertEqual(checked['actual_image_pages'],2)
        self.facts[0]['value']=47
        self.write(self.dest)
        changed=validate_outputs(self.dest,self.manifest,self.calls[1:])
        self.assertTrue(changed['errors'])
        self.assertEqual(changed['inherited_pages'],0)

    def test_calculation_checkpoint_depends_on_member_definition_not_unrelated_pages(self):
        checked=validate_outputs(self.ws,self.manifest,self.calls)
        for key,page in [('L1',1),('L2',2)]:
            checked['objects'].append(dict(id=key,document_id='d',name=key,type='plane',parent_object='s',
                                           source={'physical_page':page,'locator':'table'}))
        checked['facts'][2]['related_subjects']=['L1','L2']
        original,links=cp._index(self.manifest,checked)
        self.assertIn(('d',2),links['d',3])
        checked['objects'][-1]['name']='L3'
        changed,_=cp._index(self.manifest,checked)
        self.assertNotEqual(original['d',3],changed['d',3])
        self.assertEqual(original['d',1],changed['d',1])
        checked['coverage']['pages'][1]['remaining']=['核对成员']
        self.assertEqual(set(cp._consistent(*cp._index(self.manifest,checked))),{('d',1)})

    def test_cross_page_evidence_and_pending_relations_propagate(self):
        self.facts[0]['evidence']=[self.facts[0]['evidence'],self.facts[1]['evidence']]
        self.pages[1]['pending_relations']=['unresolved parent']
        self.facts[-1]['status']='unclear'
        self.assertEqual(self.checkpoint()['pages'],[])
        self.pages[1]['pending_relations']=[]
        self.assertEqual(len(self.checkpoint()['pages']),2)
        self.facts[1]['evidence']['quote']='changed'
        self.assertIsNone(self.resume())

    def test_field_guidance_reaches_only_the_offending_fact(self):
        self.facts[1]['item_key'] = 'not-a-repeat'
        self.write(self.ws)
        with patch.object(FormFeedback, 'ITEM_SCOPE', '逐条核对 {原文}'):
            checked = validate_outputs(self.ws, self.manifest, self.calls)
        matches = [e for e in checked['errors'] if '逐条核对 {原文}' in e]
        self.assertEqual(len(matches), 1)
        self.assertIn('f2', matches[0])
        self.assertEqual([f['id'] for f in checked['facts'] if matches[0] in f['validation_errors']], ['f2'])

    def test_invalid_typed_value_only_blocks_its_own_and_linked_pages(self):
        self.facts[-1].update(value=72)
        record = self.checkpoint()
        self.assertEqual([p['physical_page'] for p in record['pages']], [1,2])
        self.assertEqual([p['physical_page'] for p in self.resume()['pages']], [1,2])
        self.facts[-1]['evidence'] = [self.facts[1]['evidence'], self.facts[-1]['evidence']]
        record = self.checkpoint()
        self.assertEqual([p['physical_page'] for p in record['pages']], [1])
        self.facts[-1]['evidence'] = {'physical_page':4,'locator':'outside','quote':'72'}
        self.assertIsNone(self.checkpoint())

    def test_view_without_valid_receipt_or_extraction_cannot_certify(self):
        self.receipts[0]['truncated']=True
        self.assertEqual(self.checkpoint()['pages'],[])
        self.receipts[0]['truncated']=False
        self.receipts[0]['image_hashes']=['1','2']
        self.facts.pop(0)
        self.assertEqual([r['physical_page'] for r in self.checkpoint()['pages']],[2])
        self.assertIsNone(cp.restore(self.ws.parent,self.dest,self.manifest,'other-contract'))

    def test_final_delivery_requires_a_receipt_for_each_whole_page(self):
        self.receipts[0]['image_hashes']=['1','2']
        self.checkpoint()
        checked=validate_outputs(self.ws,self.manifest,self.calls)
        self.assertEqual(checked['actual_image_pages'],2)
        self.assertTrue(any('not actually viewed' in e for e in checked['errors']))
        self.receipts[0]['image_hashes'].append('3')
        self.checkpoint()
        self.assertFalse(validate_outputs(self.ws,self.manifest,self.calls)['errors'])

    def test_explicit_object_links_depend_on_unfinished_target_page_only(self):
        for link in ({'parent_object':'b'}, {'relations':[{'target':'b','type':'related'}]}):
            with self.subTest(link=link):
                self.pages[1]['pending_relations']=['verify heading on page two']
                for n, item in enumerate(self.facts):
                    item['object']='abc'[n]
                    item['parent_object']=link.get('parent_object','') if n==0 else ''
                self.facts[0]['scope_kind']='local' if 'parent_object' in link else 'unknown'
                self.write(self.ws)
                objects=[{'id':k,'name':k,'type':'slope','document_id':'d','source':{'physical_page':i}}
                         for i,k in enumerate('abc',1)]
                if 'parent_object' in link:
                    objects[0]['type']='section'
                objects[0].update(link)
                dump(self.ws/'outputs/objects.json',{'objects':objects})
                dump(self.control/'exchanges/receipts.json',self.receipts)
                checked=validate_outputs(self.ws,self.manifest,self.calls)
                record=cp.verified_pages(self.ws,self.manifest,checked,self.calls,save=True)[1]
                self.assertEqual([p['physical_page'] for p in record['pages']],[3])

    def test_tampering_and_missing_checkpoint_fail_closed(self):
        self.assertIsNone(self.resume())
        record=self.checkpoint()
        record['pages'][0]['receipt']=500
        dump(self.control/'reading-checkpoint.json',record)
        self.assertIsNone(self.resume())

    def test_resume_rechecks_provider_receipts_including_truncation(self):
        self.checkpoint()
        dump(self.control/'exchanges/receipts.json',[{**self.receipts[0],'truncated':True}])
        self.assertIsNone(self.resume())

    def test_unmodified_delivery_keeps_its_verified_coverage(self):
        self.checkpoint()
        self.assertEqual(len(self.resume()['pages']),3)
        self.assertFalse(validate_outputs(self.dest,self.manifest,[])['errors'])

    def test_contract_includes_source_settings_prompt_and_model(self):
        variants=[({**self.manifest,'reading_mode':'ocr'},'v',{'model':'m'},{},'system','task'),
                  (self.manifest,'next',{'model':'m'},{},'system','task'),
                  (self.manifest,'v',{'model':'other'},{},'system','task'),
                  (self.manifest,'v',{'model':'m'},{'page_edge':3300},'system','task'),
                  (self.manifest,'v',{'model':'m'},{},'other','task')]
        for variant in variants:
            self.assertNotEqual(self.sig,cp.contract(*variant))

    def test_ocr_receipts_are_distinct_from_full_image_reads(self):
        for row in self.pages:
            row.update(image_viewed=False,reading_mode='ocr')
        self.manifest['reading_mode']='ocr'
        self.write(self.ws)
        self.protocol['manifest_sha256']=sha(self.ws/'manifest.json')
        dump(self.control/'protocol.json',self.protocol)
        for call in self.calls:
            call.update(tool='read_page',reading_mode='ocr')
        dump(self.control/'exchanges/ocr-receipts.json',[{'status':'complete','image_sha256':'2',
            'number':1,'finished_at':'2026-12-11T09:59:59Z'}])
        record=self.checkpoint()
        self.assertEqual([p['physical_page'] for p in record['pages']],[2])
        self.assertEqual(record['release'],[])

    def test_progress_tails_only_complete_lines_and_deduplicates_pages(self):
        progress=cp.Progress(self.control,self.manifest)
        report={}
        audit=self.control/'tool_calls.jsonl'
        line=json.dumps(self.calls[0])+'\n'
        audit.write_text(line+line+json.dumps(self.calls[1]),encoding='utf8')
        progress.update(report,None)
        self.assertEqual(report['read_pages'],1)
        with audit.open('a',encoding='utf8') as stream:
            stream.write('\n')
        progress.update(report,None)
        self.assertEqual(report['read_pages'],2)
        self.assertEqual(report['checkpoint_pages'],0)

    def test_pipeline_prepares_only_remaining_pages_for_a_verified_resume(self):
        import fitz
        from slopekg.DSHscan.pipeline import AgentPipeline
        from tests.support import workspace_paths
        from tests.test_agent_recognition import profile
        root=self.ws.parent.parent/'project'
        paths=workspace_paths(root)
        config=root/'model.json'
        dump(config,profile().__dict__)
        pdf=root/'one.pdf'
        with fitz.open() as doc:
            for n in range(1,4):
                doc.new_page().insert_text((60,60),f'{n}m')
            doc.save(pdf)
        pipeline=AgentPipeline(paths,config)
        original=pipeline.run([pdf],prepare_only=True)
        run=Path(original['run_directory'])
        ws=run/'workspace'
        control=run/'control'
        manifest=load(ws/'manifest.json')
        source=manifest['documents'][0]
        d=source['document_id']
        for row in self.pages+self.facts:
            row['document_id']=d
        self.pages[-1].update(status='partial',remaining=['continued row on next page'])
        out=ws/'outputs'
        dump(out/'objects.json',{'objects':[{'id':'s','name':'slope','type':'slope','document_id':d,
            'source':{'physical_page':1,'locator':'slope heading'},'parent_object':''}]})
        dump(out/'figures.json',{'figures':[]})
        dump(out/'coverage.json',{'pages':self.pages})
        (out/'facts.jsonl').write_text(''.join(json.dumps(f)+'\n' for f in self.facts),encoding='utf8')
        for call,file in zip(self.calls,[f for f in source['files'] if f['kind']=='source_page_image']):
            call['args']['path']=file['path']
        self.calls.insert(0,{'tool':'read_text','args':{'path':'attribute-dictionary.txt'},'status':'ok'})
        dump(control/'exchanges/receipts.json',self.receipts)
        (control/'tool_calls.jsonl').write_text(''.join(json.dumps(a)+'\n' for a in self.calls),encoding='utf8')
        checked=validate_outputs(ws,manifest,self.calls)
        record=cp.verified_pages(ws,manifest,checked,self.calls,save=True)[1]
        self.assertEqual(len(record['pages']),2)
        original['processing_status']='partial'
        dump(run/'run.json',original)
        dump(paths.output_dir/'agent-recognition/run.json',original)
        resumed=pipeline.run([pdf],prepare_only=True,resume_from=original['run_id'])
        self.assertEqual(resumed['processing_status'],'prepared',resumed.get('errors'))
        next_root=Path(resumed['run_directory'])
        plan=load(next_root/'workspace/resume-plan.json')
        self.assertEqual(plan['verified_pages'],{d:[1,2]})
        self.assertEqual([x['physical_page'] for x in plan['review_required']],[3])
        self.assertEqual(load(run/'run.json')['processing_status'],'partial')

    def test_changed_object_and_added_facts_require_fresh_reading(self):
        self.checkpoint()
        self.facts.append({**self.facts[0],'id':'extra'})
        self.assertEqual([x['physical_page'] for x in self.resume()['pages']],[2,3])
        dump(self.dest/'outputs/objects.json',{'objects':[{'id':'s','name':'changed','document_id':'d'}]})
        self.assertIsNone(cp.restore(self.ws.parent,self.dest,self.manifest,self.sig))
