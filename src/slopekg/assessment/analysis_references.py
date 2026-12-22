"""Read-only material index for a single analysis. References are local to that report."""
from functools import lru_cache
import hashlib
import re
import xml.etree.ElementTree as ET
from zipfile import ZipFile

import fitz

from ..models.prompts import Analysis
from .analysis_api import compact
from .analysis_stability import object_label
from . import professional_rules


def _text(element):
    return ''.join((t.text or '') if t.tag.endswith('}t') else
                   next(iter(t.attrib.values()), '') if t.tag.endswith('}chr') else ''
                   for t in element.iter())


def _office(path):
    with ZipFile(path) as archive:
        if path.suffix == '.pptx':
            slides = [p for p in archive.namelist() if re.fullmatch(r'ppt/slides/slide\d+\.xml', p)]
            return [(_text(ET.fromstring(archive.read(p))), archive.read(f'ppt/media/image{i}.png')
                     if f'ppt/media/image{i}.png' in archive.namelist() else None)
                    for i, p in enumerate(sorted(slides, key=lambda s: int(re.search(r'\d+', s)[0])), 1)]
        body = ET.fromstring(archive.read('word/document.xml')).find('{*}body')
        parts = []
        for e in body:
            if e.tag.endswith('}tbl'):
                for i, row in enumerate(e.findall('{*}tr'), 1):
                    parts.append(f'行{i} ' + ' | '.join(_text(c) for c in row.findall('{*}tc')))
            elif _text(e):
                parts.append(_text(e))
        return [('\n'.join(parts), None)]


@lru_cache(maxsize=60)
def _meta(path, stamp, size):
    with path.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    if path.suffix == '.pdf':
        with fitz.open(path) as doc:
            return digest, len(doc), None
    if path.suffix in ('.pptx', '.docx'):
        pages = _office(path)
    elif path.suffix == '.svg':
        pages = [('\n'.join(''.join(t.itertext()) for t in ET.parse(path).findall('.//{*}text')), None)]
    else:
        pages = [(path.read_text('utf-8-sig'), None)]
    return digest, len(pages), pages


def rule_files(paths):
    root = paths.raw_dir / '02_规则来源'
    for folder in (root, root/'互联网下载'):
        for path in sorted(folder.glob('*')):
            if folder != root and path.suffix.lower() != '.pdf':
                continue  # The download log is not an expert rule.
            if path.suffix.lower() not in ('.docx', '.pptx', '.svg', '.pdf', '.md') or path.name.startswith('~'):
                continue
            if not path.is_file() or not path.resolve().is_relative_to(root.resolve()):
                continue
            stat = path.stat()
            sha, count, pages = _meta(path, stat.st_mtime_ns, stat.st_size)
            yield path, sha, count, pages


def rule_by_hash(paths, sha):
    for path, digest, _, _ in rule_files(paths):
        if sha == digest:
            return path
    raise KeyError('依据文件已变更或未找到')


def _fields(row, fields):
    return {key: row[key] for key in fields.split() if key in row and row[key] not in ('', None, [], {})}


