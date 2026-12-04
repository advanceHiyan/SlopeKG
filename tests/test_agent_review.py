"""Versioned ownership review and fail-closed handoff using isolated sources."""
import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from slopekg.agent_gateway import dump
from slopekg.agent_pipeline import sha
from slopekg.agent_review import save_review, review_state
from slopekg.agent_service import select_run, intake_assessments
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
        objects = [{'id': 'o'+name, 'document_id': name, 'name': name, 'parent_object': '', 'relations': []}]
        docs.append({'id': name, 'name': source.name, 'path': str(source), 'source_sha256': sha(source),
            'selection': {'selected_pages': [1]}, 'objects': objects, 'facts': []})
        entries.append({'document_id': name, 'original_filename': source.name, 'original_source_sha256': sha(source),
            'selected_physical_pages': [1], 'files': [{'kind': 'source_page_image', 'physical_page': 1,
                'path': 'inputs/'+image.name, 'sha256': sha(image)}]})
        calls.append({'tool': 'view_image', 'status': 'ok', 'args': {'path': 'inputs/'+image.name}})
    facts = [{'id': 'f', 'document_id': 'a', 'object': 'ob', 'parent_object': '',
        'field': 'height', 'value': '10', 'unit': 'm', 'condition': '', 'role': 'observed',
        'evidence': {'physical_page': 1, 'quote': 'slope 10 m', 'locator': 'row 1'}, 'status': 'ok', 'uncertainty': ''}]
    docs[0]['facts'] = [{**f, 'status': 'pending', 'model_status': 'ok'} for f in facts]
    run = {'run_id': run_id, 'run_directory': str(folder), 'recognizer': 'agent',
        'workflow': 'recognition_to_library', 'processing_status': 'partial', 'documents': docs,
        'summary': {'facts': 1}, 'errors': ['Fact/object document mismatch: f']}
    dump(folder / 'run.json', run)
    dump(workspace / 'manifest.json', {'documents': entries, 'workflow': 'recognition_to_library'})
    dump(workspace / 'outputs/objects.json', {'objects': [o for d in docs for o in d['objects']]})
    dump(workspace / 'outputs/coverage.json', {'pages': [{'document_id': n, 'physical_page': 1, 'status': 'complete', 'remaining': []} for n in ('a', 'b')]})
    dump(workspace / 'outputs/figures.json', {'figures': []})
    (workspace / 'outputs/facts.jsonl').write_text('\n'.join(json.dumps(f) for f in facts), encoding='utf-8')
    (workspace / 'outputs/report.md').write_text('Synthetic report', encoding='utf-8')
    dump(folder / 'control/sdk-completion.json', {'schema_version': 1, 'session_id': run_id, 'status': 'completed'})
    (folder / 'control/tool_calls.jsonl').write_text('\n'.join(json.dumps(c) for c in calls), encoding='utf-8')
    return paths, folder, run


def request(run, revision=0, action='assign'):
    change = {'fact_id': 'f', 'action': action}
    if action == 'assign': change['parts'] = [{'object': 'oa', 'evidence_indices': [0]}]
    return {'run_id': run['run_id'], 'expected_revision': revision, 'reviewer': 'Fixture reviewer',
            'reason': 'Checked original page', 'changes': [change]}


