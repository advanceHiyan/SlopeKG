"""Immutable delivery tied to the exact original PDF, selected pages and SDK receipt."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from slopekg.DSHscan.gateway import dump
from slopekg.DSHscan.settings import VERSION
from slopekg.DSHscan.pipeline import sha
from slopekg.DSHscan.pipeline import validate_outputs
from slopekg.DSHscan.delivery import verified_run
from slopekg.library.slope_form import handle
from tests.support import write_form_contract
from tests.support import workspace_paths


def fixture(root, *, grouped=False, modes=False):
    import fitz
    paths = workspace_paths(root)
    paths.raw_dir.mkdir(parents=True)
    run_id = 'agent-review-test'
    folder = paths.output_dir / 'agent-recognition/runs' / run_id
    workspace = folder / 'workspace'
    (workspace / 'inputs').mkdir(parents=True)
    docs, entries, calls = [], [], []
    for name in ('a', 'b'):
        source = paths.raw_dir / (name+'.pdf')
        with fitz.open() as pdf:
            pdf.new_page().insert_text((30, 30), 'Synthetic slope 10 m')
            if grouped and name=='a':
                pdf[0].insert_text((30, 55), 'L1 33 deg\nL2 76 deg\nL1 + L2 section A-A F=1.24\nL1 + L2 section B-B F=1.05')
            if modes and name=='a':
                pdf[0].insert_text((30, 130), 'W1 Mode I: J1 + J2 toppling\nW1 Mode II: J2 + J3 rockfall\nSlope 14 m')
            pdf.save(source)
        image = workspace / 'inputs' / (name+'.png')
        image.write_bytes(b'synthetic page image')
        objects = [{'id': 'o'+name, 'document_id': name, 'name': name, 'type':'slope', 'parent_object': '', 'relations': [],
                    'source':{'physical_page':1,'locator':'title'}}]
        if grouped and name=='a':
            objects.extend(dict(objects[0],id='plane-'+k,name=k,type='plane',parent_object='oa') for k in ('L1','L2'))
        if modes and name=='a':
            objects.append(dict(objects[0], id='w',name='W1',type='body',parent_object='oa'))
            objects.extend(dict(objects[0],id=k,name=k,type='plane',parent_object='w') for k in ('J1','J2','J3'))
        docs.append({'id': name, 'name': source.name, 'path': str(source), 'source_sha256': sha(source),
            'selection': {'selected_pages': [1]}, 'objects': objects, 'facts': []})
        entries.append({'document_id': name, 'original_filename': source.name, 'original_source_sha256': sha(source),
            'selected_physical_pages': [1], 'files': [{'kind': 'source_page_image', 'physical_page': 1,
                'path': 'inputs/'+image.name, 'sha256': sha(image)}]})
        calls.append({'tool': 'view_image', 'status': 'ok', 'args': {'path': 'inputs/'+image.name}})
    facts = [{'id': 'f', 'document_id': 'a', 'object': 'oa', 'parent_object': '',
        'scope_kind':'unknown','scenario':'not_applicable','stage':'','field_code':'slope_height_m','item_key':'','scope':'','time':'','field': 'height', 'value': '10', 'unit': 'm', 'condition': '', 'role': 'observed',
        'evidence': {'physical_page': 1, 'quote': 'slope 10 m', 'locator': 'row 1'}, 'status': 'ok', 'uncertainty': ''}]
    if grouped:
        def add(key,quote,**changes):
            facts.append(dict(facts[0],id=key,evidence=dict(facts[0]['evidence'],quote=quote),**changes))
        for label,value in [('L1','33'),('L2','76')]:
            add(label,f'{label} {value} deg',field='dip',field_code='plane.dip_deg',item_key=label,scope=label,
                scope_kind='local',object='plane-'+label,parent_object='oa',unit='deg',value=value)
        for unit,value in [('A-A','1.24'),('B-B','1.05')]:
            add(unit,f'L1 + L2 section {unit} F={value}',field='F',field_code='stability.factor',
                item_key='L1 + L2',scope_kind='whole',scenario='',unit='1',value=value,role='computed',
                calculation_unit=unit,related_subjects=['plane-L2','plane-L1'])
    if modes:
        for mode, members, value in [('Mode I',['J1','J2'],'toppling'),('Mode II',['J2','J3'],'rockfall')]:
            quote = 'W1 '+mode+': '+' + '.join(members)+' '+value
            facts.append(dict(facts[0],id=value,field='failure',field_code='body.failure_mode',unit='',value=value,
                              role='judgement',object='w',parent_object='oa',scope='W1',scope_kind='local',item_key='W1',
                              mode=mode,related_subjects=members,evidence=dict(facts[0]['evidence'],quote=quote)))
        facts.append(dict(facts[0],id='height2',value=14,evidence=dict(facts[0]['evidence'],quote='Slope 14 m')))
    run = {'run_id': run_id, 'run_directory': str(folder), 'recognizer': 'agent',
        'workflow': 'recognition_to_library', 'processing_status': 'completed', 'documents': docs,
        'summary': {'facts': len(facts)}, 'errors': []}
    manifest = {'documents':entries,'workflow':'recognition_to_library'}
    write_form_contract(workspace,manifest)
    contract = json.loads((workspace/'attribute-contract.json').read_text(encoding='utf8'))
    manifest['attribute_contract'] = {k:contract[k] for k in ('version','dictionary_version','fingerprint','structure_hash')}
    run.update(version=VERSION,attribute_contract=manifest['attribute_contract'])
    dump(workspace / 'manifest.json', manifest)
    dump(folder/'control/protocol.json',{'version':VERSION,'manifest_sha256':sha(workspace/'manifest.json'),
                                        'selection':{d['id']:d['selection'] for d in docs}})
    dump(workspace / 'outputs/objects.json', {'objects': [o for d in docs for o in d['objects']]})
    dump(workspace / 'outputs/coverage.json', {'pages': [{'document_id': n, 'physical_page': 1, 'status': 'complete', 'remaining': [], 'no_facts_reason':'标题页' if n=='b' else ''} for n in ('a', 'b')]})
    dump(workspace / 'outputs/figures.json', {'figures': []})
    (workspace / 'outputs/facts.jsonl').write_text('\n'.join(json.dumps(f) for f in facts), encoding='utf-8')
    (workspace / 'outputs/report.md').write_text('Synthetic report', encoding='utf-8')
    dump(folder / 'control/sdk-completion.json', {'schema_version': 1, 'session_id': run_id, 'status': 'completed'})
    (folder / 'control/tool_calls.jsonl').write_text('\n'.join(json.dumps(c) for c in calls), encoding='utf-8')
    checked = validate_outputs(workspace,manifest,calls)
    assert not checked['errors'], checked['errors']
    for d in docs:
        for kind in ('objects','facts'):
            d[kind]=[o for o in checked[kind] if o['document_id']==d['id']]
    dump(folder/'run.json',run)
    return paths, folder, run


class GroupedDeliveryTests(unittest.TestCase):
    def test_two_modes_keep_distinct_combinations_and_citations_after_adoption(self):
        from slopekg.library.slope_attributes import view
        with TemporaryDirectory() as tmp:
            paths, _, run = fixture(Path(tmp),modes=True)
            request = dict(operation='preview',route='agent',run_id=run['run_id'],document_id='a')
            initial = handle(paths,request)
            group, = initial['groups']
            self.assertFalse(group['gaps'])
            modes = [r for r in group['rows'] if r['state']=='new']
            self.assertEqual({r['value'] for r in modes},{'toppling','rockfall'})
            height, = [r for r in group['rows'] if r['state']=='conflict']
            self.assertEqual(height['field_code'],'slope_height_m')
            saved = handle(paths,dict(request,operation='adopt',actor='test',operation_id='offline-mode-test',
                version=initial['version'],confirmed=True,groups=[{'id':group['id'],'accept':[r['id'] for r in modes]}]))
            records = view(paths,saved['slopes'][0]['id'])['adopted_records']
            self.assertEqual(len(records),2)
            self.assertEqual(len({r['subject_id'] for r in records}),1)
            members = {}
            for record in records:
                scope = record['fact_scope']
                members[scope['mode']] = set(scope['related_subjects'])
                ref, = record['source']['references']
                self.assertEqual(ref['physical_page'],1)
                self.assertIn(scope['mode']+':',ref['quote'])
                self.assertIn(record['raw_value'],ref['quote'])
            self.assertEqual(len(members['Mode I'] & members['Mode II']),1)
            self.assertEqual(len(members['Mode I'] | members['Mode II']),3)
            again, = handle(paths,request)['groups']
            self.assertEqual(sorted(r['state'] for r in again['rows']),['attached','attached','conflict'])

    def test_source_ids_to_dossier_and_repeat_after_partial_adoption(self):
        from slopekg.DSHscan.service import agent_payload
        from slopekg.library.slope_attributes import view
        with TemporaryDirectory() as tmp:
            paths, folder, run = fixture(Path(tmp),grouped=True)
            raw = agent_payload(paths,run_id=run['run_id'])['rows'][-1]['record']
            self.assertEqual(raw['related_names'],['L2','L1'])
            request = dict(operation='preview',route='agent',run_id=run['run_id'],document_id='a')
            initial = handle(paths,request)
            group, = initial['groups']
            self.assertFalse(group['gaps'])
            self.assertEqual(len(group['rows']),5)
            picked = [r['id'] for r in group['rows'] if r['value']!='1.05']
            saved = handle(paths,dict(request,operation='adopt',actor='test',operation_id='offline-calculation-test',
                version=initial['version'],confirmed=True,groups=[{'id':group['id'],'accept':picked}]))
            records = view(paths,saved['slopes'][0]['id'])['adopted_records']
            self.assertEqual(len(records),4)
            factor, = [r['fact_scope'] for r in records if r['field_code']=='stability.factor']
            self.assertEqual(factor['calculation_unit'],'A-A')
            self.assertEqual(factor['related_subjects'],sorted(r['subject_id'] for r in records if r['field_code']=='plane.dip_deg'))
            again, = handle(paths,request)['groups']
            self.assertEqual([(r['value'],r['state']) for r in again['rows'] if r['state']!='attached'],[('1.05','new')])
            self.assertEqual(json.loads((folder/'run.json').read_text('utf8')),run)


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.paths,self.root,self.run_data=fixture(Path(temp.name))
        self.preview={'operation':'preview','run_id':self.run_data['run_id'],'route':'agent'}

    def test_normal_preview_checks_and_archives_without_mutating_the_run(self):
        files=[self.root/'run.json',self.root/'workspace/outputs/facts.jsonl']
        before=[sha(f) for f in files]
        result=handle(self.paths,self.preview)
        self.assertEqual(len(result['documents']),2)
        self.assertEqual(sum(len(g['rows']) for g in result['groups']),1)
        self.assertEqual([sha(f) for f in files],before)
        self.assertEqual(result,handle(self.paths,self.preview))

    def test_explicit_original_scenario_is_compared_exactly_without_changing_frozen_values(self):
        path=self.root/'workspace/outputs/facts.jsonl'
        original=dict(json.loads(path.read_text(encoding='utf8')),scenario='other',condition='组合甲')
        path.write_text(json.dumps(original),encoding='utf8')
        frozen=self.run_data['documents'][0]['facts'][0]
        frozen.update(scenario='',original_scenario='other',condition='组合甲')
        before=frozen.copy()
        verified_run(self.paths,self.run_data)
        self.assertEqual(frozen,before)
        for changes in ({'original_scenario':'storm'}, {'scenario':'other'}, {'condition':'组合乙'},
                        {'value':'12'}, {'original_scenario':''}):
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError,'交付值与任务记录不一致'):
                frozen.update(before|changes)
                verified_run(self.paths,self.run_data)

    def test_incompatible_versions_cannot_reenter_via_run_or_an_archived_snapshot(self):
        from slopekg.library import slope_library
        with self.assertRaisesRegex(ValueError,'重新识别'):
            verified_run(self.paths,{**self.run_data,'version':'older'})
        result=handle(self.paths,self.preview)
        sid=result['documents'][0]['id']
        with slope_library.database(self.paths) as db:
            db.execute("UPDATE snapshots SET payload=json_remove(payload,'$.agent_version') WHERE id=?",(sid,))
        with self.assertRaisesRegex(ValueError,'重新识别'):
            handle(self.paths,dict(operation='preview',snapshot_id=sid))
        with self.assertRaisesRegex(ValueError,'重新识别'):
            handle(self.paths,self.preview)

    def test_missing_or_abnormal_terminal_receipt_blocks_delivery(self):
        for receipt in ({},{'status':'failed'},{'status':'completed','schema_version':1,'session_id':'other'}):
            dump(self.root/'control/sdk-completion.json',receipt)
            with self.assertRaisesRegex(ValueError,'凭据'):
                handle(self.paths,self.preview)

    def test_document_mismatch_or_fabricated_quote_never_offered(self):
        path=self.root/'workspace/outputs/facts.jsonl'
        old=json.loads(path.read_text())
        for change in ({'object':'ob'},{'evidence':dict(old['evidence'],document_id='b')},
                       {'evidence':dict(old['evidence'],quote='5 m')},
                       {'field_code':'missing'},{'item_key':'chapter'}, {'field_code':'@gap'}):
            path.write_text(json.dumps({**old,**change}),encoding='utf-8')
            with self.subTest(change=change),self.assertRaisesRegex(ValueError,'核验'):
                handle(self.paths,self.preview)
        path.write_text(json.dumps({**old,'value':'10.0'}),encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'不一致'):
            handle(self.paths,self.preview)

    def test_input_page_and_pdf_tampering(self):
        for path in (self.paths.raw_dir/'a.pdf',self.root/'workspace/inputs/a.png',
                     self.root/'workspace/manifest.json',self.root/'workspace/attribute-contract.json'):
            original=path.read_bytes()
            path.write_bytes(original+b' ')
            with self.subTest(path=path),self.assertRaises(ValueError):
                handle(self.paths,self.preview)
            path.write_bytes(original)

    def test_partial_cancelled_failed_and_incomplete_results_cannot_claim_completion(self):
        for status in ('partial','cancelled','failed','running','interrupted'):
            with self.subTest(status=status),self.assertRaises(ValueError):
                verified_run(self.paths,{**self.run_data,'processing_status':status})
        with self.assertRaisesRegex(ValueError,'凭据'):
            verified_run(self.paths,{**self.run_data,'usage':{'incomplete_requests':1}})
