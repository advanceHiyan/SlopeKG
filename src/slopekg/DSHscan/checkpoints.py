"""Host-only reading checkpoints. Preserving a draft never certifies a page."""
from collections import defaultdict
from datetime import datetime
import hashlib
import json
from pathlib import Path

from .gateway import dump
from .form_audit import object_pages


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(',', ':')).encode()).hexdigest()


def load(path, default=None):
    try:
        return json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        return default


def contract(manifest, version, model, settings, system, task):
    # Exclude session ids and the resume-specific message. Include the full
    # page/input hashes, OCR identity, dictionary and original task contract.
    return digest([manifest, version, model, settings, system, task])


def _time(value):
    try:
        return datetime.fromisoformat(value.replace('Z', '+00:00')).timestamp()
    except (AttributeError, ValueError, TypeError):
        return None


def observations(workspace, manifest, calls):
    """Require a successful full-page tool result and matching transport proof."""
    control = workspace.parent/'control'
    ocr = manifest.get('reading_mode') == 'ocr'
    filename = 'ocr-receipts.json' if ocr else 'receipts.json'
    deliveries = defaultdict(list)
    for receipt in load(control/'exchanges'/filename, []):
        if receipt.get('status') != 'complete' or receipt.get('truncated'):
            continue
        when = _time(receipt.get('finished_at'))
        if when is None:
            continue
        hashes = [receipt.get('image_sha256')] if ocr else receipt.get('image_hashes', [])
        for sha in hashes:
            if sha:
                deliveries[sha].append((when, receipt.get('number')))
    inputs = {f['path']: (d['document_id'], f['physical_page']) for d in manifest['documents']
              for f in d['files'] if f['kind']=='source_page_image'}
    full, images = {}, []
    for event in calls:
        if (not isinstance(event,dict) or event.get('status') != 'ok'
                or event.get('tool') != ('read_page' if ocr else 'view_image')):
            continue
        args = event.get('args', {})
        if not isinstance(args,dict) or not isinstance(args.get('path'),str):
            continue
        page = inputs.get(Path(args['path']).as_posix())
        when, sha = _time(event.get('time')), event.get('image_sha256')
        if not page or when is None or not sha:
            continue
        # OCR finishes during read_page. Visual images reach the model in
        # the next generation, after view_image has returned its attachment.
        number = next((n for end,n in deliveries[sha]
                       if (end <= when+1 if ocr else end >= when)), None)
        if number is None:
            continue
        if event.get('full_page') is True and not any(k in args for k in ('left','top','width','height')):
            full[page] = {'sha256':sha,'receipt':number,'mode':'ocr' if ocr else 'image'}
        if not ocr and event.get('call_id') and event.get('attachment_id'):
            images.append((page, {'path':args['path'], 'call_id':event['call_id'],
                                  'attachment_id':event['attachment_id'],'call_seq':event.get('call_seq')}))
    return full, images


