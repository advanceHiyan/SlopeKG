"""Run-scoped Files API bridge. Never exposes or deletes other jobs' files."""
from collections import Counter
from contextlib import contextmanager
from email.parser import BytesParser
from email.policy import default
import hashlib
from http.client import HTTPException
import json
import re
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from ..models.model_client import ModelError


# Leave room for the loopback reply before the SDK's 180 s Files deadline.
UPLOAD_BUDGET_SECONDS = 120
CLEANUP_BUDGET_SECONDS = 30
REFRESH_MARGIN_SECONDS = 300  # Keep in sync with fileRefreshMarginSeconds in run.mjs.
RECEIPT_FIELDS = ('id', 'object', 'purpose', 'filename', 'bytes', 'created_at', 'expires_at')


def _expiry(record):
    value = record.get('expires_at')
    return value if type(value) is int and value > 0 else float('inf')


class AgentFiles:
    def __init__(self, gateway):
        self.gateway = gateway
        self.files = {}
        self.lock = threading.RLock()
        self._idle = threading.Condition(self.lock)
        self._uploading = 0
        self._closing = False
        self._cleanup_started = False
        self._errors = {}
        self.retries = []
        self._by_digest = {}
        self._pending = set()
        self._attempted = set()
        self._hits = self._reuploads = 0
        self._stages = {}
        self._operation_errors = {}

    def invalidate(self, file_id):
        """Stop returning this ID, retaining run ownership for cleanup."""
        with self.lock:
            record = self.files.get(file_id)
            if record and self._by_digest.get(record['sha256']) == file_id:
                self._by_digest.pop(record['sha256'])

    def expired_references(self, messages):
        """Detect an expired cached ID before a generation can leave loopback."""
        ids = {part['file_id'] for msg in messages if isinstance(msg.get('content'),list)
               for part in msg['content'] if part.get('type') == 'file' and isinstance(part.get('file_id'),str)}
        with self.lock:
            now = time.time()
            stale = {k for k in ids if (row := self.files.get(k)) and row.get('validated')
                     and (row['cleanup']=='deleted' or _expiry(row) <= now)}
            for key in stale:
                self.invalidate(key)
            return sorted(stale)

    def reject_references(self, ids, detail):
        """Keep unrelated pages cached when the provider names a missing file."""
        if not ids or not re.search(r'expired|not[_ -]?found|deleted|does not exist|invalid.{0,20}file[_ -]?id|file[_ -]?id.{0,20}invalid', detail, re.I):
            return
        named = set(re.findall(r'(?<![\w-])file-[A-Za-z0-9_-]+(?![\w-])', detail))
        if not named and len(ids) == 1 and re.search(r'\bfile\b|file_id', detail, re.I):
            named = ids
        for file_id in ids & named:
            self.invalidate(file_id)

    @contextmanager
    def _stage(self, name):
        started = time.monotonic()
        try:
            yield
        finally:
            self._record_stage(name, started)

    def _record_stage(self, name, started):
        with self.lock:
            stage = self._stages.setdefault(name, {'count': 0, 'elapsed_ms': 0})
            stage['count'] += 1
            stage['elapsed_ms'] += round((time.monotonic() - started) * 1000)

    def stats(self):
        with self.lock:
            stages = {name: dict(values) for name, values in self._stages.items()}
            return {'stages': stages, 'cache_hits': self._hits, 'reuploads': self._reuploads,
                    'transport_retries': len(self.retries),
                    'cleanup': dict(Counter(v['cleanup'] for v in self.files.values()))}

    @property
    def last_error(self):
        with self.lock:
            return next(reversed(self._errors.values()), None)

    def inline_error(self):
        with self.lock:
            if self._uploading:
                return '图片仍在上传，尚未收到全部文件引用'
            return self.last_error

    def _failed(self, method, digest, message):
        with self.lock:
            if method == 'POST':
                self._errors[digest] = message
            else:
                self._operation_errors[method] = message
            self.save()

    def save(self):
        from .gateway import dump
        with self.lock:
            dump(self.gateway.audit_dir / 'files.json', {
                'files': list(self.files.values()), 'last_error': self.last_error,
                'retries': self.retries, 'stats': self.stats(),
                'operation_errors': self._operation_errors})

    def call(self, method, path, data=None, content_type=None, timeout=None):
        self.gateway.profile.check_transport()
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

    def _upload(self, body, content_type, digest):
        # Only expiring, validated uploads. A broken connection can leave an
        # unacknowledged copy at the provider, so allow at most one replay.
        def post(timeout):
            with self.lock:
                if digest in self._attempted:
                    self._reuploads += 1
                self._attempted.add(digest)
            with self._stage('post'):
                return self.call('POST', '/files', body, content_type, timeout=timeout)

        deadline = time.monotonic() + UPLOAD_BUDGET_SECONDS
        timeout = min(self.gateway.profile.timeout_seconds, UPLOAD_BUDGET_SECONDS)
        try:
            return post(timeout)
        except OSError as exc:
            cause = exc.reason if isinstance(exc, urllib.error.URLError) else exc
            if (isinstance(exc, urllib.error.HTTPError) or not isinstance(cause, ConnectionError)
                    or deadline - time.monotonic() < 5):
                raise
            time.sleep(0.5)
            with self.lock:
                remaining = deadline - time.monotonic()
                if self._closing or remaining <= 0:
                    raise
                self.retries.append({'sha256': digest, 'reason': type(cause).__name__})
            return post(min(timeout, remaining))

    @staticmethod
    def _validate(value, size):
        # The SDK will switch to a smaller inline request on an unusable receipt.
        if (value.get('object') != 'file' or value.get('purpose') != 'user_data'
                or not isinstance(value.get('filename'), str) or not value['filename']
                or type(value.get('bytes')) is not int or value['bytes'] != size
                or type(value.get('created_at')) is not int or type(value.get('expires_at')) is not int
                or not 0 <= value['created_at'] < value['expires_at'] < 2**53
                or value['expires_at'] <= time.time() or value['expires_at'] - value['created_at'] > 86400):
            raise ValueError('Invalid temporary image response')

    def _resolve(self, body, content_type, digest, size):
        with self._idle:
            waiting = digest in self._pending
            if waiting:
                with self._stage('wait'):
                    if not self._idle.wait_for(lambda: digest not in self._pending or self._closing,
                                               timeout=UPLOAD_BUDGET_SECONDS):
                        raise TimeoutError('Shared image upload timed out')
            if self._closing:
                raise ConnectionAbortedError('Image service is closing')
            file_id = self._by_digest.get(digest)
            if file_id:
                record = self.files[file_id]
                if record['cleanup'] == 'pending' and record['expires_at'] > time.time() + REFRESH_MARGIN_SECONDS:
                    self._hits += 1
                    return {key: record[key] for key in RECEIPT_FIELDS}
                self.invalidate(file_id)
            if waiting:
                # A failed first upload must not trigger one replay per waiter.
                raise ValueError('Shared image upload unavailable')
            self._pending.add(digest)
        try:
            started = time.monotonic()
            value = self._upload(body, content_type, digest)
            elapsed_ms = round((time.monotonic() - started) * 1000)
            file_id = value.get('id', '')
            if not re.fullmatch(r'file-[A-Za-z0-9_-]+', file_id):
                raise ValueError('Invalid provider file id')
            receipt = {key: value[key] for key in RECEIPT_FIELDS if key in value}
            with self.lock:
                existing = self.files.get(file_id)
                if existing and (existing.get('ambiguous') or existing['sha256'] != digest):
                    # Never transfer delivery proof between different images.
                    self.invalidate(file_id)
                    existing.update(ambiguous=True, validated=False)
                    raise ValueError('Provider reused a file ID for different image bytes')
                # Own even an unusable response so close() can delete its ID.
                self.invalidate(file_id)
                cleanup = 'pending'
                if self._cleanup_started:
                    cleanup = 'expired' if _expiry(receipt) <= time.time() else 'expiry_pending'
                self.files[file_id] = {**receipt, 'sha256': digest, 'upload_elapsed_ms': elapsed_ms,
                                       'cleanup': cleanup}
                self._validate(receipt, size)
                self.files[file_id]['validated'] = True
                if not self._closing:
                    self._by_digest[digest] = file_id
            return receipt
        finally:
            with self._idle:
                self._pending.remove(digest)
                self._idle.notify_all()

    def handle(self, handler):
        path = urlsplit(handler.path).path.removeprefix('/v1').rstrip('/')
        method = handler.command
        digest = None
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
                with self.lock:
                    if self._closing:
                        return handler.reject(503, 'Image service is closing')
                    self._uploading += 1
                digest = hashlib.sha256(images[0][1]).hexdigest()
                with self._stage('resolve'):
                    value = self._resolve(body, content_type, digest, len(images[0][1]))
                self.save()
            elif method == 'GET' and path == '/files':
                # SDK quota recovery is restricted to files owned by this run.
                with self.lock:
                    values = [{key: v[key] for key in RECEIPT_FIELDS} for v in self.files.values()
                              if v.get('validated') and v.get('cleanup') != 'deleted']
                value = {'object': 'list', 'data': values, 'has_more': False}
            elif method in {'GET','DELETE'} and path.startswith('/files/'):
                file_id = path[7:]
                with self.lock:
                    owned = file_id in self.files
                if not owned:
                    return handler.reject(403, 'File does not belong to this recognition task')
                if method == 'DELETE':
                    # A failed or interrupted DELETE may already have removed the file.
                    self.invalidate(file_id)
                with self._stage(method.lower()):
                    value = self.call(method, path)
                if method == 'GET':
                    with self.lock:
                        if value.get('id') != file_id:
                            raise ValueError('Unexpected image received')
                        self._validate(value, self.files[file_id].get('bytes'))
                        self.files[file_id]['expires_at'] = value['expires_at']
                        self.save()
                else:
                    if value.get('id') != file_id or value.get('deleted') is not True:
                        raise ValueError('Image deletion was not confirmed')
                    with self.lock:
                        self.files[file_id]['cleanup'] = 'deleted'; self.save()
            else:
                return handler.reject(404, 'Unknown Files API operation')
        except urllib.error.HTTPError as exc:
            try:
                detail = self.gateway.provider_error(exc)
            except (OSError, HTTPException) as read_error:
                detail = '错误详情读取中断，' + type(read_error).__name__
            message = f'图片文件接口 HTTP {exc.code}：{detail}'
            if method == 'GET':
                self.invalidate(path[7:])
            if method in {'GET', 'DELETE'} and exc.code == 404:
                with self.lock:
                    self.files[path[7:]]['cleanup'] = 'deleted'
            self._failed(method, digest, message if method == 'POST' else f'HTTP {exc.code}')
            handler.reject(exc.code, message, 'image_upload_failed' if method == 'POST' else 'image_file_failed')
        except (OSError, HTTPException, ModelError, ValueError, TypeError) as exc:
            message = '图片文件接口失败：' + type(exc).__name__
            if method == 'GET':
                self.invalidate(path[7:])
            self._failed(method, digest, message)
            handler.reject(502, message, 'image_upload_failed' if method == 'POST' else 'image_file_failed')
        else:
            try:
                handler.reply_json(200, value)
            except OSError as exc:
                # The upstream request completed. Never replay it or attempt
                # a second reply when the local SDK has already disconnected.
                if digest:
                    self._failed(method, digest, '图片已上传，但本地回执未送达：' + type(exc).__name__)
            else:
                with self.lock:
                    if digest and self._errors.pop(digest, None):
                        self.save()
        finally:
            if digest:
                with self._idle:
                    self._uploading -= 1
                    self._idle.notify_all()

    def _remove(self, file_id, timeout):
        """Return an error category only. A 404 also confirms no file remains."""
        try:
            result = self.call('DELETE', '/files/' + file_id, timeout=timeout)
            if result.get('id') != file_id or result.get('deleted') is not True:
                raise ValueError('Image deletion was not confirmed')
        except urllib.error.HTTPError as exc:
            exc.close()
            if exc.code != 404:
                return f'HTTP {exc.code}'
        except (OSError, HTTPException, ModelError, ValueError, TypeError) as exc:
            return type(exc).__name__

    def close(self):
        deadline = time.monotonic() + CLEANUP_BUDGET_SECONDS
        with self._idle:
            if self._closing:
                return
            self._closing = True
            self._by_digest.clear()
            self._idle.notify_all()
            self._idle.wait_for(lambda: self._uploading == 0, timeout=min(10, CLEANUP_BUDGET_SECONDS))
            self._cleanup_started = True
            if not self.files:
                return
            # Reclaim the longest-lived files first. Never ask the provider
            # to delete an image that is already past its reported expiry.
            pending = sorted((key for key, v in self.files.items() if v['cleanup'] == 'pending'),
                             key=lambda key: _expiry(self.files[key]))
            remaining = len(pending)
            finished = False

        def worker():
            nonlocal remaining
            while True:
                with self._idle:
                    budget = deadline - time.monotonic()
                    if finished or not pending or budget <= 0:
                        return
                    file_id = pending.pop()
                    record = self.files[file_id]
                    if _expiry(record) <= time.time():
                        record['cleanup'] = 'expired'
                        remaining -= 1
                        self._idle.notify_all()
                        continue
                started = time.monotonic()
                error = self._remove(file_id, min(5, budget))
                with self._idle:
                    if finished or time.monotonic() > deadline:
                        return  # Late socket completion cannot rewrite the final audit.
                    self._record_stage('cleanup', started)
                    if error:
                        self._operation_errors['cleanup'] = error
                    record['cleanup'] = 'expiry_pending' if error else 'deleted'
                    remaining -= 1
                    self._idle.notify_all()

        # A socket timeout is not an end-to-end deadline. A pool context
        # manager would join a stuck worker even after its caller timed out.
        for _ in range(min(8, remaining)):
            threading.Thread(target=worker, daemon=True).start()
        with self._idle:
            while remaining and (budget := deadline - time.monotonic()) > 0:
                self._idle.wait_for(lambda: not remaining, timeout=min(2, budget))
                if remaining and time.monotonic() < deadline:
                    self.save()
            finished = True
            if remaining:
                self._operation_errors['cleanup'] = 'TimeoutError'
            for record in self.files.values():
                if record['cleanup'] != 'deleted':
                    record['cleanup'] = 'expired' if _expiry(record) <= time.time() else 'expiry_pending'
            self.save()
