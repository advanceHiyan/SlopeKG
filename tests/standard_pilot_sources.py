"""Read-only inputs for the three real GB/T 40112 pilot cases.

The live graph can lose its Slope nodes when dossiers are removed. The local
pre-deletion archive contains a later full graph than the October pilot. Its
three-source projection was checked against the 20261031 pilot export (84
nodes, 8 evidence records and all 94 basic facts). Pin the projection including
its 93 outgoing edges, never substitute the original whole-graph fingerprint.
"""
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path, PureWindowsPath
from zipfile import ZipFile

from slopekg.library.source_catalog import resolve


ARCHIVE = Path('backups/用户要求备份_全部边坡_20261207_183829/边坡删除前备份.zip')
GRAPH_MEMBER = 'output/demo/web/data/demo_graph.json'
TARGETS = {'G351-AUTO-038', 'G344-AUTO-027', 'G351-AUTO-045'}
PROJECTION_SHA256 = '20602dd6668ffbcb5f5efc61b7d0c5ca58dd720d7914a6c5f28a17f503ca4c25'
CURATED_SHA256 = '7ca11f80def0354debc98b8c34f99e19582114171a836a5083eb3c85255b1c94'


def _project(graph):
    slopes = {n['id'] for n in graph['nodes']
              if n['type'] == 'Slope' and n['props']['slope_id'] in TARGETS}
    edges = [r for r in graph['edges'] if r['source'] in slopes]
    nodes = slopes | {r['target'] for r in edges}
    evidence = {r['props'].get('evidence') for r in edges if isinstance(r['props'].get('evidence'), str)}
    projected = {'nodes': [n for n in graph['nodes'] if n['id'] in nodes], 'edges': edges,
                 'evidence': [e for e in graph['evidence'] if e['id'] in evidence]}
    data = json.dumps(projected, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')
    if sha256(data).hexdigest() != PROJECTION_SHA256:
        raise ValueError(f'国标试点图谱与固定样本不符，请核对本地归档 {ARCHIVE}。')
    return data


def pilot_paths(paths, curated, temp):
    """Only write the checked subset and its document index under the class temporary directory."""
    citations = curated.read_bytes()
    if sha256(citations).hexdigest() != CURATED_SHA256:
        raise ValueError('国标试点原文摘录与原始资料清单的指纹不一致。')
    archive = paths.root / ARCHIVE
    if archive.is_file():
        with ZipFile(archive) as files:
            graph = files.read(GRAPH_MEMBER)
    else:
        # Existing installations may still have the original records in place.
        graph = paths.graph_json.read_bytes()
    data = _project(json.loads(graph))
    manifest = {r['path']: r for r in json.loads(citations)['source_manifest']}
    documents = []
    for node in json.loads(data)['nodes']:
        if node['type'] == 'Document':
            source = manifest[PureWindowsPath(node['props']['path']).as_posix()]
            resolve(paths.root, source['path'], sha256=source['sha256'])
            documents.append({'id': node['id'], 'path': source['path'], 'source_sha256': source['sha256']})
    isolated = replace(paths, web_data_dir=temp, parsed_dir=temp)
    isolated.graph_json.write_bytes(data)
    (temp / 'documents.jsonl').write_text(
        ''.join(json.dumps(doc, ensure_ascii=False) + '\n' for doc in documents), encoding='utf-8')
    return isolated