def _index(manifest, checked):
    """Only completed, supported pages. Keep cross-page evidence together."""
    expected = {(d['document_id'],n) for d in manifest['documents'] for n in d['selected_physical_pages']}
    ocr = manifest.get('reading_mode') == 'ocr'
    pages, blocked, links = {}, set(), defaultdict(set)
    for row in checked['coverage']['pages']:
        key = row.get('document_id'), row.get('physical_page')
        if not isinstance(key[0],str) or type(key[1]) is not int or key not in expected or key in pages:
            return {}, {}
        pages[key] = row
        if (row.get('status') != 'complete' or row.get('remaining') != []
                or row.get('pending_relations') or row.get('image_viewed') is not (not ocr)
                or (ocr and row.get('reading_mode') != 'ocr')):
            blocked.add(key)
    by_id = {o['id']:o for o in checked['objects']}
    facts, objects, figures = defaultdict(list), defaultdict(list), defaultdict(list)
    for item in checked['figures']:
        figures[item['document_id'],item['page']].append(item)
    sources = defaultdict(set)
    for obj in by_id.values():
        for _, page in object_pages(obj):
            if type(page) is not int:
                continue
            origin = obj['document_id'], page
            sources[obj['id']].add(origin)
            objects[origin].append(obj)
    for fact in checked['facts']:
        evidence = fact['evidence']
        evidence = evidence if isinstance(evidence, list) else [evidence]
        keys = {(fact['document_id'],e['physical_page']) for e in evidence}
        for key in keys:
            links[key].update(keys)
            if fact.get('status') != 'ok' or fact.get('uncertainty') or fact.get('validation_errors'):
                blocked.add(key)
            facts[key].append({k:v for k,v in fact.items() if k!='source_line'})
            if fact.get('parent_object') in sources:
                links[key].update(sources[fact['parent_object']])
            # A calculation also depends on the participating objects, even
            # when their own definitions were on different pages.
            members = [] if fact.get('validation_errors') else fact.get('related_subjects', [])
            for member in members:
                links[key].update(sources[member])
            for obj_id in (fact.get('object'), *members):
                while obj_id:
                    obj = by_id[obj_id]
                    if obj.get('document_id') != key[0]:
                        blocked.add(key)
                    objects[key].append(obj)
                    obj_id = obj.get('parent_object')
    result = {}
    for key, row in pages.items():
        reason = row.get('no_facts_reason')
        if key in blocked or not (facts[key] or figures[key] or (isinstance(reason,str) and reason.strip())):
            continue
        refs = {obj['id']:obj for obj in objects[key]}
        # Depend on a parent's or relation target's own source, never all
        # pages mentioning that object. Independent siblings stay independent.
        for obj in list(refs.values()):
            targets = [rel['target'] for rel in obj.get('relations', [])]
            if obj.get('parent_object'):
                targets.append(obj['parent_object'])
            for target in targets:
                refs[target] = by_id[target]
                if target in sources:
                    links[key].update(sources[target])
        result[key] = digest([row, facts[key], refs, figures[key]])
    return result, links


def _consistent(pages, links):
    pages = dict(pages)
    while True:
        incomplete = [key for key in pages if links.get(key,set()) - pages.keys()]
        if not incomplete:
            return pages
        for key in incomplete:
            del pages[key]


def _validated(record, signature, fingerprints, links):
    if not record or record.get('schema') != 1 or record.get('contract') != signature:
        return {}
    if record.get('checksum') != digest({k:v for k,v in record.items() if k!='checksum'}):
        return {}
    retained = {}
    for item in record['pages']:
        key = item['document_id'], item['physical_page']
        if item.get('fingerprint') and item['fingerprint']==fingerprints.get(key):
            retained[key] = item
    return _consistent(retained, links)


def _record(signature, pages, release, expected, coverage):
    remaining = [{'document_id':d,'physical_page':n,'remaining':coverage.get((d,n),{}).get('remaining',[]),
                  'pending_relations':coverage.get((d,n),{}).get('pending_relations',[])}
                 for d,n in sorted(expected-pages.keys())]
    record = {'schema':1,'contract':signature,'pages':list(pages.values()),
              'unverified':remaining,'release':release}
    record['checksum'] = digest(record)
    return record


def _indexable(checked):
    # A bad typed value has already passed document, object and page checks.
    # Its own pages are ineligible. Independent evidence can still be reused.
    for diag in checked['diagnostics']:
        if diag.get('code') == 'unread_dictionary':
            return False
        if diag.get('code') == 'form_cell':
            continue
        if diag['artifact'] not in ('coverage.json','report.md','tool_calls.jsonl'):
            return False
    return all(x.get('id') and not x.get('validation_errors') for x in checked['objects'])


def verified_pages(workspace, manifest, checked, calls, *, save=False):
    """Partial checkpoints tolerate absent reports and pending coverage, never bad evidence."""
    control = workspace.parent/'control'
    protocol = load(control/'protocol.json', {})
    signature = protocol.get('checkpoint_contract')
    if not signature:
        return {}, None
    if not _indexable(checked):
        return {}, None
    if hashlib.sha256((workspace/'manifest.json').read_bytes()).hexdigest()!=protocol['manifest_sha256']:
        return {}, None
    fingerprints, links = _index(manifest, checked)
    inherited = load(control/'inherited-pages.json', {})
    if digest(inherited)!=protocol.get('inherited_sha256'):
        inherited = {}
    carried = _validated(inherited, signature, fingerprints, links)
    if not save:
        return carried, None
    full, images = observations(workspace, manifest, calls)
    pages = dict(carried)
    for key, proof in full.items():
        if key in fingerprints:
            pages[key] = {'document_id':key[0],'physical_page':key[1],
                          'fingerprint':fingerprints[key],'run_id':workspace.parent.name,**proof}
    pages = _consistent(pages, links)
    selected = {(d['document_id'],n) for d in manifest['documents'] for n in d['selected_physical_pages']}
    coverage = {(row['document_id'],row['physical_page']):row for row in checked['coverage']['pages']
                if isinstance(row.get('document_id'),str) and type(row.get('physical_page')) is int}
    record = _record(signature,pages,[img for page,img in images if page in pages],selected,coverage)
    dump(control/'reading-checkpoint.json',record)
    return carried,record


