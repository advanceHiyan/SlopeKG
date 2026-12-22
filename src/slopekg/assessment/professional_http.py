"""Rules, trial calculations and professional analyses."""
import mimetypes
import shutil
from urllib.parse import quote
import sqlite3
from urllib.parse import parse_qs

from . import professional_archive as archive, professional_rules as rules


CHANGES = [
    {'date':'2026-12-18','author':'规则库钦差',
     'methods':['bishop_d30','imbalance_d30','thrust_3334','circular_project_20261127','planar_project_20261127'],
     'summary':'可按暴雨、饱和等工况复算并说明水作用。支持在指定条块加荷，比较全滑面稳定系数和支挡位置推力。'},
    {'date':'2026-12-16','author':'规则库钦差','methods':[],
     'summary':'增补不稳定斜坡、危险性及导图路线。支持查原页、逐方法专业分析和计算复核。'},
    {'date': '2026-12-16', 'author': 'Codex', 'methods': [],
     'summary': '保留条文、评分表和手工试算，移除自动研判及预设提问。'},
    {'date': '2026-12-16', 'author': '规则库钦差',
     'methods': ['stability_3334', 'thrust_3334', 'planar_project_20261127'],
     'summary': '明确 3334 正常工况和安全等级的选值范围。仅写天然时不自动套用正常工况，临时工程单独核实。补全平面滑动法的公式说明。'},
]


def route(handler, parsed, paths):
    prefix = '/api/professional/'
    if not parsed.path.startswith(prefix):
        return False
    action = parsed.path.removeprefix(prefix)
    try:
        query = parse_qs(parsed.query)
        if action.startswith('chat/'):
            from . import deep_sessions
            return deep_sessions.route(handler, paths, action.removeprefix('chat/'), query)
        if action in ('analyses','analysis','analyze','note','cancel','remove'):
            from . import analysis_jobs as jobs
            if handler.command == 'GET' and action == 'analyses':
                data = {'items':jobs.history(paths,query['slope_id'][0])}
                try:
                    data['model'] = jobs.resolve(paths.root,'professional').model
                except (ValueError,RuntimeError,OSError):
                    data['model'] = '请先检查专业分析模型设置'
            elif handler.command == 'GET' and action == 'analysis':
                data = jobs.get(paths,query['id'][0])
            elif handler.command == 'POST' and action in ('analyze','note','cancel','remove'):
                body = handler.read_json_body()
                data = jobs.start(paths,body) if action == 'analyze' else jobs.change(paths,action,body)
            else:
                handler.write_json({'error':'请求方式不匹配'},status=405)
                return True
        elif handler.command == 'GET' and action == 'original':
            from .analysis_references import rule_by_hash
            path = rule_by_hash(paths,query['sha'][0])
            disposition = 'inline' if path.suffix.lower() == '.pdf' else 'attachment'
            with path.open('rb') as source:
                handler.send_response(200)
                handler.send_header('Content-Type',mimetypes.guess_type(path)[0] or 'application/octet-stream')
                handler.send_header('Content-Disposition',f"{disposition}; filename*=UTF-8''{quote(path.name)}")
                handler.send_header('Content-Length',str(path.stat().st_size))
                handler.end_headers()
                shutil.copyfileobj(source,handler.wfile)
            return True
        elif handler.command == 'GET' and action == 'rules':
            data = {'rules': rules.catalog(), 'changes': CHANGES}
        elif handler.command == 'GET' and action == 'slopes':
            data = {'slopes': archive.slopes(paths)}
        elif handler.command == 'GET' and action == 'field':
            slope_id = parse_qs(parsed.query)['slope_id'][0]
            data = archive.field_report(paths, slope_id)
        elif handler.command == 'POST' and action == 'trial':
            body = handler.read_json_body()
            if not isinstance(body, dict):
                raise ValueError('请提交试算方法及参数。')
            data = rules.trial(body.get('method'), body.get('inputs'))
        else:
            handler.write_json({'error': '未找到该接口。'}, status=404)
            return True
        handler.write_json(data)
    except KeyError:
        handler.write_json({'error': '未找到这条记录或原件，请刷新后重试。'}, status=404)
    except (ValueError, TypeError, RuntimeError) as exc:
        handler.write_json({'error': str(exc)}, status=400)
    except (OSError, sqlite3.Error):
        handler.write_json({'error': '规则或档案暂不可用，请稍后重试。'}, status=503)
    return True