class CandidateReviewTests(unittest.TestCase):
    def test_old_zero_count_result_is_recovered_read_only(self):
        with TemporaryDirectory() as temp:
            paths, root, run = fixture(Path(temp))
            for doc in run['documents']:
                doc.update(facts=[], objects=[])
            run['summary'] = {'facts': 0, 'objects': 0}
            dump(root/'run.json', run)
            (root/'workspace/outputs/report.md').unlink()
            original = sha(root/'run.json')
            recovered = select_run(paths, run['run_id'])
            self.assertEqual(recovered['summary']['facts'], 1)
            self.assertEqual(recovered['summary']['objects'], 2)
            self.assertFalse(recovered['handoff_ready'])
            self.assertEqual(original, sha(root/'run.json'))
            self.assertFalse((root/'control/candidate-reviews').exists())

    def test_revision_change_between_intake_and_snapshot_is_rejected(self):
        from tests.test_agent_assessment import AgentAssessmentTests
        from slopekg.standard_assessment import agent_bridge
        from slopekg.debug_history import save_snapshot
        case = AgentAssessmentTests('test_agent_submit_is_idempotent_and_frozen')
        case.setUp()
        self.addCleanup(case.doCleanups)
        def changed(*args, **kwargs):
            fact_id = case.agent_run['documents'][0]['facts'][0]['id']
            save_review(case.paths, {'run_id': case.agent_run['run_id'], 'expected_revision': 0,
                'reviewer': 'Concurrent reviewer', 'reason': 'Synthetic concurrent review',
                'changes': [{'fact_id': fact_id, 'action': 'assign',
                             'parts': [{'object': 's1', 'evidence_indices': [0]}]}]})
            return save_snapshot(*args, **kwargs)
        with patch('slopekg.debug_history.save_snapshot', side_effect=changed):
            with self.assertRaisesRegex(ValueError, '版本.*变化'):
                agent_bridge.submit(case.paths, {**case.req, 'expected_candidate_revision': 0})
        self.assertEqual(list((case.paths.output_dir/'assessment-debug/intake').glob('*.json')), [])

    def test_new_review_creates_new_assessment_without_rewriting_old_snapshot(self):
        from tests.test_agent_assessment import AgentAssessmentTests
        from slopekg.standard_assessment import agent_bridge, debug_flow
        case = AgentAssessmentTests('test_agent_submit_is_idempotent_and_frozen')
        case.setUp()
        self.addCleanup(case.doCleanups)
        first = agent_bridge.submit(case.paths, case.req)
        old_id = first['cases'][0]['case_id']
        frozen = json.dumps(debug_flow.flow(case.paths, old_id), sort_keys=True, ensure_ascii=False)
        fact_id = case.agent_run['documents'][0]['facts'][0]['id']
        save_review(case.paths, {'run_id': case.agent_run['run_id'], 'expected_revision': 0,
            'reviewer': 'Synthetic reviewer', 'reason': 'Original object verified',
            'changes': [{'fact_id': fact_id, 'action': 'assign', 'parts': [{'object': 's1', 'evidence_indices': [0]}]}]})
        second = agent_bridge.submit(case.paths, case.req)
        self.assertNotEqual(old_id, second['cases'][0]['case_id'])
        self.assertEqual(frozen, json.dumps(debug_flow.flow(case.paths, old_id), sort_keys=True, ensure_ascii=False))

    def test_correct_refresh_and_new_library_snapshot_without_mutating_original(self):
        with TemporaryDirectory() as temp:
            paths, root, run = fixture(Path(temp))
            files = [root/'run.json', root/'workspace/outputs/facts.jsonl']
            before = [sha(p) for p in files]
            self.assertFalse(review_state(paths, run['run_id'])['validation']['valid'])
            result = save_review(paths, request(run))
            self.assertTrue(result['handoff_ready'], result['validation']['errors'])
            fresh = select_run(paths, run['run_id'])
            self.assertEqual(fresh['processing_status'], 'partial')
            self.assertEqual(fresh['documents'][0]['facts'][0]['object'], 'oa')
            self.assertEqual(fresh['candidate_review']['revision'], 1)
            saved = intake_assessments(paths, run['run_id'], 1)
            self.assertEqual(saved['status'], 'stored', saved)
            with self.assertRaisesRegex(ValueError, '版本'):
                intake_assessments(paths, run['run_id'], 0)
            self.assertEqual(before, [sha(p) for p in files])

    def test_stale_version_and_tampered_source_fail_closed(self):
        with TemporaryDirectory() as temp:
            paths, root, run = fixture(Path(temp))
            save_review(paths, request(run))
            with self.assertRaisesRegex(ValueError, '版本'):
                save_review(paths, request(run))
            with (paths.raw_dir/'a.pdf').open('ab') as stream: stream.write(b'changed')
            self.assertFalse(review_state(paths, run['run_id'])['handoff_ready'])
            with self.assertRaisesRegex(ValueError, '校验'):
                intake_assessments(paths, run['run_id'], 1)

    def test_manual_review_does_not_turn_error_idle_into_completion(self):
        with TemporaryDirectory() as temp:
            paths, root, run = fixture(Path(temp))
            dump(root/'control/sdk-completion.json', {'schema_version': 1, 'session_id': run['run_id'], 'status': 'failed'})
            result = save_review(paths, request(run))
            self.assertFalse(result['handoff_ready'])
            self.assertTrue(any('会话' in e for e in result['validation']['errors']))

    def test_legacy_completed_label_alone_does_not_authorize_handoff(self):
        with TemporaryDirectory() as temp:
            paths, root, run = fixture(Path(temp))
            run['processing_status'] = 'completed'
            dump(root/'run.json', run)
            dump(root/'control/sdk-completion.json', {'schema_version': 1, 'session_id': run['run_id'], 'status': 'failed'})
            with self.assertRaisesRegex(ValueError, '校验'):
                intake_assessments(paths, run['run_id'])

    def test_defer_is_explicit_and_reversible_only_by_new_review(self):
        with TemporaryDirectory() as temp:
            paths, root, run = fixture(Path(temp))
            deferred = save_review(paths, request(run, action='defer'))
            self.assertTrue(deferred['handoff_ready'])
            self.assertEqual(deferred['validation']['deferred'], 1)
            fresh = select_run(paths, run['run_id'])
            self.assertEqual(fresh['documents'][0]['facts'][0]['review_disposition'], 'deferred')
            restored = save_review(paths, request(run, revision=1))
            self.assertEqual(restored['revision'], 2)
            self.assertEqual(restored['validation']['deferred'], 0)
            self.assertEqual(len(restored['history']), 2)

    def test_cross_document_split_preserves_all_evidence_and_links(self):
        with TemporaryDirectory() as temp:
            paths, root, run = fixture(Path(temp))
            target = root/'workspace/outputs/facts.jsonl'
            fact = json.loads(target.read_text())
            fact['evidence'] = [dict(fact['evidence'], document_id='a'), dict(fact['evidence'], document_id='b')]
            target.write_text(json.dumps(fact), encoding='utf-8')
            body = request(run)
            body['changes'][0]['parts'] = [
                {'object': 'oa', 'evidence_indices': [0], 'field': 'reference', 'value': 'slope 10 m'},
                {'object': 'ob', 'evidence_indices': [1], 'field': 'height', 'value': '10'}]
            result = save_review(paths, body)
            self.assertTrue(result['handoff_ready'], result)
            fresh = select_run(paths, run['run_id'])
            facts = [f for d in fresh['documents'] for f in d['facts']]
            self.assertEqual({f['document_id'] for f in facts}, {'a', 'b'})
            self.assertEqual({f['derived_from_fact_id'] for f in facts}, {'f'})
            self.assertEqual([f['evidence'][0]['quote'] for f in facts], ['slope 10 m']*2)

    def test_evidence_cannot_be_dropped_or_fabricated(self):
        with TemporaryDirectory() as temp:
            paths, root, run = fixture(Path(temp))
            body = request(run)
            body['changes'][0]['parts'][0]['evidence_indices'] = [0, 0]
            with self.assertRaisesRegex(ValueError, '完整保留'):
                save_review(paths, body)
            body['changes'][0]['parts'][0]['evidence_indices'] = [5]
            with self.assertRaises(ValueError): save_review(paths, body)


if __name__ == '__main__':
    unittest.main()
