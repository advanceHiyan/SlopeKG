"""Run-scoped Files API bridge. Never exposes or deletes other jobs' files."""
from concurrent.futures import ThreadPoolExecutor
from email.parser import BytesParser
from email.policy import default
import hashlib
import json
import re
import threading
import urllib.error
import urllib.request
from urllib.parse import urlsplit


class AgentFiles:
    def __init__(self, gateway):
        self.gateway = gateway
        self.files = {}
        self.lock = threading.RLock()
        self.last_error = None

    def save(self):
        from .gateway import dump
        with self.lock:
            dump(self.gateway.audit_dir / 'files.json', {
                'files': list(self.files.values()), 'last_error': self.last_error})

    def call(self, method, path, data=None, content_type=None, timeout=None):
        headers = {'Authorization': 'Bearer ' + self.gateway._key}
        if content_type:
            headers['Content-Type'] = content_type
        req = urllib.request.Request(self.gateway.profile.base_url.rstrip('/') + path,
                                     data=data, method=method, headers=headers)
        with self.gateway.transport(req, timeout=timeout or self.gateway.profile.timeout_seconds) as response:
            value = json.loads(response.read(65537))
            if not isinstance(value, dict):
                raise ValueError('Invalid Files API response')
            return value

    def handle(self, handler):
        path = urlsplit(handler.path).path.removeprefix('/v1').rstrip('/')
        method = handler.command
        try:
            if method == 'POST' and path == '/files':
                size = int(handler.headers.get('Content-Length', '0'))
                if not 0 < size <= 33 * 1024 * 1024:
                    return handler.reject(413, '图片上传超过单文件限制', 'image_upload_too_large')
                content_type = handler.headers.get('Content-Type', '')
                if not content_type.startswith('multipart/form-data;') or '\r' in content_type or '\n' in content_type:
                    return handler.reject(400, 'Expected multipart image upload')
                body = handler.rfile.read(size)
                message = BytesParser(policy=default).parsebytes(
                    ('Content-Type: ' + content_type + '\r\n\r\n').encode() + body)
                fields = {}; images = []
                for part in message.iter_parts():
                    name = part.get_param('name', header='content-disposition')
                    data = part.get_payload(decode=True) or b''
                    if name == 'file':
                        images.append((part.get_content_type(), data))
                    else:
                        if name in fields: raise ValueError('Repeated upload field')
                        fields[name] = data.decode('utf-8')
                if (len(images) != 1 or images[0][0] not in {'image/png','image/jpeg','image/webp','image/gif'}
                        or fields.get('purpose') != 'user_data'
                        or fields.get('expires_after[anchor]') != 'created_at'
                        or not 3600 <= int(fields.get('expires_after[seconds]', '0')) <= 86400):
                    return handler.reject(400, 'Only temporary recognition images with an expiry are allowed')
                value = self.call('POST', '/files', body, content_type)
                file_id = value.get('id', '')
                if not re.fullmatch(r'file-[A-Za-z0-9_-]+', file_id):
                    raise ValueError('Invalid provider file id')
                with self.lock:
                    # Register ownership before replying, including malformed metadata,
                    # so even a rejected upload response can be cleaned up.
                    self.files[file_id] = {**value, 'sha256': hashlib.sha256(images[0][1]).hexdigest(),
                                           'cleanup': 'pending'}
                    self.save()
                if (value.get('object') != 'file' or value.get('purpose') != 'user_data'
                        or value.get('bytes') != len(images[0][1])
                        or type(value.get('created_at')) is not int or type(value.get('expires_at')) is not int
                        or not 0 < value['expires_at'] - value['created_at'] <= 86400):
                    raise ValueError('Invalid temporary image response')
            elif method == 'GET' and path == '/files':
                # SDK quota recovery is restricted to files owned by this run.
                with self.lock:
                    values = [v for v in self.files.values() if v.get('cleanup') != 'deleted']
                value = {'object': 'list', 'data': values, 'has_more': False}
            elif method in {'GET','DELETE'} and path.startswith('/files/'):
                file_id = path[7:]
                with self.lock:
                    owned = file_id in self.files
                if not owned:
                    return handler.reject(403, 'File does not belong to this recognition task')
                value = self.call(method, path)
                if method == 'DELETE':
                    if value.get('id') != file_id or value.get('deleted') is not True:
                        raise ValueError('Image deletion was not confirmed')
                    with self.lock:
                        self.files[file_id]['cleanup'] = 'deleted'; self.save()
            else:
                return handler.reject(404, 'Unknown Files API operation')
            handler.reply_json(200, value)
        except urllib.error.HTTPError as exc:
            detail = self.gateway.provider_error(exc)
            with self.lock:
                self.last_error = f'图片文件接口 HTTP {exc.code}：{detail}'; self.save()
            handler.reject(exc.code, self.last_error, 'image_upload_failed')
        except (OSError, ValueError, TypeError) as exc:
            with self.lock:
                self.last_error = '图片文件接口失败：' + type(exc).__name__; self.save()
            handler.reject(502, self.last_error, 'image_upload_failed')

    def close(self):
        def remove(file_id):
            try:
                result = self.call('DELETE', '/files/' + file_id, timeout=5)
                if result.get('id') != file_id or result.get('deleted') is not True:
                    raise ValueError('Image deletion was not confirmed')
                status = 'deleted'
            except urllib.error.HTTPError as exc:
                status = 'deleted' if exc.code == 404 else 'expiry_pending'
                exc.close()
            except (OSError, ValueError):
                status = 'expiry_pending'
            with self.lock:
                self.files[file_id]['cleanup'] = status
        with self.lock:
            pending = [k for k,v in self.files.items() if v.get('cleanup') != 'deleted']
        if pending:
            with ThreadPoolExecutor(max_workers=8) as pool:
                list(pool.map(remove, pending))
            self.save()
