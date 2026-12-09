"""Migration exercises use synthetic bytes and isolated SQLite catalogs."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from scripts import repair_gbt40112_source as repair
from slopekg.library.source_catalog import add_alias, catalog_path, digest_file, register, resolve


class GbtSourceRepairTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        raw = self.root / 'data/rawPDF'
        raw.mkdir(parents=True)
        self.old_path = raw / 'old.pdf'
        self.old_path.write_bytes(b'old frozen standard')
        self.old = register(self.root, self.old_path)
        self.new_path = raw / 'current.pdf'
        self.new_path.write_bytes(b'current standard')
        self.new = register(self.root, self.new_path)
        self.spec = {
            'old_id': self.old['source_document_id'], 'old_sha': self.old['source_sha256'],
            'new_id': self.new['source_document_id'], 'new_sha': self.new['source_sha256'],
            'origin': 'outputs/historical.pdf', 'destination': 'data/rawPDF/history/frozen.pdf',
            'old_location': 'data/rawPDF/old.pdf', 'new_location': 'data/rawPDF/current.pdf',
            'manifests': ['history/first.json', 'history/second.json'],
        }
        self.origin = self.root / self.spec['origin']
        self.origin.parent.mkdir()
        self.old_path.rename(self.origin)
        with closing(sqlite3.connect(catalog_path(self.root))) as db, db:
            db.execute('DELETE FROM aliases WHERE document_id=?', (self.spec['old_id'],))
            db.execute('INSERT INTO legacy_ids VALUES (?,?)', (self.spec['old_id'], 'old-basic-id'))
        for alias in (self.spec['old_location'], str(self.old_path)):
            add_alias(self.root, self.new, alias)
        self.destination = self.root / self.spec['destination']
        for name in self.spec['manifests']:
            path = self.root / name
            path.parent.mkdir(exist_ok=True)
            path.write_text(json.dumps({'files': [{**self.old, 'old_path': self.spec['old_location'],
                                                   'new_path': self.spec['old_location']}]}), encoding='utf-8')
        self.frozen = self.root / repair.PROTECTED_FILES[0]
        self.frozen.parent.mkdir(parents=True, exist_ok=True)
        self.frozen.write_text('frozen rule content', encoding='utf-8')

    def state(self):
        with closing(sqlite3.connect(catalog_path(self.root))) as db:
            return repair._state(db, self.spec)

    def change(self, forward=True):
        return repair.change(self.root, forward=forward, spec=self.spec)

    def test_preflight_is_read_only_and_apply_is_idempotent_and_reversible(self):
        before = self.state()
        db_hash = digest_file(catalog_path(self.root))
        plan = repair.prepare(self.root, self.spec)
        self.assertEqual(repair.inspect(self.root, plan, self.spec), {'catalog': 'before', 'file': 'origin'})
        self.assertEqual(digest_file(catalog_path(self.root)), db_hash)
        self.assertFalse((self.root / repair.RECEIPT).exists())
        result = self.change()
        self.assertTrue(result['changed'])
        self.assertFalse(self.origin.exists())
        self.assertEqual(digest_file(self.destination), self.spec['old_sha'])
        self.assertEqual(self.state(), plan['after'])
        self.assertEqual(resolve(self.root, self.spec['old_location'], sha256=self.spec['old_sha']), self.destination)
        self.assertEqual(resolve(self.root, self.spec['old_location'], sha256=self.spec['new_sha']), self.new_path)
        self.assertEqual(resolve(self.root, self.new), self.new_path)
        self.assertEqual(resolve(self.root, self.old), self.destination)
        with self.assertRaises(ValueError):
            resolve(self.root, self.spec['old_location'])
        receipt_hash = digest_file(self.root / repair.RECEIPT)
        db_hash = digest_file(catalog_path(self.root))
        self.assertFalse(self.change()['changed'])
        self.assertEqual(digest_file(self.root / repair.RECEIPT), receipt_hash)
        self.assertEqual(digest_file(catalog_path(self.root)), db_hash)
        self.assertTrue(self.change(False)['changed'])
        self.assertEqual(self.state(), before)
        self.assertTrue(self.origin.exists())
        self.assertFalse(self.destination.exists())
        self.assertFalse(self.change(False)['changed'])
        self.assertTrue(self.change()['changed'])
        self.assertEqual(self.frozen.read_text(encoding='utf-8'), 'frozen rule content')

    def test_sql_failure_restores_file_and_all_catalog_rows(self):
        before = self.state()
        with patch.object(repair, '_write_catalog', side_effect=sqlite3.OperationalError('injected failure')):
            with self.assertRaises(sqlite3.OperationalError):
                self.change()
        self.assertTrue(self.origin.exists())
        self.assertFalse(self.destination.exists())
        self.assertEqual(self.state(), before)
        self.assertTrue(self.change()['changed'])

    def test_interrupted_move_resumes_without_copy_or_new_identity(self):
        before = self.state()
        real_move = repair._move

        def interrupt(source, destination):
            real_move(source, destination)
            raise KeyboardInterrupt('simulated process interruption after rename')

        with patch.object(repair, '_move', side_effect=interrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.change()
        self.assertEqual(self.state(), before)
        self.assertFalse(self.origin.exists())
        self.assertTrue(self.destination.exists())
        self.assertTrue(self.change()['changed'])
        self.assertEqual(len(self.state()['versions']), 2)

    def test_interrupted_receipt_after_commit_is_recovered(self):
        real_save = repair._save

        def interrupt(path, plan):
            if plan['status'] == 'applied':
                raise KeyboardInterrupt('simulated process interruption after commit')
            real_save(path, plan)

        with patch.object(repair, '_save', side_effect=interrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.change()
        result = self.change()
        self.assertFalse(result['changed'])
        self.assertEqual(result['status'], 'applied')
        self.assertEqual(json.loads((self.root / repair.RECEIPT).read_text(encoding='utf-8'))['status'], 'applied')

    def test_rollback_rejects_later_catalog_changes(self):
        self.change()
        add_alias(self.root, self.new, 'data/rawPDF/later-alias.pdf')
        state = self.state()
        with self.assertRaises(ValueError):
            self.change(False)
        self.assertEqual(self.state(), state)
        self.assertTrue(self.destination.exists())

    def test_prepared_receipt_cannot_overlook_third_identity_on_shared_alias(self):
        plan = repair.prepare(self.root, self.spec)
        repair._save(self.root / repair.RECEIPT, plan)
        other_path = self.new_path.with_name('third.pdf')
        other_path.write_bytes(b'unrelated source')
        other = register(self.root, other_path)
        add_alias(self.root, other, self.spec['old_location'])
        with self.assertRaises(ValueError):
            self.change()
        self.assertTrue(self.origin.exists())
        self.assertFalse(self.destination.exists())

    def test_wrong_hash_existing_destination_or_escape_never_moves(self):
        self.new_path.write_bytes(b'changed current source')
        with self.assertRaises(ValueError):
            repair.prepare(self.root, self.spec)
        self.new_path.write_bytes(b'current standard')
        self.destination.parent.mkdir(parents=True)
        self.destination.write_bytes(b'occupied target')
        with self.assertRaises(ValueError):
            repair.prepare(self.root, self.spec)
        self.destination.unlink()
        invalid = {**self.spec, 'destination': '../outside.pdf'}
        with self.assertRaises(ValueError):
            repair.prepare(self.root, invalid)
        self.assertTrue(self.origin.exists())

    def test_frozen_rule_and_old_case_changes_stop_resume(self):
        case_db = self.root / repair.PROTECTED_DATABASES[0]
        case_db.parent.mkdir(parents=True)
        with closing(sqlite3.connect(case_db)) as db, db:
            db.execute('CREATE TABLE hybrid_case(record_id TEXT PRIMARY KEY,payload TEXT)')
            db.execute('INSERT INTO hybrid_case VALUES (?,?)', ('old-case', '{"frozen":true}'))
        plan = repair.prepare(self.root, self.spec)
        self.frozen.write_text('unexpected rewrite', encoding='utf-8')
        with self.assertRaises(ValueError):
            repair.inspect(self.root, plan, self.spec)
        self.frozen.write_text('frozen rule content', encoding='utf-8')
        with closing(sqlite3.connect(case_db)) as db, db:
            db.execute('UPDATE hybrid_case SET payload=?', ('{"frozen":false}',))
        with self.assertRaises(ValueError):
            repair.inspect(self.root, plan, self.spec)
        self.assertTrue(self.origin.exists())


if __name__ == '__main__':
    unittest.main()
