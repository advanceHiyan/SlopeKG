"""Synthetic Document → editable form → adopted evidence; no live model or archive."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import fitz

from slopekg.document_scan.document_pipeline import DocumentPipeline
from slopekg.document_scan.document_cells import project
from slopekg.document_scan.document_contract import extract_claims, consolidate, reconcile
from slopekg.document_scan.document_workflow import apply_review
from slopekg.library import slope_library, slope_attributes, slope_form, attribute_contract
from tests.support import workspace_paths
from tests.test_document_pipeline import block, claim, group


TEXT = "Slope A current height 10 m with B1 natural planar Fs 1.24 from survey"


def statement(**updates):
    return claim(**dict(dict(subject='Slope A',subject_type='slope',owner_group_id='g1',
                             field='height',field_code='slope_height_m',value='10',unit='m',unit_basis='m',
                             stage='current',scope='',evidence=[dict(block_id='p1_b1',quote=TEXT)]),**updates))


def factor(**updates):
    return statement(**dict(dict(subject='B1',subject_type='body',parent_subject='Slope A',
        parent_evidence=[dict(block_id='p1_b1',quote=TEXT)],item_key='B1',scope='B1',
        field='factor',field_code='stability.factor',value='1.24',unit='1',unit_basis='',
        condition='natural',scenario='natural',role='computed',mode='planar',symbol='Fs'),**updates))


def dossier():
    return dict(group(),name='Slope A')


class Reader:
    def __init__(self,claims):
        self.claims = claims
        self.dictionaries = []

    def identity(self):
        return {'model':'offline-fixture'}

    def complete(self, *, system, prompt, images):
        context = json.loads(prompt.split('\n输入：',1)[1])
        if 'attribute_dictionary' in context:
            self.dictionaries.append(context['attribute_dictionary'])
        if 'pages' in context:
            lines = context['pages'][0]['native_sources']
            b = dict(block('b1',TEXT),source_ids=[s['id'] for s in lines])
            answer = dict(pages=[dict(page=1,blocks=[b],excluded_sources=[],unread_regions=[])])
        elif 'claim_index' in context:
            answer = dict(flags=[],issues=[])
        elif 'claims' in context:
            answer = dict(reviews=[dict(claim_id=c['id'],verdict='supported',reason='synthetic')
                                   for c in context['claims']],additions=[])
        elif 'groups' in context:
            answer = dict(claims=self.claims,unresolved=[])
        else:
            answer = dict(groups=[dossier()],links=[],issues=[])
        return answer,dict(finish_reason='stop',usage={},environment_variables_used=[])


class DocumentFormTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.paths = workspace_paths(Path(temp.name))
        self.paths.raw_dir.mkdir(parents=True)
        self.pdf = self.paths.raw_dir/'sample.pdf'
        with fitz.open() as pdf:
            pdf.new_page().insert_text((35,40),TEXT)
            pdf.save(self.pdf)

    def test_reviewed_cells_reach_form_and_require_explicit_adoption(self):
        note = 'Test workspace only — height definition'
        attribute_contract.edit_description(self.paths,dict(field_code='slope_height_m',revision=0,
                                            actor='offline-only',description=note))
        reader = Reader([statement(),factor(),
            statement(field='source',field_code='@source',value='survey',unit='',unit_basis='',role='meta'),
            statement(field='detail',field_code='@gap',gap_reason='合成未设字段',value='survey',unit='',unit_basis='')])
        result = DocumentPipeline(reader,self.paths.output_dir/'document-recognition',paths=self.paths).run([self.pdf])
        self.assertEqual(len(reader.dictionaries),2)
        for contract in reader.dictionaries:
            self.assertIn(note,contract['instructions'])
            self.assertEqual(contract['fingerprint'],attribute_contract.contract(self.paths)['fingerprint'])
        doc = result['documents'][0]
        self.assertEqual([f['status'] for f in doc['facts']],['ok','ok','source','gap'])
        self.assertEqual([r['status'] for r in doc['claims']],['source_aligned']*4)
        self.assertEqual(result['summary']['form_candidates'],2)
        roots = [r for r in doc['objects'] if r['type']=='slope']
        self.assertEqual(len(roots),1)
        self.assertEqual(doc['facts'][1]['parent_object'],roots[0]['id'])
        self.assertEqual(doc['facts'][1]['scope_kind'],'local')
        receipt = slope_library.ingest(self.paths,result)
        self.assertEqual(receipt['status'],'stored',receipt.get('errors'))
        key = {'snapshot_id':receipt['snapshots'][0]['id']}
        preview = slope_form.handle(self.paths,dict(operation='preview',**key))
        self.assertEqual(len(preview['groups']),1)
        self.assertEqual(preview['source_count'],1)
        family = preview['groups'][0]
        self.assertEqual(len(family['gaps']),1)
        self.assertIn('合成未设字段',family['gaps'][0]['reason'])
        self.assertEqual({r['field_code'] for r in family['rows']},{'slope_height_m','stability.factor'})
        self.assertEqual(slope_library.catalog(self.paths)['slopes'],[])
        committed = slope_form.handle(self.paths,dict(operation='adopt',operation_id='adopt-synthetic-only',
            actor='offline-only',confirmed=True,version=preview['version'],**key,
            groups=[{'id':family['id'],'accept':[r['id'] for r in family['rows']]}]))
        adopted = slope_attributes.adopted_evidence(self.paths,committed['slopes'][0]['id'])
        self.assertEqual(len(adopted),2)
        fs = next(r for r in adopted if r['field_code']=='stability.factor')
        self.assertEqual(fs['page'],1)
        self.assertEqual(fs['item_key'],'B1')
        self.assertTrue(fs['subject_id'])
        self.assertEqual(fs['fact_scope']['scope_kind'],'local')
        self.assertEqual(fs['fact_scope']['subject']['part_raw'],'B1')
        self.assertEqual(fs['fact_scope']['scenario']['code'],'natural')
        self.assertEqual(fs['fact_scope']['symbol'],'Fs')
        self.assertEqual(fs['fact_scope']['mode'],'planar')
        self.assertEqual(fs['normalized_value'],{'value':'1.24','unit':'1'})

    def checked(self, raw, *, audited=True):
        b, g = block(text=TEXT), dossier()
        row = extract_claims({'claims':[raw]},[b],[g],'doc')['claims'][0]
        apply_review([row],dict(reviews=[dict(claim_id=row['id'],verdict='supported',reason='fixture')],additions=[]))
        compiled = attribute_contract.recognition_contract(self.paths)
        doc = dict(id='doc',groups=[g],facts=consolidate([row]),status='completed')
        if audited:
            doc['cross_group_audit'] = dict(flags=[])
        project(doc,compiled)
        return doc

    def test_field_type_ownership_scope_and_audit_cannot_be_invented(self):
        for raw in [statement(field_code=''),statement(field_code='bogus'),statement(item_key='invented'),
                    statement(subject_type='document'),statement(owner_group_id='other'),statement(stage='new'),
                    factor(role='requirement'),factor(parent_evidence=[]),factor(scenario='custom')]:
            with self.subTest(row=raw):
                doc = self.checked(raw)
                self.assertEqual(doc['facts'][0]['status'],'pending')
                self.assertTrue(doc['facts'][0]['quality_issues'])
                self.assertEqual(doc['status'],'partial')
        self.assertEqual(self.checked(factor(),audited=False)['facts'][0]['status'],'pending')

    def test_no_lexical_gate_on_structured_fields(self):
        for row in (factor(item_key='B2'),factor(symbol='Ks'),factor(condition='rainfall')):
            with self.subTest(row=row):
                self.assertEqual(self.checked(row)['facts'][0]['status'],'ok')

    def test_same_part_number_in_two_groups_cannot_transfer_a_value(self):
        second = TEXT.replace('Slope A','Slope B').replace('1.24','1.19')
        refs = [dict(block_id='p2_b1',quote=second)]
        blocks = [block(text=TEXT),block('p2_b1',second,2)]
        groups = [dossier(),dict(group('g2',['p2_b1']),name='Slope B')]
        other = factor(parent_subject='Slope B',group_ids=['g2'],owner_group_id='g2',
                       evidence=refs,parent_evidence=refs,value='1.19')
        wrong = factor(group_ids=['g1','g2'],evidence=refs,value='1.19')
        compiled = attribute_contract.recognition_contract(self.paths)
        def reviewed(raw):
            claims = extract_claims(dict(claims=raw),blocks,groups,'doc')['claims']
            apply_review(claims,dict(reviews=[dict(claim_id=c['id'],verdict='supported',reason='fixture')
                                             for c in claims],additions=[]))
            doc = dict(id='doc',groups=groups,facts=consolidate(claims),status='completed',
                       cross_group_audit=dict(flags=[]))
            project(doc,compiled)
            return doc['facts']
        first,second = reviewed([factor(),other])
        self.assertEqual((first['status'],second['status']),('ok','ok'))
        self.assertNotEqual(first['object'],second['object'])
        self.assertNotEqual(first['parent_object'],second['parent_object'])
        self.assertEqual(reviewed([wrong])[0]['status'],'pending')

    def test_review_recodes_only_the_valid_statement_and_leaves_prior_code(self):
        blocks,groups = [block(text=TEXT)],[dossier()]
        output = extract_claims(dict(claims=[statement(entity_id='spoof'),statement(field_code='@source'),
                                             statement(status='ok')]),blocks,groups,'doc')
        self.assertEqual(len(output['invalid_claims']),2)
        row, = output['claims']
        review = dict(claim_id=row['id'],verdict='supported',reason='synthetic height',
                      correction=dict(field_code='slope_height_m'))
        apply_review([row],reconcile(dict(reviews=[review],additions=[]),[row],blocks,groups,'doc'))
        self.assertEqual(row['before_evidence_review']['field_code'],'@source')
        compiled = attribute_contract.recognition_contract(self.paths)
        doc = dict(id='doc',groups=groups,facts=consolidate([row]),status='completed',
                   cross_group_audit=dict(flags=[]))
        project(doc,compiled)
        self.assertEqual(doc['facts'][0]['status'],'ok')
        self.assertEqual(doc['facts'][0]['attribute_code'],'slope_height_m')
        self.assertEqual(self.checked(statement(field_code='@gap'))['facts'][0]['status'],'pending')