class Materials:
    def __init__(self, paths, book):
        self.book = book
        ctx = book.context()
        self.data = ctx
        self.sources, self.originals, self.record_ids, self.index = {}, {}, {}, {}
        for number, doc in enumerate(ctx['documents'], 1):
            key = f'D{number}'
            self.sources[key] = _fields(doc, 'label pages id')
            self.sources[key]['pages'] = doc['pages']
            self.originals[key] = doc
        self.rules = {}
        for number, (path, sha, count, pages) in enumerate(rule_files(paths), 1):
            key = f'N{number}'
            self.sources[key] = dict(label=path.name, pages=count, id=sha)
            self.rules[key] = (path, pages)
        self.catalog = professional_rules.catalog()
        self.subjects = {s['id']: s.get('display_path') or s['label'] for s in ctx['subjects']}
        self.records = {}
        for prefix, rows in [('A', ctx['rows']), ('U', ctx['pending']), ('F', ctx['recognition'])]:
            for i, row in enumerate(rows, 1):
                key = f'{prefix}{i}'
                self.records[key] = dict(row)
                if row.get('record_id'):
                    self.record_ids[row['record_id']] = key
                source = row.get('source') or (row.get('evidence') or [{}])[0]
                docid = row.get('document_id') or source.get('source_hash')
                doc_key = next((k for k, doc in self.originals.items() if docid == doc['id']), '')
                subject = self.subjects.get(row.get('subject_id')) or row.get('object_label')
                if not subject and row.get('field_code', '').startswith('stability.') and row.get('fact_scope'):
                    subject = object_label(row, self.subjects)
                self.index[key] = dict(document=doc_key, page=source.get('physical_page'),
                    label=row.get('field_label') or row.get('attribute_code') or row.get('object_label'),
                    subject=subject,
                    quote=source.get('quote') or source.get('locator') or '', status=row.get('status') or row.get('admission'),
                    value=row.get('raw_value'), unit=row.get('unit'), record_id=row.get('record_id'))

        self._attach_evidence()

    def _attach_evidence(self):
        """Use the same complete evidence in the prompt, the source index and the material tool."""
        documents = {doc['id']: k for k, doc in self.originals.items()}
        for code, row in self.records.items():
            entry = self.index[code]
            if code.startswith('F'):
                owner = self.record_ids.get(row.get('adopted_record_id'))
                if owner:
                    links = self.index[owner].setdefault('recognition', [])
                    links.append(dict(key=code, document=entry['document'],
                                      **_fields(row.get('raw') or {}, 'uncertainty original_scenario')))
                    self.records[owner]['recognition'] = links
                continue
            entry.update(_fields(row.get('source') or {}, 'locator references basis'))
            if row.get('supporting_sources'):
                entry['supporting_sources'] = [
                    dict(document=documents.get(ref.get('source_hash')) or ref.get('document'),
                         **_fields(ref, 'physical_page quote locator references basis'))
                    for ref in row['supporting_sources']]

    def read(self, key, page, image=False, box=None):
        if key not in self.sources or not 1 <= page <= self.sources[key]['pages']:
            raise ValueError(Analysis.INVALID_PAGE)
        if key in self.originals:
            doc = self.originals[key]
            return self.book.page(doc['id'], page, box) if image else self.book.text(doc['id'], page)
        path, data = self.rules[key]
        if data:
            text, picture = data[page-1]
            return picture if image and picture else text
        with fitz.open(path) as pdf:
            p = pdf[page-1]
            if not image:
                return p.get_text()
            rect = p.rect
            if box is not None:
                x, y, r, b = box
                if not (0 <= x < r <= 1 and 0 <= y < b <= 1):
                    raise ValueError(Analysis.INVALID_CROP)
                rect = fitz.Rect(x*rect.width, y*rect.height, r*rect.width, b*rect.height)
            k = min(8, 2100 / max(rect.width, rect.height))
            return p.get_pixmap(matrix=fitz.Matrix(k,k), clip=rect, alpha=False).tobytes('jpeg',jpg_quality=90)

    def handout(self):
        """Pass whole documents where possible. Large volumes remain individually addressable."""
        data = self.data
        docs = {k: _fields(s, 'label pages') for k, s in self.sources.items()}
        parts = [Analysis.TARGET.format(name=data['slope']['name']),
                 Analysis.DOCUMENTS+compact(docs),
                 Analysis.METHODS+compact(self.catalog)]
        for key,(path, contents) in self.rules.items():
            if contents:
                for page,(value,_) in enumerate(contents,1):
                    parts.append(f'{key}:{page} {path.name}\n{value}')
        parts.append(Analysis.SUBJECTS+compact([dict(kind=s['kind'], name=self.subjects[s['id']],
                                              parent=self.subjects.get(s['parent_id'])) for s in data['subjects']]))
        for code,row in self.records.items():
            v = self.index[code]
            if code.startswith('F'):
                if row.get('adopted_record_id') in self.record_ids:
                    continue
                parts.append(code+Analysis.CLUE+compact(_fields(row,
                    'object_label identity_ready admission attribute_code attribute_mapping_status raw evidence')))
            else:
                parts.append(code+' '+(Analysis.ADOPTED if code.startswith('A') else Analysis.PENDING)+' '+
                    compact({**_fields(v,'subject document page label quote status locator references basis '
                                         'supporting_sources recognition'), **_fields(row,
                    'field_code item_key raw_value normalized_value unit fact_scope issues')}))
        parts.extend(Analysis.REPORT+r['text'] for r in data['reports'])
        parts.append(Analysis.MONITORING+compact(_fields(data,'monitoring inspections issues')))
        for code,origin in self.originals.items():
            figures = [_fields(f,'page caption kind bbox') for snap in origin['snapshots'] for f in snap['figures']]
            parts.append(code+Analysis.FIGURES+compact(figures))
        self.sections = parts
        self.pages = {f'{code}:{page}': self.read(code, page) for code, doc in self.originals.items()
                      for page in range(1, doc['pages']+1)}
        sections = [f'{key}\n{value}' for key,value in self.pages.items()]
        # Whole-page boundaries. Nothing is silently shortened: the rest can be requested.
        if sum(map(len, parts + sections)) > 490000:
            parts = parts[:3]+[Analysis.LARGE_VOLUME.format(count=len(self.sections)),
                Analysis.SECTION_INDEX+compact({i:s.split('\n')[0][:80] for i,s in enumerate(self.sections,1)}),
                Analysis.PAGE_INDEX+compact({k:len(t) for k,t in self.pages.items()})]
        else:
            parts.extend(sections)
        return '\n'.join(parts)
