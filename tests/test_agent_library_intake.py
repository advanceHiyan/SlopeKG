"""Agent intake tests use a generated PDF and the production delivery validator, offline."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import uuid

import fitz

from slopekg.DSHscan.gateway import dump
from slopekg.DSHscan.pipeline import validate_outputs
from slopekg.DSHscan.settings import VERSION
from slopekg.library import slope_attributes as attrs, slope_form, slope_library as lib
from slopekg.library.attribute_contract import recognition_contract
from tests.support import workspace_paths


def agent_fixture(paths, original, owners, cells, run_id='agent-test', *, figures=()):
    """Build a one-page synthetic model delivery. Run real validation before any library test."""
    from slopekg.DSHscan.delivery import verified_run
    folder = paths.output_dir / 'agent-recognition/runs' / run_id
    work = folder / 'workspace'
    out = work/'outputs'
    (work/'inputs').mkdir(parents=True, exist_ok=True)
    with fitz.open(original) as pdf:
        page = pdf[0]
        page.get_pixmap().save(work/'inputs/page.png')
        (work/'inputs/page.txt').write_text(page.get_text(), encoding='utf8')
    dictionary = recognition_contract(paths)
    meta = {k:dictionary[k] for k in ('version','dictionary_version','fingerprint','structure_hash')}
    dump(work/'attribute-contract.json',dictionary)
    digest = lib.file_hash(original)
    files = [dict(kind=kind,physical_page=1,path=path,sha256=lib.file_hash(work/path))
             for kind,path in [('source_page_image','inputs/page.png'),
                               ('native_text_auxiliary_not_ground_truth','inputs/page.txt')]]
    manifest = dict(workflow='recognition_to_library',attribute_contract=meta,
        attribute_contract_sha256=lib.file_hash(work/'attribute-contract.json'),
        documents=[dict(document_id='d1', original_source_sha256=digest,selected_physical_pages=[1],files=files)])
    dump(work/'manifest.json',manifest)
    objects = {o['id']:dict(parent_object='',relations=[],document_id='d1',
                            source={'physical_page':1,'locator':o['id']}) | o for o in owners}
    rows = [dict(id='f'+str(i), document_id='d1', object=site, parent_object=objects[site]['parent_object'],
                 field=code,field_code=code,scope='',scope_kind='unknown',item_key='',
                 stage='',time='',condition='',scenario='not_applicable',role='observed',
                 value=value,unit=unit,status='ok',uncertainty='',
                 evidence={'physical_page':1,'quote':quote,'locator':site})
            for i,(site,code,value,unit,quote) in enumerate(cells,1)]
    dump(out/'objects.json', {'objects':list(objects.values())})
    (out/'facts.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in rows), encoding='utf8')
    coverage = dict(document_id='d1',physical_page=1,status='complete',image_viewed=True,remaining=[])
    if not rows and not figures:
        coverage['no_facts_reason'] = '仅工点标题'
    dump(out/'coverage.json',{'pages':[coverage]})
    dump(out/'figures.json',{'figures':list(figures)})
    (out/'report.md').write_text('Synthetic test delivery',encoding='utf8')
    calls = [dict(tool='view_image',status='ok',args={'path':'inputs/page.png'})]
    selection = {'selected_pages':[1]}
    dump(folder/'control/protocol.json',dict(version=VERSION,manifest_sha256=lib.file_hash(work/'manifest.json'),
                                             selection={'d1':selection}))
    dump(folder/'control/sdk-completion.json',dict(schema_version=1, session_id=run_id, status='completed'))
    (folder/'control/tool_calls.jsonl').write_text(json.dumps(calls[0])+'\n',encoding='utf8')
    checked = validate_outputs(work, manifest, calls)
    assert not checked['errors'], checked['errors']
    doc = dict(id='d1',path=str(original),name=original.name,source_sha256=digest,selection=selection,
               objects=checked['objects'],facts=checked['facts'],archived_figures=checked['figures'])
    run = dict(recognizer='agent',version=VERSION,run_id=run_id,run_directory=str(folder),attribute_contract=meta,
               processing_status='completed',workflow=manifest['workflow'],documents=[doc],errors=[])
    dump(folder/'run.json',run)
    return verified_run(paths,run)


class AgentLibraryIntakeTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.paths = workspace_paths(Path(temp.name))
        self.paths.raw_dir.mkdir(parents=True)
        original = self.paths.raw_dir / 'two-sites.pdf'
        text = 'Site A height 12 m\nSite B height 28 m\nSite B route G347'
        with fitz.open() as pdf:
            pdf.new_page().insert_text((24, 36), text)
            pdf.save(original)
        owners = [dict(id='project',type='project',name='G999'),
                  dict(id='a',type='slope',name='G301 K1+020-K1+500 右岸',parent_object='project'),
                  dict(id='b',type='slope',name='第二处边坡',parent_object='project')]
        rows = [('a','slope_height_m',12,'m','Site A height 12 m'),
                ('b','slope_height_m',28,'m','Site B height 28 m'),
                ('b','route_code','G347','','Site B route G347')]
        self.run_data = agent_fixture(self.paths, original, owners, rows)
        self.doc, = self.run_data['documents']

    def test_verified_objects_and_citations_survive_review_and_adoption(self):
        receipt = lib.ingest(self.paths, self.run_data)
        self.assertEqual(receipt['status'], 'stored', receipt)
        self.assertEqual(lib.ingest(self.paths, self.run_data), receipt)
        snap = receipt['snapshots'][0]
        self.assertEqual(snap['recognized_slopes'], 2)
        with lib.database(self.paths) as db:
            record = db.execute('SELECT payload FROM snapshots WHERE id=?',(snap['id'],)).fetchone()
        self.assertEqual(json.loads(record[0])['agent_version'], VERSION)
        view = slope_form.handle(self.paths, dict(operation='preview', snapshot_id=snap['id']))
        groups = {g['name']:g for g in view['groups']}
        self.assertEqual(len(groups), 2)
        self.assertEqual(groups['第二处边坡']['route_code'], 'G347')
        first = groups['G301 K1+020-K1+500 右岸']
        self.assertEqual((first['route_code'],first['side'],first['location']), ('','',''))
        plan = []
        for g in groups.values():
            row, = g['rows']
            self.assertEqual(row['value'], '12 m' if g is first else '28 m')
            plan.append({'id':g['id'], 'accept':[row['id']]})
        result = slope_form.handle(self.paths, dict(operation='adopt', snapshot_id=snap['id'],
            version=view['version'], groups=plan, operation_id=str(uuid.uuid4()), confirmed=True, actor='tester'))
        self.assertEqual(len(result['slopes']), 2)
        for slope in result['slopes']:
            detail = lib.detail(self.paths, slope_id=slope['id'])
            a = slope['name']==first['name']
            self.assertEqual(detail['identity']['attributes'], {} if a else {'route_code':'G347'})
            source, = detail['sources']
            stored = source['snapshot']['object']
            self.assertEqual(stored['key'], 'a' if a else 'b')
            ref = stored['facts'][0]['evidence'][0]
            self.assertEqual(ref['quote'], 'Site A height 12 m' if a else 'Site B height 28 m')

    def test_retired_source_cannot_supply_evidence_or_disable_an_independent_manual_revision(self):
        snap, = lib.ingest(self.paths, self.run_data)['snapshots']
        sid = snap['id']
        self.assertTrue(lib.detail(self.paths, snapshot_id=sid)['document']['can_review'])
        view = slope_form.handle(self.paths, dict(operation='preview',snapshot_id=sid))
        plan = [dict(id=g['id'],accept=[g['rows'][0]['id']]) for g in view['groups']]
        result = slope_form.handle(self.paths, dict(operation='adopt',snapshot_id=sid,
            version=view['version'],groups=plan,operation_id=str(uuid.uuid4()),confirmed=True,actor='tester'))
        first, second = [s['id'] for s in result['slopes']]
        actor = dict(actor='tester',reason='人工复测',confirmed=True)
        original, = attrs.adopted_evidence(self.paths,first)
        def revise(slope_id, source, value):
            current = attrs.view(self.paths,slope_id)
            old, = current['adopted_records']
            return attrs.save_adopted(self.paths,dict(actor,slope_id=slope_id,version=current['version'],
                record_id=old['record_id'],record_revision=old['revision'],source=source,
                field_code='slope_height_m',raw_value=value,unit='m'))
        revise(second,dict(kind='manual',basis='独立测量记录'),32)
        with lib.database(self.paths) as db:
            db.execute("UPDATE snapshots SET payload=json_remove(payload,'$.agent_version') WHERE id=?",(sid,))
        detail = lib.detail(self.paths,snapshot_id=sid)
        self.assertFalse(detail['document']['can_review'])
        self.assertFalse(any(s['identity_ready'] for s in detail['sources']))
        self.assertTrue(lib.page_image(self.paths,self.doc['source_sha256'],1).startswith(b'\x89PNG'))
        with self.assertRaisesRegex(ValueError,'重新识别'):
            slope_form.handle(self.paths,dict(operation='preview',snapshot_id=sid))
        self.assertEqual(attrs.adopted_evidence(self.paths,first),[])
        with self.assertRaises(ValueError):
            revise(first,original['source'],original['value'])
        manual, = attrs.adopted_evidence(self.paths,second)
        self.assertEqual((manual['value'],manual['source_kind']),(32,'manual'))
        attrs.amend(self.paths,dict(actor,operation='release',slope_id=first,
                    binding_id=original['binding_id'],version=attrs.view(self.paths,first)['version']))
        self.assertEqual(lib.detail(self.paths,slope_id=first)['sources'],[])

    def test_wrong_or_unverified_owners_never_create_a_binding(self):
        for edit in ({'entity_id':'b'}, {'subject':'b'}, {'parent_subject':'b'}, {'object':'missing'},
                     {'object':'project'}, {'validation_status':'quarantined'}, {'document_id':'other'}):
            with self.subTest(edit=edit):
                run = deepcopy(self.run_data)
                run['documents'][0]['facts'][0].update(edit)
                receipt = lib.ingest(self.paths, run)
                self.assertEqual(receipt['status'], 'partial')
                self.assertEqual(receipt['snapshots'], [])
        self.assertEqual(lib.catalog(self.paths)['unassigned'], [])

    def test_old_protocol_failed_run_and_route_substitution_are_rejected_before_storage(self):
        for edit in ({'version':'agent-v2.0.0'}, {'attribute_contract':{}}, {'processing_status':'partial'},
                     {'errors':['failed validation']}):
            with self.subTest(edit=edit), self.assertRaises(ValueError):
                lib.ingest(self.paths, {**self.run_data, **edit})
        with self.assertRaises(ValueError):
            lib.ingest(self.paths, self.run_data, route='document')
        self.assertFalse(lib.database_path(self.paths).exists())

    def test_archive_only_document_has_no_invented_object(self):
        archive = agent_fixture(self.paths, Path(self.doc['path']), [], [], 'agent-archive',
                                figures=[dict(document_id='d1',page=1,bbox=[0,0,1,1])])
        snap, = lib.ingest(self.paths, archive)['snapshots']
        self.assertEqual((snap['objects'],snap['facts']), (0,0))
        data = lib.detail(self.paths, snapshot_id=snap['id'])
        self.assertEqual(data['sources'], [])
        self.assertTrue(lib.figure_image(self.paths,snap['id'],0).startswith(b'\x89PNG'))
