"""Deletion is previewed, dependency checked again, then durably cleaned."""
from . import deletion


def route(handler, parsed, paths):
    if not parsed.path.startswith('/api/deletions'):return False
    try:
        if handler.command=='GET' and parsed.path=='/api/deletions/catalog':
            with deletion.guard(paths):
                from ..core.task_state import reconcile_all
                reconcile_all(paths)
                result=deletion.catalog(paths)
        elif handler.command=='POST' and parsed.path=='/api/deletions/preview':
            body=handler.read_json_body()
            with deletion.guard(paths):result=deletion.public(deletion.preview(paths,body['target']))
        elif handler.command=='POST' and parsed.path=='/api/deletions':
            result=deletion.execute(paths,handler.read_json_body())
        else:raise KeyError('没有这个管理接口')
        handler.write_json(result,status=409 if result.get('status')=='blocked' else 200)
    except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
        return True  # The page navigated away; cleanup state is already persisted.
    except KeyError as exc:handler.write_json({'error':str(exc)},status=404)
    except (ValueError,TypeError,OSError) as exc:handler.write_json(deletion.error_response(exc),status=409)
    return True
