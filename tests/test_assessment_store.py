"""Read isolation and physical schemas in disposable SQLite workspaces."""
from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from slopekg.standard_assessment.store import AssessmentStore, HybridAssessmentStore


HYBRID = {'hybrid_case', 'hybrid_result', 'hybrid_review'}
STANDARD = {'assessment_case', 'assessment_result', 'review_decision', 'fact_assertion',
            'derivation_run', 'case_resolution', 'source_record', 'evidence_context', 'identity_binding'}


def schema(path):
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
        return {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}


class AssessmentStoreTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_only_write_initializes_each_independent_schema(self):
        for folder, store_type, tables, own, other in [
            ('assessment-workspace',HybridAssessmentStore,HYBRID,'hybrid_case','assessment_case'),
            ('assessment-pilot',AssessmentStore,STANDARD,'assessment_case','hybrid_case'),
            ('assessment-debug',AssessmentStore,STANDARD,'assessment_case','hybrid_case'),
        ]:
            with self.subTest(folder=folder):
                store = store_type(self.root/folder/'assessment.sqlite')
                self.assertEqual(store.rows(own),[])
                self.assertEqual(store.export(),{name:[] for name in tables})
                with self.assertRaises(KeyError):
                    store.get(own,'absent')
                self.assertFalse(store.path.parent.exists())
                with store.transaction() as db:
                    with self.assertRaises(ValueError):
                        store.put(other,dict(case_id='test'),db)
                    store.put(own,dict(case_id='test'),db)
                self.assertEqual(schema(store.path),tables)
                with self.assertRaises(ValueError):
                    store.rows(other)
                self.assertEqual(store_type(store.path).get(own,'test'),dict(case_id='test'))

    def test_mixed_previous_schema_neither_exposes_nor_removes_unrelated_records(self):
        path = self.root/'assessment.sqlite'
        old = AssessmentStore(path)
        with old.transaction() as db:
            old.put('assessment_case',dict(case_id='previous'),db)
            db.execute("CREATE TABLE unrelated(payload TEXT)")
            db.execute("INSERT INTO unrelated VALUES('protected')")
        pristine = path.read_bytes()
        current = HybridAssessmentStore(path)
        self.assertEqual(current.export(),{name:[] for name in HYBRID})
        self.assertEqual(pristine,path.read_bytes())
        with current.transaction() as db:
            current.put('hybrid_case',dict(case_id='current'),db)
        self.assertEqual(schema(path),HYBRID|STANDARD|{'unrelated'})
        self.assertEqual(set(current.export()),HYBRID)
        self.assertEqual(set(old.export()),STANDARD)
        self.assertEqual(old.get('assessment_case','previous'),dict(case_id='previous'))
        with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db:
            self.assertEqual(db.execute("SELECT payload FROM unrelated").fetchall(),[('protected',)])
