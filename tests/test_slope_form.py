"""Exercise real form transactions and PDF evidence with synthetic local data."""
from concurrent.futures import ThreadPoolExecutor
import copy
import unittest
from unittest.mock import patch
import uuid

import fitz

from slopekg.library import slope_attributes as attrs, slope_form as form, slope_library as lib
from slopekg.library import slope_identity as identity
from tests import test_slope_library as fixtures


SITE = 'G313 K10+000-K10+120右侧'
NEXT = 'G313 K15+000-K15+070左侧'


def fact(code, value, unit='', **kwargs):
    return {'field_code':code,'value':value,'unit':unit,'field':code,'role':'observed','scope':'',
            'condition':'','time':'','item_key':'','status':'ok',**kwargs}


def assign(case, preview, sid, index=0):
    """Represent the reviewer's explicit assignment of an individual source site."""
    gid = preview['groups'][index]['id']
    choice = {**case.scope.get('targets',{}), gid:{'slope_id':sid,'reason':'核实原件和工点归属'}}
    return case.show(**{**case.scope,'targets':choice})


def position():
    return [fact('route_code','G313'),fact('side','右侧',quote='right side'),
            fact('start_station','K10+000'),fact('end_station','K10+120')]


class FormTests(unittest.TestCase):
    setUp = fixtures.SlopeLibraryTests.setUp

    def make(self, filename='source', sites=None):
        sites = sites or {SITE:[fact('slope_height_m','约28','m',quote='about 28 m')]}
        path = self.paths.raw_dir / (filename+'.pdf')
        d = {'id':filename, 'name':path.name, 'path':str(path), 'selection':{'selected_pages':[1,2]},
             'objects':[], 'facts':[]}
        text = {1:[],2:[]}
        for i,(label,rows) in enumerate(sites.items()):
            oid = f'{filename}_slope{i}'
            d['objects'].append({'id':oid, 'type':'slope','name':label,'document_id':filename})
            linked = {}
            for original in rows:
                r = copy.deepcopy(original)
                child = r.pop('child','')
                if child:
                    r.setdefault('scope_kind','local')
                if child and child not in linked:
                    key = oid+'_'+child
                    linked[child]=key
                    d['objects'].append({'id':key,'type':r.pop('kind','body'),'name':child,
                                         'parent_object':oid,'document_id':filename})
                page = r.pop('page',1)
                quote = r.pop('quote',str(r['value'])+' '+r['unit']).strip()
                text[page].append(r.pop('printed',quote))
                r.setdefault('evidence',[{'physical_page':page,'quote':quote,'locator':'table'}])
                r.update(id='f'+str(len(d['facts'])), object=linked.get(child,oid),
                         parent_object=oid if child else '',document_id=filename)
                d['facts'].append(r)
        with fitz.open() as pdf:
            for page in text.values():
                p=pdf.new_page()
                p.insert_text((30,40),'Synthetic test file | '+filename+'\n'+'\n'.join(page))
            pdf.save(path)
        d['source_sha256'] = lib.file_hash(path)
        return d

    def save(self,*docs,run_id=None):
        # Deliberately malformed observations exercise the form below the
        # smart recognition gateway. They are not an AI validation receipt.
        run = {'recognizer':'document','run_id':run_id or str(uuid.uuid4()),
               'documents':list(docs),'processing_status':'completed'}
        return lib.ingest(self.paths,run)

    def show(self,*docs,**params):
        if docs:
            saved = self.save(*docs)
            self.assertEqual(saved['status'],'stored',saved)
            params = {**params,'run_id':saved['run_id'],'route':'document'}
        self.scope = params
        return form.handle(self.paths,{'operation':'preview',**params})

    def body(self,view,selected=None):
        if selected is None:
            selected = [{'id':g['id'],'accept':[r['id'] for r in g['rows'] if r['state'] in ('new','same')]}
                        for g in view['groups'] if not g['problem']]
            selected = [s for s in selected if s['accept']]
        return {'operation':'adopt','confirmed':True,'version':view['version'],'actor':'记录员',
                'operation_id':str(uuid.uuid4()),**self.scope,'groups':selected}

    def commit(self,view,selected=None):
        return form.handle(self.paths,self.body(view,selected))

    def test_unscoped_judgments_keep_topics_without_splitting_real_alternatives(self):
        def judgment(title, value):
            return fact('stability.conclusion',value,item_key=title,topic=title,role='judgement')
        page = self.make(sites={SITE:[
            judgment('structural features','weak interface'),
            judgment('whole slope','stable'),
            judgment('whole slope','unstable'),
            judgment('surface weathering','local rockfall')]})
        group, = self.show(page)['groups']
        self.assertEqual(sorted(r['state'] for r in group['rows']),['conflict','new','new'])
        self.assertEqual(sorted(c['value'] for row in group['rows'] for c in row['choices']),
                         ['stable','unstable'])

    def start(self):
        view=self.show(self.make())
        return self.commit(view)['slopes'][0]['id']

    def test_preview_does_not_adopt_and_repeated_submit_and_reopen_are_idempotent(self):
        view=self.show(self.make(sites={SITE:position()+[fact('slope_height_m','约28','m',quote='about 28 m')]}))
        self.assertFalse(lib.catalog(self.paths)['slopes'])
        self.assertEqual(view['groups'][0]['rows'][0]['value'],'约28 m')
        body=self.body(view)
        first=form.handle(self.paths,body)
        self.assertEqual(form.handle(self.paths,body),first)
        self.assertEqual(len(lib.catalog(self.paths)['slopes']),1)
        s=first['slopes'][0]['id']
        self.assertEqual(attrs.view(self.paths,s)['identity_values']['side'],'右侧')
        self.assertEqual(attrs.view(self.paths,s)['identity_values']['end_station'],'K10+120')
        again=self.show(**self.scope)
        self.assertEqual(again['groups'][0]['rows'][0]['state'],'attached')
        with self.assertRaises(ValueError):
            form.handle(self.paths,{**body,'actor':'另一个人'})
        with self.assertRaises(ValueError):
            form.handle(self.paths,{**body,'operation_id':'other'})
        self.assertEqual(len(attrs.adopted_evidence(self.paths,s)),1)

    def test_second_source_identical_changed_new_kept_and_invalidated_assessment(self):
        s=self.start()
        original,=attrs.adopted_evidence(self.paths,s)
        view=self.show(self.make('two',{SITE:[fact('slope_height_m','约2800','cm',quote='about 2800 cm'),
                                             fact('slope_length_m',120,'m',page=2)]}))
        self.assertFalse(view['groups'][0]['slope_id'])
        view=assign(self,view,s)
        group,=view['groups']
        self.assertEqual(group['slope_id'],s)
        self.assertEqual([r['state'] for r in group['rows']],['same','new'])
        self.assertEqual(group['rows'][0]['old_source'][0]['page'],1)
        receipt=self.commit(view)['slopes'][0]
        self.assertEqual((receipt['added'],receipt['supported'],receipt['replaced']),(1,1,0))
        self.assertEqual(attrs.validate_frozen(self.paths,original),[])
        rows=attrs.view(self.paths,s)['adopted_records']
        old=next(r for r in rows if r['field_code']=='slope_height_m')
        self.assertEqual(old['raw_value'],'约28')
        self.assertEqual(len(old['supporting_sources']),1)
        self.assertEqual(old['supporting_sources'][0]['document'],'two.pdf')
        self.assertEqual(len(attrs.adopted_evidence(self.paths,s)),2)
        view=self.show(self.make('three',{SITE:[fact('slope_height_m','28','m',page=2)]}))
        view=assign(self,view,s)
        group,=view['groups']
        changed,kept=group['rows']
        self.assertEqual((changed['state'],kept['state']),('conflict','kept'))
        self.assertEqual(len(changed['old_source']),2)
        self.assertFalse(self.body(view)['groups'])
        self.commit(view,[{'id':group['id'],'accept':[changed['id']]}])
        self.assertTrue(attrs.validate_frozen(self.paths,original))
        rows=attrs.view(self.paths,s)['adopted_records']
        new=next(r for r in rows if r['field_code']=='slope_height_m')
        self.assertEqual(len(rows),2)
        self.assertEqual((old['record_id'],new['source']['document']),(new['record_id'],'three.pdf'))
        self.assertEqual(new['source']['physical_page'],2)
        self.assertEqual(new['changes'][0]['changes']['raw_value'],{'before':'约28','after':'28'})
        self.assertNotIn('supporting_sources',new)
        self.assertEqual(new['changes'][0]['changes']['source']['before']['document'],'source.pdf')
        self.assertTrue(all(not r['issues'] for r in rows))

    def test_explicit_join_combines_exact_citations_and_can_be_undone(self):
        d1=self.make('a')
        d2=self.make('b',{SITE:[fact('slope_height_m','约28.000','m',quote='28.000 m',page=2)]})
        separate=self.show(d1,d2)
        a,b=separate['groups']
        self.assertEqual([len(g['rows']) for g in (a,b)],[1,1])
        scope=self.scope.copy()
        self.assertIn('@source:'+a['id'], {o['id'] for o in b['targets']})
        view=assign(self,separate,'@source:'+a['id'],1)
        self.assertEqual(self.show(**scope),separate)
        view=assign(self,separate,'@source:'+a['id'],1)
        self.assertEqual(len(view['groups']),1)
        self.assertEqual(len(view['groups'][0]['rows'][0]['source']),2)
        s=self.commit(view)['slopes'][0]['id']
        self.assertEqual(len(lib.catalog(self.paths)['slopes']),1)
        row,=attrs.view(self.paths,s)['records']
        self.assertEqual(row['supporting_sources'][0]['physical_page'],2)
        self.assertNotEqual(row['supporting_sources'][0]['source_record_id'],row['source']['source_record_id'])
        self.assertEqual(len(attrs.adopted_evidence(self.paths,s)),1)
        viewed=self.show(**scope,document_id='b')
        self.assertEqual([d['name'] for d in viewed['documents']],['b.pdf'])

    def test_one_pdf_two_sites_share_position_but_remain_independent(self):
        rows={SITE+' 甲':position()+[fact('slope_height_m',12,'m')],SITE+' 乙':position()+[fact('slope_length_m',22,'m')]}
        preview=self.show(self.make('sites',rows))
        a,b=preview['groups']
        for g in (a,b):
            self.assertFalse(g['problem'])
            self.assertEqual([o['id'] for o in g['targets']],['@new'])
        scope=self.scope.copy()
        with self.assertRaises(attrs.AttributeConflict):
            assign(self,preview,'@source:'+a['id'],1)
        self.assertEqual(len(self.commit(self.show(**scope))['slopes']),2)

    def test_same_pdf_cannot_assign_two_distinct_sites_to_one_dossier(self):
        slope=self.start()
        rows={SITE+' 甲':[fact('slope_length_m',12,'m')],SITE+' 乙':[fact('slope_length_m',22,'m')],
              NEXT:[fact('slope_height_m',18,'m')]}
        view=self.show(self.make('sites',rows))
        self.assertTrue(all(not g['slope_id'] for g in view['groups']))
        choices={g['id']:{'slope_id':slope,'reason':'同一档案'} for g in view['groups'][:2]}
        both=self.show(**self.scope,targets=choices)
        self.assertEqual(sum(bool(g['problem']) for g in both['groups']),2)
        self.assertEqual(len(self.body(both)['groups']),1)
        choices[view['groups'][1]['id']]={'slope_id':'@new','reason':'第二工点位于相邻位置'}
        updated=self.show(**{**self.scope,'targets':choices})
        self.assertFalse(any(g['problem'] for g in updated['groups']))
        self.assertEqual(len({r['id'] for r in self.commit(updated)['slopes']}),3)

    def test_old_value_among_new_choices_only_adds_support(self):
        slope=self.start()
        rows=[fact('slope_height_m','约28','m',quote='about 28 m'),
              fact('slope_height_m','约29','m',quote='about 29 m')]
        view=assign(self,self.show(self.make('choices',{SITE:rows})),slope)
        group,=view['groups']
        row,=group['rows']
        self.assertEqual(row['state'],'conflict')
        same,other=sorted(row['choices'],key=lambda c:c['value'])
        self.assertTrue(same['same'])
        self.assertFalse(other['same'])
        saved,=self.commit(view,[{'id':group['id'],'accept':[same['id']]}])['slopes']
        self.assertEqual((saved['id'],saved['supported'],saved['replaced']),(slope,1,0))

    def test_same_condition_and_decimal_spelling_keep_both_quotes_but_conflicting_values_compete(self):
        rows = [fact('stability.factor',v,'1',role='computed',item_key='A',condition=c,
                     scenario='other',condition_key='现状工况',symbol='Fs',quote=str(v))
                for v,c in [(1.3,'现在工况'),('1.30','现状工况')]]
        row, = self.show(self.make('spelling',{SITE:rows}))['groups'][0]['rows']
        self.assertEqual(row['state'],'new')
        self.assertCountEqual([ref['quote'] for ref in row['source']],['1.3','1.30'])
        rows.append(dict(rows[0],value=1.4,quote='1.4'))
        row, = self.show(self.make('different',{SITE:rows}))['groups'][0]['rows']
        self.assertEqual(row['state'],'conflict')
        self.assertEqual(len(row['choices']),2)

    def test_dimensions_do_not_merge_equal_values_or_hide_conflicting_readings(self):
        rows=[fact('facility_dimensions',val,'m',child='F1',kind='facility',item_key='F1',
                   field=label,parameter_kind=dimension,scope='F1',quote=str(val)+' m')
              for label,dimension,val in [('全长','长度',10),('顶宽','顶宽',1),('高','高度',1),
                                           ('底宽','底宽',2),('埋深','埋深',0.5)]]
        view=self.show(self.make('sizes',{SITE:rows}))
        self.assertEqual([r['state'] for r in view['groups'][0]['rows']],['new']*5)
        saved=self.commit(view)['slopes'][0]
        current=attrs.view(self.paths,saved['id'])['adopted_records']
        self.assertCountEqual([r['fact_scope']['parameter_kind'] for r in current],
                              ['长度','顶宽','高度','底宽','埋深'])
        self.assertEqual(len({r['subject_id'] for r in current}),1)
        for label,dimension in (('高度','高度'),('长度','长度'),('底部宽度','底宽')):
            other=dict(rows[0],field=label,parameter_kind=dimension,value=4,quote='4 m')
            result=self.show(self.make('dup'+str(len(label))+str(uuid.uuid4())[:4],{NEXT:rows+[other]}))
            conflict,=[r for r in result['groups'][0]['rows'] if r['state']=='conflict']
            self.assertEqual(len(conflict['choices']),2)

    def test_conflicting_local_judgement_and_back_analysis_do_not_hide_independent_evidence(self):
        rows=[
            fact('stability.conclusion','overall result',role='judgement',item_key='summary',
                 scope_kind='whole',condition='natural',scenario='natural',uncertainty='see section'),
            fact('stability.conclusion','section result',role='judgement',item_key='S3',child='S3',
                 kind='section',condition='natural',scenario='natural',status='conflict',uncertainty='section discrepancy'),
            fact('material.friction_angle',18,'°',role='computed',child='A',kind='material',
                 item_key='A',parameter_kind='calculation',quote='18',uncertainty='separate inversion column'),
            fact('material.friction_angle',180,'°',role='computed',child='A',kind='material',
                 item_key='A',parameter_kind='inversion',quote='180',status='conflict',uncertainty='suspect print')]
        view=self.show(self.make('independent',{SITE:rows}))
        group,=view['groups']
        self.assertEqual([r['state'] for r in group['rows']],['new','new'])
        self.assertEqual(len(group['gaps']),2)
        saved=self.commit(view)['slopes'][0]
        self.assertCountEqual([r['raw_value'] for r in attrs.view(self.paths,saved['id'])['adopted_records']],
                              ['overall result',18])

    def test_material_thickness_competes_only_within_same_layer(self):
        rows=[fact('material.layer_thickness_m',val,'m',child='rock1',kind='material',
                   item_key='rock1',scope=part) for val,part in [(2,'上层'),(4,'下层')]]
        view=self.show(self.make('layers',{SITE:rows}))
        self.assertEqual([r['state'] for r in view['groups'][0]['rows']],['new','new'])
        saved=self.commit(view)['slopes'][0]
        current=attrs.view(self.paths,saved['id'])['adopted_records']
        self.assertEqual(len({r['subject_id'] for r in current}),1)
        rows.append(dict(rows[1],scope='下 层',value=5))
        result=self.show(self.make('layers2',{NEXT:rows}))
        self.assertCountEqual([r['state'] for r in result['groups'][0]['rows']],['new','conflict'])

    def test_local_owner_retains_each_declared_part_even_if_values_are_equal(self):
        for index,(code,unit,kind,axis,places,values) in enumerate([
                ('facility_dimensions','m','facility','底宽',('进口','出口'),('0.50','0.8')),
                ('facility_dimensions','m','facility','底宽',('进口','出口'),('0.50','0.5')),
                ('material.cohesion','kPa','material','黏聚力',('上层','下层'),(30,20))]):
            with self.subTest(field=code,values=values):
                parts=[fact(code,v,unit,child='M',kind=kind,item_key='M',scope=part,parameter_kind=axis,
                            condition='天然工况',scenario='natural',quote=f'area {i} value {v} {unit}')
                       for i,(part,v) in enumerate(zip(places,values))]
                view=self.show(self.make(f'parts{index}',{f'Location {index}':parts}))
                group,=view['groups']
                self.assertEqual([r['state'] for r in group['rows']],['new','new'])
                self.assertCountEqual([r['part'] for r in group['rows']],['M · '+p for p in places])
                saved=self.commit(view)['slopes'][0]
                self.assertEqual(saved['added'],2)
                records=attrs.view(self.paths,saved['id'])['adopted_records']
                self.assertEqual(len({r['subject_id'] for r in records}),1)
                self.assertEqual(len({r['position_key'] for r in records}),2)
                self.assertEqual({r['fact_scope']['subject']['part_raw']:r['raw_value'] for r in records},
                                 dict(zip(places,values)))
                self.assertEqual([r['state'] for r in self.show(**self.scope)['groups'][0]['rows']],
                                 ['attached','attached'])
                changed=dict(parts[0],value=11,quote=f'changed 11 {unit}')
                again=self.show(self.make(f'changed{index}',{f'New {index}':parts+[changed]}))
                self.assertCountEqual([r['state'] for r in again['groups'][0]['rows']],['conflict','new'])

    def test_load_code_unifies_wording_and_explicit_qualifications_split_conditions(self):
        def item(value, text, code='natural', **kw):
            return fact('stability.factor',value,'1',role='computed',item_key='A',condition=text,
                        child='section A',kind='section',method='Bishop',symbol='Fs',
                        scenario=code,quote=f'Fs {value}',**kw)
        rows=[item('1.02','天然工况'),item('1.20','天然工况下'),
              item('1.1','暴雨持续24h','storm',condition_key='24h'),
              item('1.1','暴雨持续72h','storm',condition_key='72h')]
        view=self.show(self.make('qualified',{SITE:rows}))
        group,=view['groups']
        conflict,=[r for r in group['rows'] if r['state']=='conflict']
        self.assertCountEqual([c['value'] for c in conflict['choices']],['1.02','1.20'])
        self.assertCountEqual([r['scenario'] for r in group['rows'] if r['state']=='new'],
                              ['暴雨持续24h','暴雨持续72h'])
        saved=self.commit(view)['slopes'][0]
        self.assertEqual(saved['added'],2)
        self.assertCountEqual([r['fact_scope']['scenario']['key'] for r in attrs.adopted_evidence(self.paths,saved['id'])],
                              ['24h','72h'])
        self.assertCountEqual([r['state'] for r in self.show(**self.scope)['groups'][0]['rows']],
                              ['attached','attached','conflict'])

    def test_symbol_and_duration_change_meaning_even_in_the_same_scenario(self):
        rows=[fact('stability.factor',val,'1',role='computed',item_key='one',
                   condition=condition, scenario='storm',condition_key=duration,symbol=symbol)
              for val,condition,duration,symbol in [('1.09','storm','','Fs'),('1.19','storm','','K'),
                                                    ('1.07','storm 24h','24h','Fs')]]
        view=self.show(self.make('storm',{SITE:rows}))
        self.assertEqual([r['state'] for r in view['groups'][0]['rows']],['new']*3)
        result=self.commit(view)
        self.assertEqual(len(attrs.adopted_evidence(self.paths,result['slopes'][0]['id'])),3)
        self.assertEqual(lib.catalog(self.paths)['snapshots'][0]['adopted_fields'],3)

    def test_scope_children_and_multiple_values(self):
        rows=[fact('body.height_m',8,'m',child='W1',item_key='W1'),
              fact('body.height_m',10,'m',child='W2',item_key='W2'),
              fact('slope_height_m',24,'m'),fact('slope_height_m',26,'m'),
              fact('stability.factor','1.18','1',child='W1',item_key='W1',role='computed',
                   scenario='natural',condition='natural',symbol='Fs'),
              fact('stability.factor','1.05','1',child='W1',item_key='W1',role='computed',
                   scenario='saturated',condition='saturated',symbol='Fs'),
              fact('stability.requirement','1.15','1',child='W1',item_key='W1',role='requirement',
                   scenario='natural',condition='natural',symbol='Fst')]
        view=self.show(self.make('survey',{SITE:rows}))
        g,=view['groups']
        self.assertEqual(len(g['rows']),6,g['gaps'])
        conflict,=[r for r in g['rows'] if r['state']=='conflict']
        a,b=conflict['choices']
        with self.assertRaises(ValueError):
            self.commit(view,[{'id':g['id'],'accept':[a['id'],b['id']]}])
        self.assertEqual(lib.catalog(self.paths)['slopes'],[])
        body=self.body(view)
        body['groups'][0]['accept'].append(b['id'])
        s=form.handle(self.paths,body)['slopes'][0]['id']
        entries=attrs.adopted_evidence(self.paths,s)
        self.assertEqual([v['value'] for v in entries if v['field_code']=='slope_height_m'],[26])
        self.assertEqual({v['item_key'] for v in entries if v['field_code']=='body.height_m'},{'W1','W2'})
        self.assertEqual({(v['fact_scope']['scenario']['code'],v['fact_scope']['role'],v['value'])
                          for v in entries if v['field_code'].startswith('stability.')},
                         {('natural','computed','1.18'),('saturated','computed','1.05'),('natural','requirement','1.15')})

    def test_unnumbered_failure_modes_coexist_and_keep_their_own_citations(self):
        def mode(value,page):
            return fact('body.failure_mode',value,child='W1',item_key='W1',role='judgement',page=page)
        modes=[mode('whole block toppling',1),mode('partial rockfall',2)]
        heights=[fact('slope_height_m',v,'m',condition='normal',scenario='normal') for v in (28,35)]
        view=self.show(self.make('survey',{SITE:[*modes,*heights]}))
        group,=view['groups']
        self.assertFalse(group['gaps'])
        self.assertEqual([(r['field_code'],len(r['choices'])) for r in group['rows'] if r['state']=='conflict'],
                         [('slope_height_m',2)])
        self.assertEqual(sum(r['state']=='new' for r in group['rows']),2)
        saved=self.commit(view)
        entries=attrs.view(self.paths,saved['slopes'][0]['id'])['adopted_records']
        self.assertEqual(len({r['subject_id'] for r in entries}),1)
        self.assertEqual({(r['raw_value'],r['source']['references'][0]['physical_page']) for r in entries},
                         {(m['value'],m['page']) for m in modes})
        again,=self.show(**self.scope)['groups']
        self.assertEqual(sorted(r['state'] for r in again['rows']),['attached','attached','conflict'])

    def test_explicit_modes_distinguish_results_without_splitting_same_mode_conflict(self):
        rows=[fact('body.failure_mode',value,child='W1',item_key='W1',role='judgement',mode=mode)
              for mode,value in [('I','topple'),('II','fall'),('II','slide')]]
        group,=self.show(self.make('modes',{SITE:rows}))['groups']
        new,=[r for r in group['rows'] if r['state']=='new']
        conflict,=[r for r in group['rows'] if r['state']=='conflict']
        self.assertEqual(new['value'],'topple')
        self.assertEqual({c['value'] for c in conflict['choices']},{'fall','slide'})

    def test_all_multi_statement_fields_keep_independent_assertions(self):
        from slopekg.library import attribute_contract
        from slopekg.library.fact_scope import normalize_fact_scope
        fields=attribute_contract.contract(self.paths)['fields']
        for spec in fields:
            if not spec['selectable'] or not (spec['cardinality']=='many' or '多行' in spec['axes']):
                continue
            row=dict(field_code=spec['code'],fact_scope=normalize_fact_scope({},object_id='s'))
            with self.subTest(field=spec['code']):
                self.assertNotEqual(attrs._record_key(dict(row,normalized_value='first')),
                                    attrs._record_key(dict(row,normalized_value='second')))

    def test_explicit_parent_path_preserves_local_plane_numbers_and_calculation_owners(self):
        def dossier(filename, north):
            rows = [fact('slope_height_m',28,'m')]
            for name, height, degree, result in [('north',north,35,'1.12'),('south',19,44,'1.26')]:
                rows.extend([fact('slope_height_m',height,'m',child=name,kind='segment'),
                             fact('plane.direction_deg',degree,'°',child='face-'+name,kind='plane',
                                  item_key='L1',quote=str(degree)),
                             fact('stability.factor',result,'1',child=name,kind='segment',
                                  item_key='natural',role='computed',condition='natural',scenario='natural')])
            doc = self.make(filename,{SITE:rows})
            for obj in doc['objects']:
                if obj['type'] != 'plane':
                    continue
                side = obj['name'].split('-')[-1]
                parent = obj['parent_object']+'_'+side
                obj.update(parent_object=parent,name='L1')
                for f in doc['facts']:
                    if f['object']==obj['id']:
                        f['parent_object']=parent
            return doc

        preview = self.show(dossier('first',14))
        g, = preview['groups']
        self.assertEqual(len(g['rows']),7,g['gaps'])
        self.assertTrue(all(r['state']=='new' for r in g['rows']))
        sid = self.commit(preview)['slopes'][0]['id']
        adopted = attrs.view(self.paths,sid)['adopted_records']
        factors = [r for r in adopted if r['field_code']=='stability.factor']
        owners={s['id']:s['label'] for s in attrs.view(self.paths,sid)['subjects']}
        self.assertEqual({owners[r['subject_id']] for r in factors},{'north','south'})
        self.assertTrue(all(not r['fact_scope']['subject']['part_raw'] for r in factors))
        self.assertEqual(len({r['position_key'] for r in factors}),2)
        view = assign(self,self.show(dossier('second',15)),sid)
        rows = view['groups'][0]['rows']
        self.assertEqual(sum(r['state']=='same' for r in rows),1)
        self.assertEqual(sum(r['state']=='new' for r in rows),6)
        self.assertEqual(sum(r['state']=='kept' for r in rows),6)
        self.assertFalse(any(r['state']=='conflict' for r in rows))
        # Only independent verification of scope can link different sources.
        with self.assertRaises(ValueError):
            self.show(**self.scope,resolutions={'invalid':{'subject_id':'foreign','reason':'同名'}})
        scope = dict(self.scope)
        scope.pop('resolutions',None)
        resolutions={}
        for _ in range(2):
            for link in view['groups'][0]['subject_matches']:
                match, = [s for s in link['choices'] if link['name']==s['label']]
                resolutions[link['id']]={'subject_id':match['id'],'reason':'现场编号及所处断面复核一致'}
            view=self.show(**scope,resolutions=resolutions)
        rows=view['groups'][0]['rows']
        self.assertEqual(sum(r['state']=='same' for r in rows),6)
        self.assertEqual({r['subject_label'] for r in rows if r['field_code']=='plane.direction_deg'},
                         {'north / L1','south / L1'})
        self.assertEqual({m['display_path'] for m in view['groups'][0]['subject_matches'] if m['name']=='L1'},
                         {'north / L1','south / L1'})
        changed, = [r for r in rows if r['state']=='conflict']
        self.assertEqual((changed['subject_label'],changed['old'],changed['value']),('north','14 m','15 m'))
        self.commit(view)
        again = attrs.view(self.paths,sid)['adopted_records']
        self.assertEqual(sum(bool(r.get('supporting_sources')) for r in again),6)
        self.assertEqual(len(again),7)

    def test_bad_original_or_forged_input_never_partially_adopts(self):
        d=self.make('bad',{SITE:[fact('slope_height_m',12,'m',quote='Height 12 m')],
                           NEXT:[fact('slope_length_m',50,'m',quote='80 m'),
                                 fact('not.a.field','X'), fact('@gap','gap',gap_reason='not defined'),
                                 fact('body.height_m',3,'m'),fact('slope_height_m',6,'m',unit_bad=True,printed='none'),
                                 fact('@source','method')]})
        view=self.show(d)
        byname={g['name']:g for g in view['groups']}
        self.assertEqual(view['source_count'],1)
        self.assertEqual(len(byname[NEXT]['gaps']),5)
        self.assertFalse(byname[NEXT]['rows'])
        original=self.body(view)
        for change in ({'confirmed':1},{'actor':''},{'operation_id':''},{'source':{}},
                       {'groups':[{**original['groups'][0],'value':11}]},
                       {'groups':[{'id':byname[NEXT]['id'],'accept':original['groups'][0]['accept']}]}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                form.handle(self.paths,{**original,**change})
        self.assertFalse(lib.catalog(self.paths)['slopes'])
        filename=lib.source_file(self.paths,d['source_sha256'])
        filename.write_bytes(b'corrupt synthetic archive')
        with self.assertRaises(ValueError):
            form.handle(self.paths,original)
        self.assertFalse(lib.catalog(self.paths)['slopes'])
        self.assertEqual(lib.file_hash(self.paths.raw_dir/'bad.pdf'),d['source_sha256'])

    def test_failed_write_unwinds_all_slope_identities_receipts_and_adoptions(self):
        view=self.show(self.make('multi',{SITE:[fact('slope_length_m',3,'m')],NEXT:[fact('slope_height_m',7,'m')]}))
        original=self.body(view)
        prior=attrs.attribute_journal.save
        count=[]
        def fail(*a,**opts):
            count.append(1)
            if len(count)==2:
                raise OSError('disk full')
            return prior(*a,**opts)
        with patch.object(attrs.attribute_journal,'save',side_effect=fail), self.assertRaisesRegex(OSError,'disk full'):
            form.handle(self.paths,original)
        with lib.database(self.paths) as db:
            for name in ('slopes','attribute_records','attribute_changes','history','confirmations'):
                self.assertEqual(db.execute('SELECT count(*) FROM '+name).fetchone()[0],0)
        self.assertEqual(len(form.handle(self.paths,original)['slopes']),2)

    def test_scope_recheck_and_no_field_inference_from_labels(self):
        s=self.start()
        identity.update(self.paths,{'slope_id':s,'revision':1,'name':'重新核实的边坡',
            'attributes':{'route_code':'G313','side':'左侧','start_station_m':10000,'end_station_m':10120},
            'actor':'复查员','reason':'位置变化','confirmed':True})
        self.assertFalse(attrs.adopted_evidence(self.paths,s))
        g=self.show(**self.scope)['groups'][0]
        self.assertTrue(g['problem'])
        target={g['id']:{'slope_id':s,'reason':'按原件和实际工点再次明确范围'}}
        ready=self.show(**self.scope,targets=target)
        g=ready['groups'][0]
        self.assertFalse(g['problem'])
        row=g['rows'][0]
        self.assertEqual(row['state'],'conflict')
        self.commit(ready,[{'id':g['id'],'accept':[row['id']]}])
        self.assertEqual(len(attrs.adopted_evidence(self.paths,s)),1)
        unknown=self.make('no-code',{NEXT:[fact('',5,'m',field='坡高')]})
        gap=self.show(unknown)['groups'][0]
        self.assertFalse(gap['rows'])
        self.assertEqual(len(gap['gaps']),1)

    def test_facility_ownership_is_explicit_even_with_same_heading_and_quote(self):
        quote = 'A wall 3 m, visible crack'
        rows = [
            fact('facility_dimensions',3,'m',child='A',kind='facility',item_key='A',quote=quote),
            fact('facility_damages.items.severity','visible crack',item_key='A',quote=quote),
            fact('facility_damages.items.severity','visible crack',child='A',item_key='damage',quote=quote),
            fact('facility_dimensions',3,'m',child='B',kind='facility',item_key='A',quote=quote),
        ]
        doc = self.make('facilities',{SITE:rows})
        doc['objects'][-1]['name'] = 'A'
        group, = (preview := self.show(doc))['groups']
        self.assertEqual(len(group['rows']),3,group['gaps'])
        gap, = group['gaps']
        self.assertIn('facility',gap['reason'])
        self.assertEqual({r['subject_label'] for r in group['rows']},{'A'})
        sid = self.commit(preview)['slopes'][0]['id']
        entries = attrs.view(self.paths,sid)['adopted_records']
        walls = {r['subject_id'] for r in entries if r['field_code']=='facility_dimensions'}
        self.assertEqual(len(walls),2)
        damage, = [r for r in entries if r['field_code']=='facility_damages.items.severity']
        self.assertIn(damage['subject_id'],walls)
        self.assertEqual(len(attrs.view(self.paths,sid)['subjects']),2)
        repeated = assign(self,self.show(doc),sid)
        self.assertTrue(all(r['state']=='attached' for r in repeated['groups'][0]['rows']))

    def test_same_facility_across_documents_needs_a_verified_link_scoped_to_one_slope(self):
        def wall():
            return fact('facility_dimensions',3,'m',child='A',kind='facility',item_key='A')
        result = self.commit(self.show(self.make('two-sites',{SITE:[wall()],NEXT:[wall()]})))
        self.assertEqual(len(result['slopes']),2)
        owners = {attrs.view(self.paths,s['id'])['subjects'][0]['id'] for s in result['slopes']}
        self.assertEqual(len(owners),2)
        doc = self.make('other',{SITE:[wall()]})
        group, = assign(self,self.show(doc),result['slopes'][0]['id'])['groups']
        self.assertEqual({r['state'] for r in group['rows']},{'kept','new'})
        link, = group['subject_matches']
        here, = link['choices']
        other, = owners - {here['id']}
        params = dict(self.scope)
        def select(subject):
            return self.show(**params,resolutions={link['id']:{'subject_id':subject,'reason':'核实为同一挡墙'}})
        with self.assertRaises(ValueError):
            select(other)
        same = select(here['id'])
        row, = same['groups'][0]['rows']
        self.assertEqual(row['state'],'same')
        sid = self.commit(same)['slopes'][0]['id']
        value, = attrs.view(self.paths,sid)['adopted_records']
        self.assertEqual(value['subject_id'],here['id'])
        self.assertEqual(len(value['supporting_sources']),1)

    def test_no_synthetic_entities_time_repair_or_project_scope_fallback(self):
        rows = [
            fact('slope_height_m',1,'m',scope='调查时'),
            fact('slope_height_m',2,'m',scope='项目区'),
            fact('slope_height_m',3,'m',scope='north',scope_kind='local'),
            fact('slope_height_m',4,'m',child='north',kind='segment',scope_kind='whole'),
            fact('body.height_m',5,'m',child='bed',kind='rock',item_key='bed'),
            fact('stability.factor','1.17','1',child='cal',kind='calculation',item_key='K',role='computed'),
            fact('body.height_m',6,'m',child='body',item_key='body'),
            fact('slope_height_m',7,'m',time='调查时',scope_kind='whole'),
            fact('disaster_history.affected_length_m',80,'m',scope_kind='whole'),
            fact('rock.joint_set_count',2,'',child='bed',quote='2 sets'),
        ]
        doc = self.make('extent',{SITE:rows})
        doc['facts'][6]['parent_object'] = 'other_slope'
        preview = self.show(doc)
        self.assertNotIn('shared',preview)
        g, = preview['groups']
        self.assertEqual(len(g['gaps']),7,g['gaps'])
        self.assertEqual(len(g['rows']),3)
        sid = self.commit(preview)['slopes'][0]['id']
        detail = attrs.view(self.paths,sid)
        self.assertEqual([x['kind'] for x in detail['subjects']],['rock'])
        by_code = {x['field_code']:x for x in detail['adopted_records']}
        self.assertIsNone(by_code['disaster_history.affected_length_m']['subject_id'])
        scope = by_code['slope_height_m']['fact_scope']
        self.assertEqual(scope['observation_time']['raw'],'调查时')
        self.assertEqual(scope['subject']['part_raw'],'')

    def test_inconsistent_parent_and_children_stop_together_different_stages_are_independent(self):
        values=[fact('cracks.exists',False,quote='no cracks',stage='current',scope_kind='whole'),
                fact('cracks.items.offset_mm',2,'mm',item_key='A',child='a',kind='crack',stage='current')]
        data=self.show(self.make('contradiction',{SITE:values}))
        with self.assertRaisesRegex(ValueError,'矛盾'):
            self.commit(data)
        self.assertFalse(lib.catalog(self.paths)['slopes'])
        values[1]['stage']='historical'
        other=self.show(self.make('historical',{SITE:values}))
        self.assertEqual(self.commit(other)['slopes'][0]['added'],2)

    def test_position_and_name_never_select_a_dossier_or_promote_a_similarity_score(self):
        first=self.show(self.make(sites={SITE:position()+[fact('slope_height_m',20,'m')]}))
        sid=self.commit(first)['slopes'][0]['id']
        other=self.show(self.make('again',{SITE:position()+[fact('slope_length_m',120,'m')]}))
        group,=other['groups']
        self.assertFalse(group['slope_id'] or group['match'] or group['problem'])
        self.assertEqual({o['id'] for o in group['targets']},{sid,'@new'})
        self.assertFalse(any('matching' in o or 'rank' in o for o in group['targets']))
        self.assertNotEqual(self.commit(assign(self,other,'@new'))['slopes'][0]['id'],sid)

    def test_origin_is_hint_and_cannot_assign_an_entire_report(self):
        slope=self.start()
        site=self.make('sites',{SITE:[fact('slope_length_m',120,'m')],
                               NEXT:[fact('slope_height_m',30,'m')]})
        preview=self.show(site,slope_id=slope)
        self.assertTrue(all(not g['slope_id'] for g in preview['groups']))
        for g in preview['groups']:
            self.assertTrue(next(t for t in g['targets'] if t['id']==slope)['origin'])
        preview=assign(self,preview,slope,0)
        here,other=preview['groups']
        self.assertEqual(here['slope_id'],slope)
        self.assertFalse(other['slope_id'])
        self.assertFalse(other['problem'])
        self.assertTrue(here['rows'][0]['description'])
        self.assertEqual({t['id'] for t in other['targets']},{slope,'@new'})
        self.commit(preview,[{'id':other['id'],'accept':[other['rows'][0]['id']]}])
        self.assertEqual(len(lib.catalog(self.paths)['slopes']),2)
        self.assertEqual(len(attrs.adopted_evidence(self.paths,slope)),1)

    def test_explicit_choice_can_link_when_matching_is_weak(self):
        slope=self.start()
        site=self.make('nomatch',{'现场点甲':[fact('slope_length_m',119,'m')]})
        view=self.show(site)
        group,=view['groups']
        self.assertFalse(group['slope_id'])
        choice={group['id']:{'slope_id':slope,'reason':'原件铭牌核实'}}
        linked=self.show(**self.scope,targets=choice)
        self.assertEqual(linked['groups'][0]['slope_id'],slope)
        self.assertEqual(self.commit(linked)['slopes'][0]['id'],slope)

    def test_concurrent_reviewers_and_stale_manual_change(self):
        v=self.show(self.make())
        def concurrent(i):
            try:
                return self.commit(v)['slopes'][0]['id']
            except (attrs.AttributeConflict,identity.IdentityConflict):
                return 'stale'
        with ThreadPoolExecutor(max_workers=2) as pool:
            result=list(pool.map(concurrent,range(2)))
        self.assertEqual(result.count('stale'),1)
        s=next(s for s in result if s!='stale')
        second=assign(self,self.show(self.make('second',{SITE:[fact('slope_length_m',120,'m')]})),s)
        current=attrs.view(self.paths,s)
        old=current['adopted_records'][0]
        attrs.save_adopted(self.paths,{'confirmed':True,'actor':'编辑员','reason':'复查','version':current['version'],
            'slope_id':s,'field_code':'slope_height_m','raw_value':'26','unit':'m',
            'fact_scope':old['fact_scope'],'record_id':old['record_id'],'record_revision':1,
            'source':{'kind':'manual','basis':'核对现场备注'}})
        with self.assertRaises(attrs.AttributeConflict):
            self.commit(second)
        current=attrs.view(self.paths,s)
        row,=current['records']
        self.assertEqual(row['source']['kind'],'manual')
        self.assertNotIn('source_hash',row['source'])
        self.assertEqual(row['changes'][0]['changes']['source']['before']['document'],'source.pdf')

    def test_unowned_guide_and_control_point_cannot_become_a_slope_location(self):
        d=self.make('control',{SITE:[fact('start_coordinate.x_or_longitude',110,'°',
                            child='pt',kind='control_point',quote='110')]})
        view=self.show(d)
        self.assertFalse(view['groups'][0]['rows'])
        self.assertIn('控制点',view['groups'][0]['gaps'][0]['reason'])
        guide=self.make('guide',{SITE:[fact('@source','method'),fact('slope_height_m',15,'m')]})
        guide['objects'][0]['type']='guide'
        data=self.show(guide)
        self.assertEqual((len(data['groups']),len(data['gaps']),data['source_count']),(0,1,1))
        self.assertFalse(lib.catalog(self.paths)['slopes'])
