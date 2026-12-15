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


def fixture(root):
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
            pdf.save(source)
        image = workspace / 'inputs' / (name+'.png')
        image.write_bytes(b'synthetic page image')
        objects = [{'id': 'o'+name, 'document_id': name, 'name': name, 'type':'slope', 'parent_object': '', 'relations': [],
                    'source':{'physical_page':1,'locator':'title'}}]
        docs.append({'id': name, 'name': source.name, 'path': str(source), 'source_sha256': sha(source),
            'selection': {'selected_pages': [1]}, 'objects': objects, 'facts': []})
        entries.append({'document_id': name, 'original_filename': source.name, 'original_source_sha256': sha(source),
            'selected_physical_pages': [1], 'files': [{'kind': 'source_page_image', 'physical_page': 1,
                'path': 'inputs/'+image.name, 'sha256': sha(image)}]})
        calls.append({'tool': 'view_image', 'status': 'ok', 'args': {'path': 'inputs/'+image.name}})
    facts = [{'id': 'f', 'document_id': 'a', 'object': 'oa', 'parent_object': '',
        'scope_kind':'unknown','scenario':'not_applicable','stage':'','field_code':'slope_height_m','item_key':'','scope':'','time':'','field': 'height', 'value': '10', 'unit': 'm', 'condition': '', 'role': 'observed',
        'evidence': {'physical_page': 1, 'quote': 'slope 10 m', 'locator': 'row 1'}, 'status': 'ok', 'uncertainty': ''}]
    run = {'run_id': run_id, 'run_directory': str(folder), 'recognizer': 'agent',
        'workflow': 'recognition_to_library', 'processing_status': 'completed', 'documents': docs,
        'summary': {'facts': 1}, 'errors': []}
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