def restore(previous, workspace, manifest, signature):
    """Recompute against copied outputs. Changed facts invalidate their own supporting pages."""
    from .pipeline import validate_outputs
    old = previous/'control'
    saved = load(old/'reading-checkpoint.json', {})
    previous_protocol = load(old/'protocol.json', {})
    if not saved or previous_protocol.get('checkpoint_contract') != signature:
        return None
    if previous_protocol.get('manifest_sha256') != hashlib.sha256((workspace/'manifest.json').read_bytes()).hexdigest():
        return None
    try:
        log = (old/'tool_calls.jsonl').read_text(encoding='utf8')
        events = [json.loads(line) for line in log.splitlines() if line.strip()]
    except (OSError, ValueError):
        return None
    checked = validate_outputs(workspace,manifest,events)
    if not _indexable(checked):
        return None
    fingerprints, links = _index(manifest,checked)
    pages = _validated(saved,signature,fingerprints,links)
    if not pages:
        return None
    try:
        full,_ = observations(previous/'workspace',manifest,events)
    except (OSError,ValueError,TypeError,AttributeError):
        return None
    earlier = load(old/'inherited-pages.json',{})
    prior = (_validated(earlier,signature,fingerprints,links)
             if digest(earlier)==previous_protocol.get('inherited_sha256') else {})
    pages = _consistent({k:v for k,v in pages.items() if v==prior.get(k) or
                         (v['run_id']==previous.name and k in full and
                          all(v.get(field)==value for field,value in full[k].items()))},links)
    if not pages:
        return None
    selected = {(d['document_id'],n) for d in manifest['documents'] for n in d['selected_physical_pages']}
    coverage = {(row['document_id'],row['physical_page']):row for row in checked['coverage']['pages']
                if isinstance(row.get('document_id'),str) and type(row.get('physical_page')) is int}
    record = _record(signature,pages,[],selected,coverage)
    for name in ('inherited-pages.json','reading-checkpoint.json'):
        dump(workspace.parent/'control'/name,record)
    return record


class Progress:
    """Tail successful tool calls once, without rereading every draft every two seconds."""
    def __init__(self, control, manifest):
        self.control = control
        self.pages = {f['path'] for d in manifest['documents'] for f in d['files']
                      if f['kind']=='source_page_image'}
        self.seen = set()
        self.position = 0

    def update(self, summary, gateway):
        audit = self.control/'tool_calls.jsonl'
        try:
            with audit.open('rb') as stream:
                stream.seek(self.position)
                for line in stream:
                    if not line.endswith(b'\n'):
                        break
                    self.position += len(line)
                    event = json.loads(line)
                    if (event.get('status')=='ok' and event.get('tool') in ('read_page','view_image')
                            and event.get('full_page') is True):
                        path = event.get('args',{}).get('path')
                        if path in self.pages:
                            self.seen.add(path)
        except (OSError, ValueError):
            pass  # The final admission check independently reads the complete audit.
        record = load(self.control/'reading-checkpoint.json',{})
        summary.update(read_pages=len(self.seen),model_pages=len(self.pages),
                       checkpoint_pages=len(record.get('pages',[])))
        if hasattr(gateway, 'files') and hasattr(gateway.files,'stats'):
            summary['file_transfer'] = gateway.files.stats()
        return f"本轮已打开整页 {len(self.seen)}/{len(self.pages)}，阶段核验 {summary['checkpoint_pages']} 页"
