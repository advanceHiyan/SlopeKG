"""Legacy SDK compaction preserves original events and refuses uncertain inputs."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts.compact_sdk_results import compact_result


class SdkResultCompactionTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.run = self.root / 'run'
        self.control = self.run / 'control'
        self.control.mkdir(parents=True)
        self.run_file = self.run / 'run.json'
        self.run_file.write_text(json.dumps({'processing_status': 'partial', 'finished_at': '2026-01-01'}), encoding='utf-8')
        event = {'type': 'assistant/message', 'data': {'text': '完整原文' * 100}}
        self.notifications = [{'method': 'session.event', 'params': {'sessionId': 's1', 'event': event}},
                              {'method': 'session.status', 'params': {'status': 'idle'}}]
        self.result = {'sessionId': 's1', 'finalResponse': '最终结果', 'other': {'keep': True},
                       'events': [event], 'notifications': self.notifications}
        self.path = self.control / 'sdk_result.json'
        self.path.write_text(json.dumps(self.result, ensure_ascii=False), encoding='utf-8')
        self.events_path = self.control / 'events.jsonl'
        self.events_path.write_text('\n'.join(json.dumps(n, ensure_ascii=False) for n in self.notifications) + '\n', encoding='utf-8')

    def test_preview_leaves_both_files_unchanged(self):
        original, events = self.path.read_bytes(), self.events_path.read_bytes()
        result = compact_result(self.path, root=self.root)
        self.assertEqual(result['status'], 'preview')
        self.assertGreater(result['saved_bytes'], 0)
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(self.events_path.read_bytes(), events)

    def test_compaction_preserves_unique_fields_and_exact_event_log(self):
        events = self.events_path.read_bytes()
        compact_result(self.path, root=self.root, apply=True)
        actual = json.loads(self.path.read_text(encoding='utf-8'))
        self.assertEqual({k: actual[k] for k in ('sessionId', 'finalResponse', 'other')},
                         {k: self.result[k] for k in ('sessionId', 'finalResponse', 'other')})
        self.assertNotIn('events', actual)
        self.assertNotIn('notifications', actual)
        self.assertEqual(actual['event_log']['sha256'], hashlib.sha256(events).hexdigest())
        self.assertEqual(self.events_path.read_bytes(), events)
        self.assertEqual(compact_result(self.path, root=self.root, apply=True)['status'], 'already_compact')

    def test_equal_counts_with_different_notification_are_rejected(self):
        self.notifications[1]['params']['status'] = 'busy'
        self.events_path.write_text('\n'.join(json.dumps(n) for n in self.notifications), encoding='utf-8')
        original = self.path.read_bytes()
        with self.assertRaisesRegex(ValueError, '内容不同'):
            compact_result(self.path, root=self.root, apply=True)
        self.assertEqual(self.path.read_bytes(), original)

    def test_result_event_cannot_be_dropped_when_notification_differs(self):
        self.result['events'] = [{'type': 'unique-event'}]
        self.path.write_text(json.dumps(self.result), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, '事件内容不同'):
            compact_result(self.path, root=self.root, apply=True)

    def test_json_boolean_and_number_are_not_considered_equivalent(self):
        self.notifications[1]['params']['status'] = True
        self.events_path.write_text('\n'.join(json.dumps(n) for n in self.notifications), encoding='utf-8')
        self.result['notifications'][1]['params']['status'] = 1
        self.path.write_text(json.dumps(self.result), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, '内容不同'):
            compact_result(self.path, root=self.root, apply=True)

    def test_missing_or_extra_log_events_are_rejected(self):
        self.events_path.write_text(json.dumps(self.notifications[0]), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, '数量不一致'):
            compact_result(self.path, root=self.root, apply=True)

    def test_duplicate_json_keys_are_not_silently_discarded(self):
        self.path.write_text('{"finalResponse":"first","finalResponse":"second"}', encoding='utf-8')
        original = self.path.read_bytes()
        with self.assertRaisesRegex(ValueError, '重复字段'):
            compact_result(self.path, root=self.root, apply=True)
        self.assertEqual(self.path.read_bytes(), original)

    def test_active_unknown_or_unfinished_run_is_rejected(self):
        for state in ({'processing_status': 'running', 'finished_at': 'old'},
                      {'processing_status': 'unknown', 'finished_at': 'old'},
                      {'processing_status': 'completed'}):
            with self.subTest(state=state):
                self.run_file.write_text(json.dumps(state), encoding='utf-8')
                with self.assertRaisesRegex(ValueError, '尚未确认结束'):
                    compact_result(self.path, root=self.root, apply=True)

    def test_files_changed_during_validation_are_not_replaced(self):
        from scripts import compact_sdk_results
        original_stamp = compact_sdk_results._stamp
        calls = 0

        def changing_stamp(path):
            nonlocal calls
            calls += 1
            value = original_stamp(path)
            return (value[0] + 1, *value[1:]) if calls > 3 else value

        original = self.path.read_bytes()
        with patch.object(compact_sdk_results, '_stamp', side_effect=changing_stamp):
            with self.assertRaisesRegex(ValueError, '发生变化'):
                compact_result(self.path, root=self.root, apply=True)
        self.assertEqual(self.path.read_bytes(), original)
        self.assertFalse(list(self.control.glob('.sdk-result-*')))

    def test_project_escape_and_evaluation_paths_are_rejected(self):
        with self.assertRaisesRegex(ValueError, '项目内'):
            compact_result(self.path, root=self.root / 'other')
        with self.assertRaisesRegex(ValueError, '独立验收'):
            compact_result(self.root / '.private/evaluation/sealed_holdout/control/sdk_result.json', root=self.root)


if __name__ == '__main__':
    unittest.main()
