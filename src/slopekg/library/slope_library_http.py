"""HTTP adapter for source-backed slope dossiers."""
from urllib.parse import parse_qs, unquote
import hashlib
import json
from io import BytesIO
from . import slope_library as library
from . import slope_identity as identity
from . import slope_attributes as attributes
from .attribute_journal import field_note
from .deletion import CleanupPending, error_response


def field_notes(paths, slope_id, body=None):
    """Use the existing version check, review trail and deletion policy for site notes."""
    data = attributes.view(paths, slope_id) if body is None else attributes.submit_report(paths, slope_id, body)
    notes = []
    for row in data['records']:
        if row['is_field_report']:
            notes.append(field_note(row, row['status']))
    notes.sort(key=lambda r: (r['observed_at'], r['created_at']), reverse=True)
    return {'version': data['version'], 'slope_id': data['slope_id'],
            'identity_revision': data['identity_revision'], 'records': notes}


def _photo(handler, paths, get):
    if handler.command == 'GET':
        with library.database(paths) as db:
            row = db.execute("SELECT source FROM attribute_records WHERE record_id=? AND slope_id=? AND status='adopted'",
                             (get('record_id'), get('slope_id'))).fetchone()
            if not row or json.loads(row['source']).get('verification') != 'uploaded_image':
                raise KeyError('本坡没有这张图片')
            image = db.execute('SELECT content FROM slope_photo_bytes WHERE record_id=?', (get('record_id'),)).fetchone()
            if not image:
                raise KeyError('图片不存在')
            content = image[0]
            media = json.loads(row['source'])['media']
        handler.send_response(200)
        handler.send_header('Content-Type', media)
        handler.send_header('X-Content-Type-Options', 'nosniff')
        handler.send_header('Cache-Control', 'private, no-store')
        handler.send_header('Content-Length', str(len(content)))
        handler.end_headers()
        handler.wfile.write(content)
        return
    if handler.command != 'POST':
        handler.write_json({'error': '仅支持读取或上传图片'}, status=405)
        return
    from PIL import Image
    length = int(handler.headers.get('Content-Length', 0))
    if not 0 < length <= 12 * 1024 * 1024:
        raise ValueError('请选择不超过 12 MB 的 JPEG、PNG 或 WebP 图片')
    meta = json.loads(unquote(handler.headers.get('X-Slope-Photo', '')))
    if not isinstance(meta, dict) or meta.get('confirmed') is not True:
        raise ValueError('请确认图片所属边坡')
    name = attributes._text(meta.get('name'), '图片名称', 255)
    content = handler.rfile.read(length)
    if len(content) != length:
        raise ValueError('图片上传不完整')
    try:
        with Image.open(BytesIO(content), formats=['JPEG','PNG','WEBP']) as image:
            if image.width*image.height > 40000000 or getattr(image,'is_animated',False):
                raise ValueError('请选择不超过 4000 万像素的静态图片')
            media = Image.MIME[image.format]
            image.verify()
        with Image.open(BytesIO(content)) as image:
            image.load()
    except (OSError, Image.DecompressionBombError, SyntaxError) as exc:
        raise ValueError('无法读取图片，请上传完整的 JPEG、PNG 或 WebP') from exc
    photo = dict(content=content, ref=dict(filename=name, media=media, image_sha256=hashlib.sha256(content).hexdigest()))
    body = {k:meta.get(k) for k in ('slope_id','version','actor','reason','confirmed')}
    body.update(field_code='photos', fact_scope={'subject':{'part_raw':'整坡'}})
    handler.write_json(attributes.save_adopted(paths, body, photo=photo))


