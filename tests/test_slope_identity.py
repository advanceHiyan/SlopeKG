"""Master identity, staging and concurrency checks. No model requests."""
from concurrent.futures import ThreadPoolExecutor
from tests.support import bind_fixture
import unittest
from slopekg.library import slope_library as lib, slope_identity as identity
from tests import test_slope_library as lifecycle
from slopekg.DSHscan.gateway import dump


class SlopeIdentityTests(unittest.TestCase):
    setUp = lifecycle.SlopeLibraryTests.setUp
    run_data = lifecycle.SlopeLibraryTests.run_data
    def pending(self):
        return lib.catalog(self.paths)['unassigned'][0]

    def decide(self, item, **extra):
        return bind_fixture(self.paths, {'binding_id': item['id'], 'revision': item['revision'],
            'actor':'reviewer', 'reason':'original-page identity check', 'confirmed':True, **extra})

    def test_staging_does_not_create_master_and_renamed_rerun_stays_pending(self):
        run=self.run_data();lib.ingest(self.paths,run)
        self.assertEqual(lib.catalog(self.paths)['counts']['slopes'],0)
        result=self.decide(self.pending(),name='实际边坡')
        slope=result['slope']['id'];self.assertTrue(slope.startswith('slope-'))
        run['run_id']='later';run['documents'][0]['objects'][0]['name']='模型换了一个边坡名称'
        lib.ingest(self.paths,run)
        c=lib.catalog(self.paths)
        self.assertEqual(c['counts']['slopes'],1);self.assertEqual(c['counts']['unassigned'],1)
        self.assertEqual(c['slopes'][0]['id'],slope)

    def test_scoped_external_keys_and_old_key_aliases_are_unique(self):
        lib.ingest(self.paths,self.run_data());a=self.decide(self.pending(),name='一号边坡',identity={'namespace':'项目A','external_id':' A-01 '})
        aid=a['slope']['id']
        found=identity.preview(self.paths,namespace='项目a',external_id='a-01')
        self.assertEqual(found['slope_id'],aid)
        changed=identity.update(self.paths,{'slope_id':aid,'revision':1,'attributes':{'namespace':'项目A','external_id':'A-02'},
            'name':'新名称','actor':'reviewer','reason':'official renumbering','confirmed':True})
        self.assertEqual(changed['revision'],2)
        self.assertEqual(identity.preview(self.paths,namespace='项目A',external_id='A-01')['slope_id'],aid)
        lib.ingest(self.paths,self.run_data('second.pdf',run_id='r2'))
        item=self.pending()
        with self.assertRaises(identity.IdentityConflict):
            self.decide(item,name='另一个边坡',identity={'namespace':'项目A','external_id':'A-01'})
        self.assertEqual(len(lib.catalog(self.paths)['slopes']),1)
        b=self.decide(item,name='另一个边坡',identity={'namespace':'项目B','external_id':'A-01'})
        self.assertNotEqual(b['slope']['id'],aid)
        with self.assertRaises(identity.IdentityConflict):
            identity.update(self.paths,{'slope_id':aid,'revision':1,'attributes':{},'actor':'reviewer','reason':'stale','confirmed':True})

    def test_later_batch_links_same_master_without_overwriting_prior_values_or_dates(self):
        first=self.run_data();first['started_at']='2026-11-01T08:00:00Z';first['documents'][0]['document_date']='2025-01-01'
        lib.ingest(self.paths,first);a=self.decide(self.pending(),name='同一处边坡')
        second=self.run_data('second.pdf',run_id='r2');second['started_at']='2026-11-11T08:00:00Z';second['documents'][0]['document_date']='2026-10-01';second['documents'][0]['facts'][0]['value']=12
        lib.ingest(self.paths,second);item=self.pending();p=identity.preview(self.paths,binding_id=item['id'])
        self.assertEqual(p['candidates'][0]['slope_id'],a['slope']['id']);self.assertFalse(p['auto_linked'])
        result=self.decide(item,slope_id=a['slope']['id'],target_revision=1)
        snapshots=[s['snapshot'] for s in result['sources']]
        self.assertEqual({v['object']['facts'][0]['raw']['value'] for v in snapshots},{10,12})
        self.assertEqual({v['document_date'] for v in snapshots},{'2025-01-01','2026-10-01'})
        self.assertEqual(len(lib.catalog(self.paths)['slopes']),1)

    def test_mixed_worksite_title_requires_confirmation_and_links_only_the_same_station_range(self):
        from pathlib import Path
        import fitz
        run = self.run_data()
        doc = run['documents'][0]
        path = Path(doc['path'])
        doc['objects'][0]['name'] = 'G112 K8+100-K8+300右侧边坡（标题称左侧边坡）'
        with fitz.open(path) as pdf:
            for line in ('G112 K8+100～K8+300左侧', 'K8+100-K8+300右侧',
                         'K8+100-K8+310右侧', 'G345 K8+100-K8+300左侧', 'K8+100-K8+300左右侧'):
                pdf.new_page().insert_text((30,40), line, fontname='china-s')
            pdf.saveIncr()
        doc['source_sha256'] = lib.file_hash(path)
        lib.ingest(self.paths,run)
        item = self.pending()
        source = identity.preview(self.paths, binding_id=item['id'])['source']
        self.assertTrue(source['side_conflict'])
        self.assertNotIn('side',source['attributes'])
        self.assertEqual([(r['page'],r['side']) for r in source['side_evidence']], [(2,'左侧'),(3,'右侧')])
        with self.assertRaisesRegex(identity.IdentityConflict, '左右侧'):
            self.decide(item,name='新档案')
        self.assertEqual(lib.catalog(self.paths)['counts']['slopes'],0)

    def test_side_excerpts_exclude_other_ranges_and_ancillary_objects(self):
        def fact(quote, name='左右侧'):
            return dict(raw=dict(field=name, field_code='side' if name=='左右侧' else 'remarks'), evidence=[dict(physical_page=2, quote=quote)])
        obj = dict(facts=[fact('右侧'),fact('K9+100～K9+300 左侧'),fact('左右侧均有防护'),
                          fact('左侧防护栏','附属设施'),fact('G345 K8+100～K8+300 左侧')])
        attrs = identity.from_label('G112 K8+100～K8+300')
        self.assertEqual(identity._side_references(obj,attrs),{(2,'右侧','右侧')})
        obj['facts'].append(fact('K8+100～K8+300 左侧','工程范围'))
        self.assertEqual({r[1] for r in identity._side_references(obj,attrs)}, {'右侧'})
        obj['facts'].append(fact('K8+100～K8+300 左侧'))
        self.assertEqual({r[1] for r in identity._side_references(obj,attrs)}, {'左侧','右侧'})

    def test_side_conflict_requires_explicit_resolution_and_keeps_record(self):
        run=self.run_data();run['documents'][0]['objects'][0]['name']='G209 K1+000-K1+100 右侧边坡'
        lib.ingest(self.paths,run);slope=self.decide(self.pending(),name='右侧登记边坡',identity={'route_code':'G209','side':'右侧','start_station_m':1000,'end_station_m':1100})['slope']
        other=self.run_data('other.pdf');other['documents'][0]['objects'][0]['name']='G209 K1+000-K1+100 左侧边坡';lib.ingest(self.paths,other)
        item=self.pending();p=identity.preview(self.paths,binding_id=item['id'],slope_id=slope['id'])
        self.assertTrue(p['candidates'][0]['conflicts'])
        with self.assertRaises(identity.IdentityConflict):self.decide(item,slope_id=slope['id'],target_revision=1)
        d=self.decide(item,slope_id=slope['id'],target_revision=1,conflict_confirmed=True,conflict_reason='checked left/right transcription against original')
        self.assertTrue(next(s for s in d['sources'] if s['id']==item['id'])['history'][0]['conflict_reason'])

    def test_duplicate_creation_needs_distinction_and_source_release_keeps_evidence(self):
        lib.ingest(self.paths,self.run_data());a=self.decide(self.pending(),name='测试边坡')
        lib.ingest(self.paths,self.run_data('other.pdf'));item=self.pending()
        with self.assertRaises(identity.IdentityConflict):self.decide(item,name='测试边坡')
        result=self.decide(item,slope_id=a['slope']['id'],target_revision=1)
        binding=next(s for s in result['sources'] if s['id']==item['id'])
        released=self.decide(binding,release=True)
        self.assertIsNone(released['slope']);self.assertEqual(released['sources'][0]['snapshot']['id'],released['sources'][0]['snapshot_id'])
        self.assertEqual(released['sources'][0]['history'][0]['action'],'release_source_identity')

    def test_competing_confirmations_do_not_create_two_masters(self):
        lib.ingest(self.paths,self.run_data());item=self.pending()
        def confirm(_):
            try:return self.decide(item,name='同一处边坡')['slope']['id']
            except identity.IdentityConflict:return 'stale'
        with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(confirm,range(2)))
        self.assertEqual(results.count('stale'),1);self.assertEqual(len(lib.catalog(self.paths)['slopes']),1)

    def test_materialized_graph_never_registers_a_dossier(self):
        dump(self.paths.graph_json, {'nodes': [{'id': 'ghost', 'type': 'Slope', 'label': '图谱测试边坡',
                                               'props': {'slope_length_m': 102}}]})
        self.assertEqual(lib.catalog(self.paths)['slopes'], [])
        with self.assertRaises(KeyError):
            lib.detail(self.paths, slope_id='ghost')
        with self.assertRaises(KeyError):
            identity.update(self.paths, {'slope_id': 'ghost', 'revision': 0, 'attributes': {},
                'actor': 'reviewer', 'reason': 'no graph import', 'confirmed': True})
        self.assertFalse(lib.catalog(self.paths)['slopes'])

    def test_validation_rejects_partial_key_and_nonfinite_station(self):
        for attrs in ({'external_id':'A01'},{'start_station_m':float('nan'),'end_station_m':20},
                      {'start_station_m':30,'end_station_m':20},{'side':'左右侧'}):
            with self.subTest(attrs=attrs),self.assertRaises(ValueError):identity.validate_attributes(attrs)

    def test_name_only_change_keeps_confirmation_but_rejects_stale_edits(self):
        lib.ingest(self.paths,self.run_data())
        first=self.decide(self.pending(),name='原名',identity={'side':'左侧'})
        sid=first['slope']['id']
        edit={'slope_id':sid,'revision':1,'name':'新登记名称',
              'actor':'reviewer','reason':'更正名称','confirmed':True}
        changed=identity.update(self.paths,edit)
        self.assertEqual(changed['attributes'], {'side':'左侧'})
        self.assertEqual((changed['revision'],changed['scope_revision']),(2,1))
        self.assertTrue(identity.same_scope_since(changed,1))
        self.assertTrue(lib.detail(self.paths,slope_id=sid)['sources'][0]['identity_ready'])
        with self.assertRaises(identity.IdentityConflict):identity.update(self.paths,edit)

    def test_identity_scope_changes_require_and_allow_reconfirmation(self):
        lib.ingest(self.paths,self.run_data())
        first=self.decide(self.pending(),name='实际边坡',identity={'side':'左侧'})
        sid=first['slope']['id']
        self.assertTrue(first['sources'][0]['identity_ready'])
        edit={'slope_id':sid,'revision':1,'attributes':{'side':'右侧','start_station_m':100,'end_station_m':200},
              'actor':'reviewer','reason':'调整桩号及侧别','confirmed':True}
        changed=identity.update(self.paths,edit)
        self.assertFalse(identity.same_scope_since(changed,1))
        after=lib.detail(self.paths,slope_id=sid)
        self.assertFalse(after['sources'][0]['identity_ready'])
        self.assertTrue(after['sources'][0]['identity_issues'])
        with self.assertRaises(identity.IdentityConflict):self.decide(after['sources'][0],slope_id=sid,target_revision=1)
        confirmed=self.decide(after['sources'][0],slope_id=sid,target_revision=2)
        self.assertTrue(confirmed['sources'][0]['identity_ready'])

    def test_distinct_source_does_not_inherit_or_invalidate_old_override(self):
        run=self.run_data();doc=run['documents'][0]
        doc['objects'][0]['name']='G209 K1+000-K1+100 左侧边坡'
        lib.ingest(self.paths,run)
        first=self.decide(self.pending(),name='实际边坡',identity={'side':'右侧'},
            conflict_confirmed=True,conflict_reason='original left/right corrected')
        self.assertTrue(first['sources'][0]['identity_ready'])
        run['run_id']='rerun';doc['facts'].append({**doc['facts'][0],'id':'route','field':'route_code','field_code':'route_code','value':'G318'})
        lib.ingest(self.paths,run)
        self.assertTrue(lib.detail(self.paths,slope_id=first['slope']['id'])['sources'][0]['identity_ready'])
        other = self.pending()
        self.assertNotEqual(other['id'], first['sources'][0]['id'])
        self.assertTrue(identity.preview(self.paths, binding_id=other['id'])['source']['conflicts'])

    def test_new_identity_cannot_hide_conflicting_source_without_acknowledgement(self):
        run=self.run_data();run['documents'][0]['objects'][0]['name']='G209 K1+000-K1+100 左侧边坡'
        lib.ingest(self.paths,run)
        with self.assertRaises(identity.IdentityConflict):self.decide(self.pending(),name='新边坡',identity={'side':'右侧'})
        self.assertEqual(len(lib.catalog(self.paths)['slopes']),0)

    def test_http_identity_lookup_and_conflict_status(self):
        from urllib.parse import urlparse
        from slopekg.library.slope_library_http import route
        paths=self.paths
        class Handler:
            command='GET'
            body={}
            def read_json_body(self):return self.body
            def write_json(self,payload,status=200):self.result,self.status=payload,status
        lib.ingest(paths,self.run_data());item=self.pending();h=Handler()
        route(h,urlparse('/api/slope-library/identity?binding_id='+item['id']),paths)
        self.assertEqual(h.status,200);self.assertFalse(h.result['auto_linked'])
        created=self.decide(item,name='测试边坡')
        h.command='POST';h.body={'operation':'bind','binding_id':item['id'],'revision':0,'slope_id':created['slope']['id'],
            'target_revision':1,'actor':'reviewer','reason':'stale click','confirmed':True}
        route(h,urlparse('/api/slope-library'),paths)
        self.assertEqual(h.status,400)
        h.body={'operation':'ingest','route':'agent','run':'live'}
        route(h,urlparse('/api/slope-library'),paths)
        self.assertEqual(h.status,400)
        h.body={'operation':'update','slope_id':created['slope']['id'],'revision':0,
                'actor':'reviewer','reason':'stale click','confirmed':True}
        route(h,urlparse('/api/slope-library/identity'),paths)
        self.assertEqual(h.status,409);self.assertEqual(h.result['error_type'],'identity_conflict')

    def test_child_identity_and_route_ancestor_do_not_mix_old_stations_or_siblings(self):
        run=self.run_data();doc=run['documents'][0]
        doc['objects']=[
            {'id':'report','name':'G347 K100+000-K200+000 报告','type':'报告'},
            {'id':'hazard','name':'K101+010-K101+110（K001+010-K001+110）段崩塌','type':'灾害点','parent_object':'report'},
            {'id':'slope','name':'K101+010-K101+110段边坡','type':'边坡','parent_object':'hazard'},
            {'id':'other','name':'K102+010-K102+110 左侧边坡','type':'边坡','parent_object':'report'}]
        base=doc['facts'][0]
        doc['facts']=[dict(base,id='start',object='slope',field='起点',field_code='start_station',value='K101+010'),
                      dict(base,id='end',object='slope',field='止点',field_code='end_station',value='K101+110'),
                      dict(base,id='side',object='slope',field='位置及坡度',field_code='side',value='右侧'),
                      dict(base,id='old',object='hazard',field='旧桩号',field_code='@source',value='K001+010~K001+110')]
        saved=lib.ingest(self.paths,run)
        binding=next(b for b in lib.detail(self.paths,snapshot_id=saved['snapshots'][0]['id'])['sources'] if b['label']=='K101+010-K101+110段边坡')
        observed=identity.preview(self.paths,binding_id=binding['id'])['source']
        self.assertEqual(observed['attributes'],{'route_code':'G347','side':'右侧','start_station_m':101010.0,'end_station_m':101110.0,
                    'start_station_raw':'K101+010','end_station_raw':'K101+110'})
        self.assertEqual(observed['alternatives'],[])
        self.assertFalse(observed['conflicts'])
        doc['facts'].append(dict(base,id='conflict',object='slope',field='左右侧',field_code='side',value='左侧'))
        run['run_id']='rerun';second=lib.ingest(self.paths,run)
        self.assertEqual(identity.preview(self.paths,binding_id=binding['id'])['source'], observed)
        second_source = lib.detail(self.paths, snapshot_id=second['snapshots'][0]['id'])['sources']
        new_binding = next(b for b in second_source if b['label']==binding['label'])
        observed=identity.preview(self.paths,binding_id=new_binding['id'])['source']
        self.assertNotIn('side',observed['attributes'])
        self.assertTrue(observed['conflicts'])

    def test_codes_win_over_labels_and_unscoped_external_ids_are_only_hints(self):
        run=self.run_data()
        doc=run['documents'][0]
        raw=doc['facts'][0]
        def entry(code,value,label,**extras):
            return dict(raw,id=code,field_code=code,field=label,value=value,**extras)
        doc['facts']=[
            entry('slope_code','A-01','路线编号'),
            entry('route_code','G351','边坡编号'),
            entry('side','左侧','起点桩号'),
            entry('start_station','K20+200.50','终点桩号'),
            entry('end_station','K20+350','起点桩号'),
            entry('remarks','右侧','左右侧'),
            entry('@source','右侧','左右侧'),
            entry('@gap','G412','路线编号'),
            entry('','G401','路线编号', attribute_code='route_code', attribute_mapping_basis='supplied_code')]
        saved=lib.ingest(self.paths,run)
        source,=lib.detail(self.paths,snapshot_id=saved['snapshots'][0]['id'])['sources']
        observed=identity.preview(self.paths,binding_id=source['id'])['source']
        self.assertEqual(observed['attributes'],{'route_code':'G351','side':'左侧',
                                               'start_station_m':20200.5,'end_station_m':20350.0,
                    'start_station_raw':'K20+200.50','end_station_raw':'K20+350'})
        self.assertFalse(observed['conflicts'])
        self.assertEqual(observed['alternatives'][0]['value'],'A-01')
        self.assertIsNone(source['snapshot']['object']['facts'][-1]['attribute_code'])
        doc['facts'][0]['namespace']='第一养护中心'
        run['run_id']='another'
        second=lib.ingest(self.paths,run)
        other,=lib.detail(self.paths,snapshot_id=second['snapshots'][0]['id'])['sources']
        scoped=identity.preview(self.paths,binding_id=other['id'])['source']
        self.assertEqual(scoped['attributes'],{**observed['attributes'],'namespace':'第一养护中心','external_id':'A-01'})

    def test_same_station_does_not_override_a_scoped_external_id_conflict(self):
        attrs={'route_code':'G209','side':'左侧','start_station_m':1000,'end_station_m':1200,
               'namespace':'单元 A','external_id':'001'}
        target={**attrs,'namespace':'单元Ａ','external_id':'002'}
        matches,conflicts=identity.compare(attrs,target)
        self.assertIn('桩号范围一致',matches)
        self.assertIn('外部边坡编号不同',''.join(conflicts))
        matches,conflicts=identity.compare(attrs,{**attrs,'namespace':'单元 B'})
        self.assertFalse(any('编号一致' in m for m in matches))
        self.assertFalse(any('外部边坡编号不同' in c for c in conflicts))

    def test_added_hints_matching_manual_master_do_not_invalidate_prior_confirmation(self):
        match=identity.confirmation_matches
        self.assertTrue(match({}, {'route_code':'G347','start_station_m':123.0}, {'route_code':'g347','start_station_m':123}))
        self.assertFalse(match({}, {'side':'左侧'}, {'side':'右侧'}))
        self.assertFalse(match({'side':'左侧'}, {'side':'右侧'}, {'side':'右侧'}))
        self.assertFalse(match({'side':'左侧'}, {}, {'side':'左侧'}))
        self.assertFalse(match(None, {}, {}))
