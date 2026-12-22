"""Read a slope dossier and the associated original documents without writing to the archive."""
from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import re

import fitz

from ..library import attribute_journal, slope_attributes as attrs, slope_library as library
from ..models.prompts import Analysis
from ..monitoring import inspection_history, monitoring
from ..recognition.recognition_scope import normalized_box
from .professional_archive import _reader


def _empty(slope):
    return dict(slope=slope, subjects=[], rows=[], documents=[], recognition=[], reports=[],
                gaps=[], pending=[], monitoring=[], inspections=[], issues=[])


def _series(catalog, sid):
    site = catalog.get('site') or {}
    for row in catalog['series']:
        owners = {item.get('slope_id') for item in (site, row)} - {None, ''}
        if owners == {sid}:
            yield dict(row, site=site, batch_id=catalog['batch_id'], risk_eligible=catalog.get('risk_eligible'))


class SourceBook:
    """One read-only archive snapshot. Document IDs are content hashes, never input paths."""

    def __init__(self, paths, slope_id):
        self._files = {}
        self._paths = paths
        with _reader(paths) as db:
            if db is None or not slope_id:
                raise KeyError('找不到边坡档案')
            inputs = library.DetailInputs(db, paths)
            detail = library.detail(paths, slope_id=slope_id, db=db, inputs=inputs)
            if not detail['slope']:
                raise KeyError('找不到边坡档案')
            data = self._data = _empty(detail['slope'])
            with attrs.PdfChecks(paths, db=db) as checks:
                view = attrs._view(paths, detail, attrs._stored(db, slope_id), inputs.compiled, checks)
                attribute_journal.attach(db, view)
                data.update(subjects=detail['subjects'], rows=view['adopted_records'], version=view['version'],
                            pending=[r for r in view['records'] if r['status'] != 'adopted'
                                     or r['entry_kind'] != 'dossier'])
                snapshots = {}
                for binding in detail['sources']:
                    key = binding['snapshot_id']
                    snapshots.setdefault(key, {})[binding['id']] = binding
                docs = {}
                for key, bindings in snapshots.items():
                    sha = next(iter(bindings.values()))['source_hash']
                    snap = inputs.snapshot(db, key, False)
                    if sha not in docs:
                        doc = docs[sha] = dict(id=sha, label=snap['name'], pages=0, snapshots=[])
                        try:
                            doc['pages'] = len(checks.document(sha))
                            self._files[sha] = checks.source(sha)
                        except ValueError as exc:
                            data['issues'].append(f"{snap['name']}：{exc}")
                    docs[sha]['snapshots'].append(dict(id=key, run_id=snap['run_id'], route=snap['route'],
                        selected_pages=snap['selected_pages'], document_date=snap['document_date'],
                        figures=snap['figures'], errors=snap['errors']))
                    _recognition(data, db, key, sha, bindings)
                    _report(data, paths, key, snap)
                data['documents'] = list(docs.values())
        self._observations()

    @classmethod
    def from_pdf(cls, path, name):
        """For blind tests only. The caller supplies a local PDF outside the archive."""
        path = Path(path).resolve(strict=True)
        sha = library.file_hash(path)
        book = cls.__new__(cls)
        book._paths = None
        book._files = {sha: path}
        book._data = _empty(dict(id='pdf-' + sha, name=name))
        with fitz.open(path) as doc:
            if not doc.is_pdf or doc.needs_pass:
                raise ValueError('请提供可读取的 PDF')
            book._data['documents'].append(dict(id=sha, label=path.name, pages=len(doc), snapshots=[]))
        book._data['version'] = sha
        return book

    def context(self):
        return self._data

    def _open(self, doc_id, page):
        path = self._files.get(doc_id)
        if path is None:
            raise KeyError('本次资料中没有可用的该原件')
        if library.file_hash(path) != doc_id:
            raise ValueError(Analysis.CHANGED_SOURCE)
        doc = fitz.open(path)
        if type(page) is not int or not 1 <= page <= len(doc):
            doc.close()
            raise ValueError(Analysis.PHYSICAL_PAGE)
        return doc

    def text(self, doc_id, page):
        with self._open(doc_id, page) as doc:
            return doc[page-1].get_text()

    def page(self, doc_id, page, box=None):
        with self._open(doc_id, page) as doc:
            p = doc[page-1]
            rect = p.rect
            if box is not None:
                if not normalized_box(box):
                    raise ValueError(Analysis.NORMALIZED_CROP)
                rect = fitz.Rect(box[0]*rect.width, box[1]*rect.height, box[2]*rect.width, box[3]*rect.height)
            scale = min(8, 2200 / max(rect.width, rect.height))
            pix = p.get_pixmap(matrix=fitz.Matrix(scale, scale), clip=rect, alpha=False)
            return pix.tobytes('jpeg', jpg_quality=90)

    def _observations(self):
        sid = self._data['slope']['id']
        try:
            catalog = monitoring.monitoring_catalog(self._paths)
            self._data['monitoring'] = list(_series(catalog, sid))
        except (OSError, ValueError, KeyError) as exc:
            self._data['issues'].append('监测目录不可用：' + str(exc))
        try:
            catalog = inspection_history.history_catalog(self._paths)
            if catalog.get('events_file'):
                events = self._paths.inspection_history_dir / catalog['events_file']
                self._data['inspections'] = [
                    row for row in json.loads(events.read_text('utf-8-sig'))['rows']
                    if row.get('asset_type') == '边坡' and row.get('slope_id') == sid
                ]
        except (OSError, ValueError, KeyError) as exc:
            self._data['issues'].append('巡查记录不可用：' + str(exc))

    def monitoring(self, series_id):
        series = next((row for row in self._data['monitoring'] if row['id'] == series_id), None)
        if not series:
            raise KeyError('该监测序列未关联到本坡')
        catalog = monitoring.monitoring_catalog(self._paths)
        if series not in _series(catalog, self._data['slope']['id']):
            raise ValueError(Analysis.CHANGED_MONITORING)
        with closing(monitoring._connection(catalog, self._paths)) as db:
            return [json.loads(row[0]) for row in db.execute(
                'SELECT payload FROM observations WHERE series_id=? ORDER BY stamp,source_row', (series_id,))]

    def comparisons(self):
        from .analysis_stability import compare
        return compare(self._data)