def route(handler, parsed, paths):
    if not parsed.path.startswith('/api/slope-library'):
        return False
    try:
        query = parse_qs(parsed.query)
        get = lambda key: query.get(key, [''])[0]
        if parsed.path == '/api/slope-library/photo':
            _photo(handler, paths, get)
            return True
        if parsed.path == '/api/slope-library/map':
            from . import slope_map
            if handler.command != 'GET':
                handler.write_json({'error': '地图仅支持读取'}, status=405)
            else:
                handler.write_json(slope_map.catalog(paths))
            return True
        if parsed.path == '/api/slope-library/form':
            from .slope_form import handle
            if handler.command != 'POST':
                handler.write_json({'error':'请提交核对范围'},status=405)
            else:
                handler.write_json(handle(paths,handler.read_json_body()))
            return True
        if parsed.path == '/api/slope-library/field-notes':
            body = None if handler.command == 'GET' else handler.read_json_body()
            if handler.command != 'GET' and not isinstance(body, dict):
                raise ValueError('请填写现场记录')
            handler.write_json(field_notes(paths, get('slope_id'), body))
            return True
        if parsed.path == '/api/slope-library/attributes':
            if handler.command == 'GET':
                result = attributes.view(paths, get('slope_id'))
            else:
                body = handler.read_json_body()
                actions = {'save_adopted': attributes.save_adopted, 'handle_report': attributes.handle_report,
                           'withdraw':attributes.amend,'release':attributes.amend,'update_subject':attributes.amend}
                if not isinstance(body, dict) or body.get('operation') not in actions:
                    raise ValueError('请选择保存档案属性或处理现场上报')
                result = actions[body['operation']](paths, body)
            handler.write_json(result)
            return True
        if parsed.path == '/api/slope-library/identity':
            if handler.command == 'GET':
                result = identity.preview(paths, binding_id=get('binding_id'), slope_id=get('slope_id'),
                                          namespace=get('namespace'), external_id=get('external_id'))
            else:
                body = handler.read_json_body()
                if not isinstance(body, dict):
                    raise ValueError('请提交边坡身份信息')
                result = identity.create(paths, body) if body.get('operation') == 'create' else identity.update(paths, body)
            handler.write_json(result)
            return True
        if handler.command == 'GET' and parsed.path in {'/api/slope-library/page', '/api/slope-library/source', '/api/slope-library/figure'}:
            if parsed.path.endswith('/figure'):
                content = library.figure_image(paths, get('snapshot'), int(get('index')),
                                               field_photo=get('view') == 'field')
                media = 'image/png'
            elif parsed.path.endswith('/page'):
                content = library.page_image(paths, get('source'), int(get('page')))
                media = 'image/png'
            else:
                content = library.source_file(paths, get('source')).read_bytes()
                media = 'application/pdf'
            handler.send_response(200)
            handler.send_header('Content-Type', media)
            handler.send_header('X-Content-Type-Options', 'nosniff')
            handler.send_header('Content-Length', str(len(content)))
            handler.end_headers()
            handler.wfile.write(content)
            return True
        if parsed.path != '/api/slope-library':
            raise KeyError('没有这个资料库接口')
        if handler.command == 'GET':
            result = (library.detail(paths, slope_id=get('slope_id'), binding_id=get('binding_id'), snapshot_id=get('snapshot_id'))
                      if get('slope_id') or get('binding_id') or get('snapshot_id') else
                      library.catalog(paths, snapshot=get('snapshot'), run_id=get('run'), route=get('route')))
        else:
            raise ValueError('请从核对表采用实际填写的值')
        handler.write_json(result)
    except CleanupPending as exc:
        handler.write_json(error_response(exc), status=409)
    except (identity.IdentityConflict, attributes.AttributeConflict) as exc:
        handler.write_json({'error': str(exc), 'error_type': 'identity_conflict' if isinstance(exc, identity.IdentityConflict)
                            else 'attribute_conflict'}, status=409)
    except KeyError as exc:
        handler.write_json({'error': str(exc)}, status=404)
    except (ValueError, TypeError, OSError) as exc:
        handler.write_json({'error': str(exc)}, status=400)
    return True
