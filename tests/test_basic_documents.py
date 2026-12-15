"""Basic reader outputs enter the same form, with all work in temporary data roots."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import fitz

from slopekg.basic_scan.extractors import extract_domain_candidates
from slopekg.core.storage import write_json, write_jsonl, read_jsonl
from slopekg.library import slope_attributes, slope_form, slope_library as lib, source_catalog
from tests.support import workspace_paths


SITE = 'K1+200-K1+350'
TEXT = 'Natural A1 1.18 required 1.15. Section J1 310 45. Height 28 m. Sandstone 29 kPa.'


class BasicReceiptTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.paths = workspace_paths(Path(tmp.name))
        self.paths.raw_dir.mkdir(parents=True)
        self.parsed = {'documents':[], 'pages':[], 'text_blocks':[], 'tables':[]}
        self.add_document('a', TEXT)
        self.slopes = [{'station':SITE, 'document_id':'a'}]
        self.rows = []
        self.run = {'recognizer':'basic','run_id':'basic-one','processing_status':'completed'}

    def add_document(self, doc, text):
        pdf_path = self.paths.raw_dir / (doc+'.pdf')
        with fitz.open() as pdf:
            pdf.new_page().insert_text((30,50), 'not selected')
            pdf.new_page().insert_text((30,50), text)
            pdf.save(pdf_path)
        self.parsed['documents'].append({'id':doc, 'file_name':pdf_path.name, 'kind':'勘察报告', 'parse_scope':'pages:2',
            'path':str(pdf_path), **source_catalog.register(self.paths.root,pdf_path)})
        self.parsed['pages'].append({'document_id':doc,'page':1,'text_sampled':False,'page_type':'not_parsed'})
        self.parsed['pages'].append({'document_id':doc,'page':2,'width':1200})
        self.parsed['text_blocks'].append({'id':'b'+doc, 'document_id':doc, 'page':2, 'text':text,
                                          'bbox':[10,20,400,80], 'reading_order':1})

    def add(self, prop, value, **options):
        self.rows.append({'id':'fact'+str(len(self.rows)), 'subject_key':SITE, 'property_code':prop,
                          'value':value, 'evidence':[{'block_id':'ba','page':2}], **options})

    def write(self):
        for name, rows in self.parsed.items():
            write_jsonl(self.paths.parsed_dir/(name+'.jsonl'),rows)
        write_jsonl(self.paths.extracted_dir/'property_assertions.basic.jsonl',self.rows)
        write_jsonl(self.paths.extracted_dir/'slopes.jsonl',self.slopes)
        # This common export deliberately disagrees. It is not a Basic sidecar.
        write_jsonl(self.paths.extracted_dir/'property_assertions.jsonl',[{'value':999}])

    def facts(self):
        self.write()
        doc, = lib.basic_documents(self.paths)
        obj, = lib.normalize_objects(doc)
        return obj['facts']

    def test_deterministic_bounds_recover_one_range_and_exact_qualifier(self):
        self.parsed['text_blocks'][0]['text'] = ('G209 K1+200-K1+350 左侧边坡，边坡长度约120m，'
                                                 '边坡高约12～28m，坡度40～58°。')
        result = extract_domain_candidates(self.parsed)
        self.rows, self.slopes = result['assertions'], result['slopes']
        facts = self.facts()
        candidates = {f['attribute_code']:f['raw'] for f in facts if f['admission']=='candidate'}
        self.assertEqual(set(candidates), {'slope_length_m','slope_height_m','slope_gradient'})
        self.assertEqual(candidates['slope_length_m']['value'], '约120')
        self.assertEqual(candidates['slope_height_m']['value'], '约12～28')
        self.assertEqual(candidates['slope_height_m']['unit'], 'm')
        self.assertEqual(candidates['slope_gradient']['unit'], '°')
        self.assertEqual(len(candidates['slope_gradient']['assertion_ids']), 2)

    def test_adoption_validates_actual_pdf_and_keeps_computed_and_required_distinct(self):
        self.add('stability_scenarios',[{'analysis_scope':'A1','section':'1-1','condition':'天然工况',
            'time':'2025-12','safety_factor':1.18,'required_factor':1.15,
            'evidence_document_id':'a','evidence_page':2,'evidence_text':'Natural A1 1.18 required 1.15.'}],
            evidence=[])
        self.add('structural_planes',[{'name':'J1','dip_direction':310,'dip_angle':45}])
        self.add('slope_height_m',28)
        self.write()
        receipt = lib.ingest(self.paths,self.run)
        snap = receipt['snapshots'][0]['id']
        self.assertEqual(lib.detail(self.paths,snapshot_id=snap)['document']['selected_pages'], [2])
        form = slope_form.handle(self.paths, {'operation':'preview','snapshot_id':snap})
        group, = form['groups']
        self.assertFalse(group['gaps'])
        self.assertFalse(group['problem'])
        self.assertEqual(len(group['rows']),5)
        adopted = slope_form.handle(self.paths, {'operation':'adopt','snapshot_id':snap, 'actor':'核对人',
            'operation_id':'basic-form-accept-once','version':form['version'],'confirmed':True,
            'groups':[{'id':group['id'],'accept':[row['id'] for row in group['rows']]}]})
        records = slope_attributes.view(self.paths,adopted['slopes'][0]['id'])['records']
        by_code = {r['field_code']:r for r in records}
        for code, role, value in [('stability.factor','computed',1.18),('stability.requirement','requirement',1.15)]:
            item = by_code[code]
            self.assertEqual((item['unit'],item['raw_value'],item['fact_scope']['role']), ('1',value,role))
            self.assertEqual(item['fact_scope']['observation_time']['raw'],'2025-12')
            self.assertEqual(item['fact_scope']['scenario']['raw'],'天然工况')
            self.assertEqual(item['fact_scope']['subject']['part_raw'],'A1 · 1-1')
            self.assertEqual(item['source']['references'][0]['physical_page'],2)
        self.assertEqual(by_code['plane.direction_deg']['item_key'], 'J1')
        self.assertEqual(by_code['plane.direction_deg']['subject_id'],by_code['plane.dip_deg']['subject_id'])
        self.assertEqual(by_code['stability.factor']['subject_id'],by_code['stability.requirement']['subject_id'])
        owners = {s['id']:s['kind'] for s in slope_attributes.view(self.paths,adopted['slopes'][0]['id'])['subjects']}
        self.assertEqual(owners[by_code['stability.factor']['subject_id']], 'section')
        self.assertEqual(owners[by_code['plane.direction_deg']['subject_id']], 'plane')
        self.assertEqual(by_code['plane.dip_deg']['unit'], '°')
        self.assertEqual(lib.receipt_for_run(self.paths, 'basic-one','basic')['counts']['adopted_fields'],5)

    def test_split_documents_keep_their_own_values_and_never_pair_bounds(self):
        self.add_document('b', 'Height 19 m')
        alternatives = [{'value':v, 'sources':[{'document_id':d, 'page':2, 'block_ids':['b'+d]}]}
                        for v,d in [(28,'a'),(19,'b')]]
        self.slopes[0]['source_disagreements'] = [{'field':'slope_height_m','alternatives':alternatives}]
        self.add('slope_height_m',28,evidence=[{'block_id':'ba'},{'block_id':'bb'}])
        self.add('slope_height_min_m',19,evidence=[{'block_id':'bb'}])
        self.add('slope_height_max_m',28)
        self.write()
        for doc, value, bound in zip(lib.basic_documents(self.paths),(28,19),('最大28','最小19')):
            first, second = lib.normalize_objects(doc)[0]['facts']
            self.assertEqual((first['raw']['value'],first['admission']), (value,'withheld'))
            self.assertEqual(first['raw']['status'],'conflict')
            self.assertEqual(second['raw']['value'],bound)
            self.assertTrue(all(r['document_id']==doc['id'] for f in (first,second) for r in f['evidence']))

    def test_unknown_control_bad_cross_reference_and_missing_evidence_are_preserved(self):
        self.add('control_points',[{'x':110.1,'y':31.2}])
        self.add('not_a_field',28,field='坡高')
        self.add('slope_height_m',28,evidence=[])
        self.add('slope_height_m',28,evidence=[{'block_id':'ba','page':1}])
        self.add('slope_height_m',92)
        self.add('slope_height_m',28,field_code='slope_length_m')
        facts = self.facts()
        self.assertEqual(len(facts),6)
        self.assertFalse(any(f['admission']=='candidate' for f in facts))
        self.assertEqual(facts[0]['attribute_mapping_status'], 'source')
        self.assertEqual(facts[1]['attribute_mapping_status'], 'gap')
        self.assertIn('not_a_field',facts[1]['raw']['gap_reason'])
        self.assertTrue(all(f['issues'] for f in facts[2:]))

    def test_duplicate_station_or_unattributed_assertion_never_picks_the_last_document(self):
        self.add_document('b','Elsewhere')
        self.slopes.append({'station':SITE, 'document_id':'b'})
        self.add('slope_height_m',28)
        self.add('slope_length_m',12,evidence=[])
        self.write()
        result = lib.ingest(self.paths,self.run)
        self.assertEqual(result['status'],'partial')
        self.assertIn('fact1',result['errors'][0]['reason'])
        self.assertEqual(sum(s['recognized_slopes'] for s in result['snapshots']),0)
        self.assertEqual(sum(s['facts'] for s in result['snapshots']),1)

    def test_direct_coded_observations_keep_their_exact_temporal_context(self):
        for time in ('before','later'):
            self.add('piping_or_seepage.items.turbidity','cloudy',scope='west',time=time,item_key='west-'+time,
                     evidence=[{'block_id':'ba','quote':'West cloudy.'}])
        facts = self.facts()
        self.assertTrue(all(f['admission']=='candidate' for f in facts))
        for row,fact in zip(self.rows,facts):
            for key in ('scope','time','item_key','value'):
                self.assertEqual(row[key],fact['raw'][key])

    def test_scope_mismatch_or_archived_debug_does_not_borrow_live_basic_data(self):
        self.add('slope_height_m',28)
        self.parsed['documents'][0]['parse_scope'] = 'pages:1'
        self.write()
        with self.assertRaisesRegex(ValueError,'页码不一致'):
            lib.ingest(self.paths,self.run)
        with self.assertRaisesRegex(ValueError,'调试快照'):
            lib.ingest(self.paths,{**self.run,'debug_archive_id':'history'})
        self.assertFalse(lib.database_path(self.paths).exists())

    def test_without_any_calculation_scope_a_treatment_pair_has_no_adoptable_id(self):
        self.add('safety_factor_pairs',[{'actual':1.18, 'required':1.15}])
        facts = self.facts()
        self.assertEqual([f['attribute_code'] for f in facts],['stability.factor','stability.requirement'])
        self.assertEqual([f['raw']['role'] for f in facts],['computed','requirement'])
        self.assertTrue(all(f['admission']=='withheld' for f in facts))

    def test_direct_codes_and_explicit_source_identifiers_do_not_need_label_inference(self):
        metadata = {'scope':'A1', 'item_key':'A1', 'condition':'天然工况',
                    'source_document_id':self.parsed['documents'][0]['source_document_id'],
                    'evidence':[{'page':2,'quote':'Natural A1 1.18 required 1.15.'}]}
        self.add('stability.factor',1.18,**metadata)
        self.add('stability.requirement',1.15,**metadata)
        self.add('stability.factor',1.18,role='requirement',**metadata)
        self.add('stability.factor',1.18,source_sha256='0'*64,**metadata)
        facts = self.facts()
        self.assertEqual([f['admission'] for f in facts], ['candidate','candidate','withheld','withheld'])
        self.assertEqual([f['raw']['unit'] for f in facts[:2]], ['1','1'])

    def test_real_two_pdfs_same_site_keeps_both_values_and_only_their_own_quotes(self):
        from slopekg.pipeline import DemoPipeline
        from slopekg.basic_scan import legacy_pipeline
        from slopekg.debug.recognition_debug import debug_records
        with TemporaryDirectory() as root:
            paths = workspace_paths(Path(root))
            paths.raw_dir.mkdir(parents=True)
            for num in (12,19):
                name = f'G209 勘察报告 {num}.pdf'
                with fitz.open() as pdf:
                    page = pdf.new_page(width=1250)
                    page.insert_text((20,35), '边坡灾害防治工程，影响公路里程 G209 '+SITE+
                        f' 左侧边坡，边坡长度约120m，边坡高约{num}m，坡度40～58°。', fontname='china-s', fontsize=11)
                    pdf.save(paths.raw_dir/name)
            with patch.object(legacy_pipeline,'extract_domain_candidates',wraps=extract_domain_candidates) as extract:
                DemoPipeline(paths).run(ocr_pages=0)
            self.assertEqual(extract.call_count,1)
            rows = read_jsonl(paths.extracted_dir/'property_assertions.basic.jsonl')
            self.assertFalse((paths.extracted_dir/'property_assertions.jsonl').exists())
            self.assertEqual(DemoPipeline(paths).parsed_extracted_table('property_assertions'),rows)
            for doc in read_jsonl(paths.parsed_dir/'documents.jsonl'):
                shown = debug_records(paths,route='basic',run_id='live',document=doc['id'],stage='facts',page=1,limit=100)
                self.assertEqual(shown['rows'],[r for r in rows if r['document_id']==doc['id']])
                self.assertGreater(shown['count'],0)
            self.assertEqual({r['value'] for r in rows if r['property_code']=='slope_height_max_m'},{12,19})
            self.assertTrue(all(r.get('source_sha256') and r.get('document_id') for r in rows))
            receipt = lib.ingest_saved(paths,{'route':'basic','run':'live'})
            query = {'route':'basic','run_id':receipt['run_id']}
            data = slope_form.handle(paths,{**query,'operation':'preview'})
            group, = data['groups']
            height, = [r for r in group['rows'] if r['field_code']=='slope_height_m']
            self.assertEqual(height['state'],'conflict')
            self.assertEqual(len(height['choices']),2)
            for choice in height['choices']:
                value = choice['value'].split()[0]
                number = value.removeprefix('约')
                self.assertTrue(choice['source'])
                for ref in choice['source']:
                    self.assertEqual(ref['document'],f'G209 勘察报告 {number}.pdf')
                    self.assertIn('边坡高'+value+'m',ref['quote'])
            chosen, = [c for c in height['choices'] if c['value']=='约19 m']
            body = {**query,'operation':'adopt','actor':'测试','confirmed':True,'operation_id':'test-basic-one-choice',
                    'version':data['version'],'groups':[{'id':group['id'],'accept':[chosen['id']]}]}
            result = slope_form.handle(paths,body)
            self.assertEqual(slope_form.handle(paths,body),result)
            item, = slope_attributes.view(paths,result['slopes'][0]['id'])['records']
            self.assertEqual(item['raw_value'],'约19')
            self.assertTrue(item['normalized_value']['about'])
            for ref in [item['source'],*item.get('supporting_sources',[])]:
                self.assertEqual(ref['document'],'G209 勘察报告 19.pdf')

    def test_string_evidence_ids_need_matching_assertion_and_unique_support(self):
        self.add('slope_height_m',28,evidence=['evidence-1'])
        doc = self.parsed['documents'][0]
        graph = {'property_assertions':self.rows,
                 'meta':{'pipeline':{'source_documents':[{'file_name':doc['file_name'],'sha256':doc['source_sha256']}]}},
                 'evidence':[{'id':'evidence-1','text':'Height 28 m.','document_id':'a','page':2,
                              'supports':['slope_height_m']}]}
        write_json(self.paths.basic_graph_json,graph)
        fact, = self.facts()
        self.assertEqual(fact['admission'],'candidate')
        self.assertEqual(fact['evidence'][0]['locator'],'evidence-1')
        for broken in ({'property_assertions':[]}, {'evidence':graph['evidence']*2},
                       {'evidence':[{**graph['evidence'][0],'supports':['slope_length_m']}]},
                       {'meta':{'pipeline':{'source_documents':[{'file_name':doc['file_name'],'sha256':'wrong'}]}}}):
            write_json(self.paths.basic_graph_json,{**graph,**broken})
            fact, = self.facts()
            self.assertEqual(fact['admission'],'withheld')
            self.assertEqual(fact['raw']['unresolved_evidence_ids'],['evidence-1'])

    def test_merged_value_without_unambiguous_owner_is_not_copied_into_each_document(self):
        self.add_document('b','Height 19 m.')
        self.add('slope_height_m',28,evidence=[{'block_id':'ba'},{'block_id':'bb'}])
        self.write()
        docs = lib.basic_documents(self.paths)
        self.assertEqual(len(docs),2)
        for doc in docs:
            row, = doc['facts']
            self.assertEqual((row['field_code'],row['value']),('@gap',''))
            self.assertEqual(row['evidence'][0]['document_id'],doc['id'])

    def test_document_scope_materials_stay_outside_the_slope_and_design_sections_keep_scope(self):
        parameter = {'material':'砂岩','parameter':'cohesion','unit':'kPa', 'value':29,
                     'condition':'天然','row_index':1,'column_index':2}
        self.add('material_parameters',[parameter],document_id='a',
                 source_object={'station':SITE,'eligible_as_slope_root':True})
        self.add('material_parameters',[parameter],document_id='a',subject_key=None,
                 source_object={'station':None,'eligible_as_slope_root':False})
        self.add('scoped_geometry',[{'scope':'设计单级','section':'A1','height_m':[28,28],'quote':'Height 28 m.'}])
        self.write()
        doc, = lib.basic_documents(self.paths)
        objects = {obj['kind']:obj for obj in lib.normalize_objects(doc)}
        self.assertEqual(objects['unresolved']['facts'][0]['admission'],'withheld')
        material, = objects['material']['facts']
        dimension, = objects['slope']['facts']
        self.assertEqual(objects['material']['parent'],objects['slope']['key'])
        self.assertEqual(material['raw']['scope_kind'],'local')
        self.assertEqual((material['attribute_code'], material['admission']),('material.cohesion','candidate'))
        self.assertEqual((material['raw']['item_key'],material['raw']['unit']),('砂岩','kPa'))
        self.assertEqual((dimension['raw']['scope'], dimension['raw']['role']),('设计单级 · A1','design'))
        # The legacy source retains its design geometry, but the shared current-state field must reject it.
        self.assertEqual((dimension['attribute_code'], dimension['admission']),('slope_height_m','withheld'))

    def test_same_filename_with_new_original_cannot_reuse_an_old_document_assertion(self):
        self.add('slope_height_m',28,source_sha256='0'*64,document_id='a',source_object={'station':SITE})
        self.write()
        with self.assertRaisesRegex(ValueError,'原件清单不匹配'):
            lib.ingest(self.paths,self.run)
        self.assertFalse(lib.database_path(self.paths).exists())

    def test_frozen_debug_history_never_reads_the_active_document_assertions(self):
        from slopekg.debug.recognition_debug import _records
        self.add('slope_height_m',28,document_id='a')
        self.write()
        archived = [{'document_id':'a','value':17}]
        write_jsonl(self.paths.extracted_dir/'property_assertions.jsonl',archived)
        doc = self.parsed['documents'][0]
        def read(run):
            return _records(self.paths,run,self.paths.output_dir,doc,'basic','facts')
        self.assertEqual(read(self.run),self.rows)
        self.assertEqual(read({'debug_archive_id':'saved'}),archived)