def _recognition(data, db, key, sha, bindings):
    used = {}
    for row in data['rows']:
        for ref in [row.get('candidate_reference') or {}, *row.get('supporting_sources', [])]:
            if ref.get('snapshot_id') == key and 'fact_index' in ref and 'binding_id' in ref:
                used[ref['binding_id'], ref['fact_index']] = row
    # Unassigned excerpts can explain a missing value but are not adopted facts of this slope.
    entries = db.execute('''SELECT r.binding_id,r.payload,b.label,b.slope_id,b.subject_id
        FROM records r JOIN bindings b ON b.id=r.binding_id
        WHERE r.snapshot_id=? AND (b.slope_id=? OR b.slope_id IS NULL) ORDER BY b.label,b.id''',
                         (key, data['slope']['id']))
    for entry in entries:
        obj = json.loads(entry['payload'])
        binding_id = entry['binding_id']
        binding = bindings.get(binding_id, {})
        for index, fact in enumerate(obj['facts']):
            adopted = used.get((binding_id, index))
            if adopted:
                _measurement_scope(adopted, fact['raw'], key, binding_id, index)
            row = dict(document_id=sha, snapshot_id=key, binding_id=binding_id, fact_index=index,
                       object_label=entry['label'], subject_id=entry['subject_id'],
                       slope_id=entry['slope_id'], identity_ready=binding.get('identity_ready', False),
                       identity_issues=binding.get('identity_issues', []),
                       adopted_record_id=adopted['record_id'] if adopted else None, **fact)
            data['recognition'].append(row)
            if fact.get('attribute_mapping_status') == 'gap' or fact['raw'].get('field_code') == '@gap':
                data['gaps'].append(row)


