"""Verify the frozen extraction and original files before exposing a form."""
import json

from ..core.storage import read_json
from ..library.source_catalog import resolve
from .pipeline import validate_outputs, sha, selection_matches
from .service import run_root
from .settings import VERSION


def _submitted_row(fact):
    # 早期同版任务将规范化前的工况编码另存为 original_scenario。
    # 仅在完整比对时还原提交值，保留冻结档案中的原记录及其归组。
    if (isinstance(fact, dict) and fact.get('original_scenario') and fact.get('scenario') == ''
            and fact.get('condition') and fact.get('attribute_mapping_status') == 'mapped'
            and fact.get('status') == 'ok'):
        fact = fact.copy()
        fact['scenario'] = fact.pop('original_scenario')
    return fact


def verified_run(paths, run):
    if not run or run.get('processing_status') != 'completed' or run.get('errors'):
        raise ValueError('识别尚未完整交付，请先在原任务查看原因和已保存的进度')
    root = run_root(paths,run)
    workspace = root/'workspace'
    manifest = read_json(workspace/'manifest.json',{})
    protocol = read_json(root/'control/protocol.json',{})
    if run.get('version') != VERSION or protocol.get('version') != VERSION:
        raise ValueError('旧识别结果只供查阅，请从原 PDF 重新识别后核对入库')
    if (not run.get('attribute_contract') or run['attribute_contract'] != manifest.get('attribute_contract')
            or manifest.get('workflow') != 'recognition_to_library'):
        raise ValueError('本次识别未按当前属性表交付，请核实任务')
    if not manifest.get('documents') or protocol.get('manifest_sha256') != sha(workspace/'manifest.json'):
        raise ValueError('原件清单已变化，请核对识别任务')
    entries = {d['document_id']:d for d in manifest['documents']}
    docs = run['documents']
    if (protocol.get('selection') != {d['id']:d['selection'] for d in docs}
            or len(entries)!=len(docs) or any(not selection_matches(d,entries.get(d['id'],{})) for d in docs)):
        raise ValueError('原件选页或图纸归档范围已变化，请核对任务')
    archived = (protocol.get('page_cache')=='archived-pdf-v1'
                and (root/'control/released-pages.json').is_file())
    for doc in docs:
        try:
            source = resolve(paths.root,doc,must_exist=not archived)
            if archived and not source.exists():
                from .page_cache import archived_pdf
                source = archived_pdf(paths,doc)
            if sha(source)!=doc['source_sha256']:
                raise ValueError('原件指纹已变化')
        except (OSError,ValueError,KeyError) as exc:
            raise ValueError('请核实原件 '+doc['name']+'，'+str(exc)) from exc
        released = []
        for f in entries[doc['id']]['files']:
            path = (workspace/f['path']).resolve()
            if (not path.exists() and f['kind']=='source_page_image'
                    and protocol.get('page_cache')=='archived-pdf-v1' and path==workspace/f['path']):
                released.append(f)
                continue
            if (not path.is_relative_to((workspace/'inputs').resolve())
                    or not path.is_file() or sha(path)!=f['sha256']):
                raise ValueError('识别输入已变化，请核实 '+doc['name'])
        if released:
            from .page_cache import verify_released
            verify_released(paths,root,run,protocol,doc,released)
    audit = root/'control/tool_calls.jsonl'
    calls = [json.loads(line) for line in audit.read_text(encoding='utf-8-sig').splitlines()
             if line.strip()] if audit.is_file() else []
    checked = validate_outputs(workspace,manifest,calls)
    if checked['errors']:
        raise ValueError('原识别文件未通过核验，'+str(checked['errors'][0]))
    local = (run.get('local_archive_only') and run['summary'].get('archived_sheet_pages')
             and not checked['facts'] and not checked['objects']
             and not any(d['selected_physical_pages'] for d in entries.values()))
    receipt = read_json(root/'control/sdk-completion.json',{})
    if not local and (receipt.get('schema_version') != 1 or receipt.get('session_id') != run['run_id']
                      or receipt.get('status')!='completed' or run.get('usage',{}).get('incomplete_requests')):
        raise ValueError('原识别会话未正常结束或缺少完成凭据，请回原任务查看')
    for doc in docs:
        for key in ('objects','facts'):
            retained = [f for f in checked[key] if f['document_id']==doc['id']]
            saved = doc.get(key, [])
            if key == 'facts' and isinstance(saved, list):
                saved = [_submitted_row(f) for f in saved]
            if retained != saved:
                raise ValueError('交付值与任务记录不一致，请核对原始识别结果')
    return run