def _measurement_scope(adopted, raw, snapshot, binding, index):
    """Read the explicit measurement type from the exact adopted source, never a supporting quote."""
    if adopted['field_code'] != 'monitoring.measurement':
        return
    scope = adopted['fact_scope']
    ref = adopted.get('candidate_reference') or {}
    if (scope.get('measurement') or adopted['source'].get('kind') != 'document_excerpt'
            or (ref.get('snapshot_id'), ref.get('binding_id'), ref.get('fact_index')) != (snapshot, binding, index)
            or raw.get('field_code') != adopted['field_code'] or raw.get('value') != adopted['raw_value']
            or raw.get('unit') != adopted['unit'] or raw.get('time') != scope['observation_time']['raw']):
        return
    fields = raw.get('measurement') or raw
    if isinstance(fields, dict) and fields.get('type'):
        scope['measurement'] = {k: fields[k] for k in ('metric', 'type', 'basis', 'direction', 'datum', 'start')
                                if isinstance(fields.get(k), str) and fields[k]}


def _matching_doc(run, key, snap):
    for doc in run.get('documents', []):
        if (doc.get('id') == snap['document_id'] and doc.get('source_sha256') == snap['source_sha256']
                and library._snapshot_key(run, doc, snap['route'], snap['run_id']) == key):
            return doc
    return None


def _report(data, paths, key, snap):
    rid, sha = snap['run_id'], snap['source_sha256']
    if snap['route'] == 'document':
        # The Document workflow keeps transcriptions in JSON, including runs moved to history.
        root = (paths.output_dir / 'document-recognition').resolve()
        for path in (root/'run.json', *(root/'history').glob('*.json')):
            if not path.is_file() or not path.resolve().is_relative_to(root):
                continue
            try:
                run = json.loads(path.read_text('utf-8-sig'))
                doc = _matching_doc(run, key, snap) if library.run_key(run) == rid else None
                if not doc:
                    continue
                lines = []
                for p in doc.get('pages', []):
                    lines.append(Analysis.TRANSCRIPT_PAGE.format(page=p['page'], caption=p.get('caption') or ''))
                    lines.extend(block['text'] for block in p.get('blocks', []))
                    if p.get('unread_regions'):
                        lines.append(Analysis.UNREAD_REGIONS + json.dumps(p['unread_regions'], ensure_ascii=False))
                if lines:
                    data['reports'].append(dict(document_id=sha, run_id=rid, text='\n'.join(lines), scope='整读转录'))
                return
            except (KeyError, OSError, ValueError, TypeError):
                continue
        return
    if snap['route'] != 'agent':
        return
    if not re.fullmatch('agent-[a-zA-Z0-9-]+', rid):
        data['issues'].append('无法定位识别任务 ' + str(rid))
        return
    root = (paths.output_dir / 'agent-recognition/runs').resolve()
    folder = root / rid
    try:
        runfile = (folder / 'run.json').resolve()
        report = (folder / 'workspace/outputs/report.md').resolve()
        if not runfile.is_relative_to(root) or not report.is_relative_to(root):
            raise ValueError('识别报告路径不属于任务目录')
        run = json.loads(runfile.read_text('utf-8-sig'))
        if run['run_id'] != rid or not _matching_doc(run, key, snap):
            raise ValueError('识别任务与档案原件不匹配')
        if not any(r['run_id'] == rid for r in data['reports']):
            text = report.read_text('utf-8-sig')
            for name, label in Analysis.UNASSIGNED.items():
                if run.get(name):
                    text += '\n' + label + Analysis.CHECK_OWNERSHIP + json.dumps(run[name], ensure_ascii=False)
            data['reports'].append(dict(document_id=sha, run_id=rid, text=text, scope='全任务识别报告，可能包含其他工点'))
    except (KeyError, OSError, ValueError, TypeError):
        data['issues'].append(Analysis.REPORT_UNAVAILABLE.format(name=snap['name']))
