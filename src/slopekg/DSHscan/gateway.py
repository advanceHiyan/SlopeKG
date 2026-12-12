"""Loopback-only DSH transport: project credentials stay outside the agent.

The gateway records call receipts and enforces the provider output ceiling
on every generation, including SDK auxiliary calls.
"""
from __future__ import annotations

import hashlib
import base64
import json
import secrets
import threading
import time
import urllib.error
import urllib.request
from contextlib import AbstractContextManager
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from ..models.model_client import CompatibleVisionClient, ModelProfile, ModelError, _provider_opener
from ..models.transport import open_generation, read_page
from .files import AgentFiles


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def dump(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    # Windows may briefly deny replacement while a UI reader/antivirus owns a
    # handle. Keep the old complete JSON visible and retry the atomic replace;
    # a transient status-write collision must not terminate the running SDK.
    for attempt in range(12):
        try:
            temporary.replace(path)
            break
        except PermissionError:
            if attempt == 11: raise
            time.sleep(0.05*(attempt+1))


DOCUMENT_TOOLS = frozenset({'list_files','read_text','search_text','view_image','read_page','write_text','write_json','check_outputs'})
ASSESSMENT_TOOLS = frozenset({'get_rule_context','get_case_evidence','calculate','submit_assessment'})


class AgentGateway(AbstractContextManager):
    def __init__(self, profile: ModelProfile, root: Path, audit_dir: Path, *, max_calls=None, transport=None,
                 allowed_tools=None, capture_exchange=False, ocr_profile=None):
        self.profile = profile
        self.audit_dir = Path(audit_dir)
        self.max_calls = max_calls
        self.secret = secrets.token_urlsafe(32)
        self._key = None
        self._root = Path(root)
        self._lock = threading.Lock()
        self.receipts = []
        self.local_rejections = []
        self.transport = transport or _provider_opener(profile).open
        self.ocr_profile = ocr_profile
        self.ocr_receipts = []
        self.allowed_tools = DOCUMENT_TOOLS if allowed_tools is None else frozenset(allowed_tools)
        if not self.allowed_tools or not self.allowed_tools <= DOCUMENT_TOOLS | ASSESSMENT_TOOLS:
            raise ValueError('Unsupported gateway tool capability')
        self.capture_exchange = bool(capture_exchange)
        self.server = None
        self.files = AgentFiles(self)

    def __enter__(self):
        self._key = CompatibleVisionClient(self.profile, self._root)._key()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'

            def log_message(self, *_args):
                pass

            def reject(self, status, message, code=None):
                error = {'message': message, 'type': 'invalid_request_error'}
                if code is not None: error['code'] = code
                self.reply_json(status, {'error': error})

            def reply_json(self, status, value):
                body = json.dumps(value, ensure_ascii=False).encode('utf-8')
                self.send_response(status)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(body)))
                self.send_header('Connection', 'close')
                self.end_headers()
                self.close_connection = True
                self.wfile.write(body)

            def do_GET(self):
                if self.headers.get('Authorization') != 'Bearer ' + owner.secret:
                    return self.reject(401, 'Invalid local gateway credential')
                return owner.files.handle(self)

            do_DELETE = do_GET

            def do_POST(self):
                if self.headers.get('Authorization') != 'Bearer ' + owner.secret:
                    return self.reject(401, 'Invalid local gateway credential')
                if self.path == '/ocr':
                    return owner.ocr(self)
                if self.path.rstrip('/') in {'/files', '/v1/files'}:
                    return owner.files.handle(self)
                if self.path.rstrip('/') not in {'/chat/completions', '/v1/chat/completions'}:
                    return self.reject(404, 'Unknown model endpoint')
                try:
                    size = int(self.headers.get('Content-Length', '0'))
                    if not 0 < size <= 48 * 1024 * 1024:
                        message = f'模型请求体为 {size/1048576:.2f} MiB，超过 48 MiB 上限；未发送到模型。'
                        with owner._lock:
                            owner.local_rejections.append({'code':'request_body_too_large','at':utc_now(),
                                'request_bytes':size,'message':message,'sent_to_provider':False})
                            dump(owner.audit_dir / 'local-rejections.json', owner.local_rejections)
                        return self.reject(413, message, 'request_body_too_large')
                    payload = json.loads(self.rfile.read(size))
                    if payload.get('model') != owner.profile.model:
                        return self.reject(400, 'Model differs from the frozen project profile')
                    names = {t.get('function',{}).get('name') for t in payload.get('tools',[])}
                    if names-owner.allowed_tools:
                        return self.reject(400, 'SDK tool catalog changed; compatibility check required')
                    stale = owner.files.expired_references(payload.get('messages', []))
                    if stale:
                        # The SDK can refresh these exact IDs once. No provider
                        # request has been made, so no generation receipt is due.
                        return self.reject(400, 'Expired file IDs: ' + ', '.join(stale))
                    with owner._lock:
                        if owner.max_calls is not None and len(owner.receipts) >= owner.max_calls:
                            # This request never reaches the provider. Keep its terminal
                            # cause separate from billable generation receipts and usage.
                            owner.local_rejections.append({'code': 'generation_call_limit', 'at': utc_now(),
                                'limit': owner.max_calls, 'sent_to_provider': False})
                            dump(owner.audit_dir / 'local-rejections.json', owner.local_rejections)
                            return self.reject(400, 'Run generation-call limit reached; task remains incomplete',
                                               code='generation_call_limit')
                        number = len(owner.receipts) + 1
                        receipt = {'number': number, 'started_at': utc_now(), 'status': 'started'}
                        owner.receipts.append(receipt)
                    owner.forward(self, payload, receipt)
                except (ValueError, TypeError, KeyError):
                    self.reject(400, 'Invalid JSON request')

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.server.daemon_threads = True
        self.url = 'http://127.0.0.1:' + str(self.server.server_port)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        return self

    def ocr(self, handler):
        if self.ocr_profile is None:
            return handler.reject(400, '本任务未配置 OCR')
        receipt = None
        try:
            size = int(handler.headers.get('Content-Length', '0'))
            if not 0 < size <= 32*1024*1024: raise ValueError('OCR 图像超过请求上限')
            data = json.loads(handler.rfile.read(size))
            png = base64.b64decode(data['png'], validate=True)
            if not png.startswith(b'\x89PNG\r\n\x1a\n'): raise ValueError('OCR 只接受本任务生成的 PNG')
            with self._lock:
                if self.max_calls is not None and len(self.ocr_receipts) >= self.max_calls:
                    raise ValueError('已达到本任务 OCR 调用上限；未继续发送')
                receipt = {'number': len(self.ocr_receipts)+1, 'started_at': utc_now(), 'status':'started',
                           'image_sha256':hashlib.sha256(png).hexdigest(),'model':self.ocr_profile.model}
                self.ocr_receipts.append(receipt)
            result = read_page(self.ocr_profile, self._root, png)
            receipt.update(status='complete', usage=result['usage'], requested_max_output_tokens=result['requested_max_output_tokens'])
            handler.reply_json(200, result)
        except (ValueError, KeyError, TypeError, OSError, ModelError) as exc:
            if receipt is not None: receipt.update(status='failed')
            handler.reject(400, str(exc) if isinstance(exc, (ModelError,ValueError)) else 'OCR 请求失败；请检查 VPN 与模型设置')
        finally:
            if receipt is not None:
                receipt['finished_at'] = utc_now()
                with self._lock: dump(self.audit_dir/'ocr-receipts.json', self.ocr_receipts)

    def provider_error(self, exc):
        try:
            raw = exc.read(8192).decode('utf-8', errors='replace')
            try:
                value = json.loads(raw)
                detail = str(value.get('error', {}).get('message') or raw)
            except (ValueError, AttributeError):
                detail = raw
            return detail.replace(self._key or '\0', '[redacted]').replace(self.secret, '[redacted]')[:2048]
        finally:
            exc.close()

    def forward(self, handler, payload, receipt):
        started = time.monotonic()
        number = receipt['number']
        token_parameter = ('max_tokens' if self.profile.base_url.rstrip('/') == 'https://api.deepseek.com'
                           else self.profile.token_parameter)
        payload.pop('max_completion_tokens', None)
        payload.pop('max_output_tokens', None)
        payload.pop('max_tokens', None)
        payload[token_parameter] = self.profile.max_output_tokens
        if self.profile.base_url.rstrip('/') != 'https://api.deepseek.com':
            payload.pop('thinking', None)
            payload.pop('reasoning_effort', None)
        payload.update(self.profile.request_options)
        payload['stream'] = True
        payload['stream_options'] = {**payload.get('stream_options', {}), 'include_usage': True}
        # These are non-model diagnostics from DSH; do not upload local logs.
        payload.pop('dsh_session_log', None)
        payload.pop('dsh_plugin_packages', None)
        body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        if self.capture_exchange:
            dump(self.audit_dir / f'{number:04d}.request.json', payload)
        receipt.update(requested_max_output_tokens=payload[token_parameter],
                       request_bytes=len(body),
                       request_sha256=hashlib.sha256(body).hexdigest(),
                       usage=None, finish_reasons=[], stream_done=False)
        request = urllib.request.Request(self.profile.base_url.rstrip('/') + '/chat/completions',
            data=body, method='POST',
            headers={'Authorization': 'Bearer ' + self._key, 'Content-Type': 'application/json'})
        sent_headers = False
        try:
            images = [part for message in payload.get('messages', [])
                      if isinstance(message.get('content'), list) for part in message['content']]
            receipt['file_images'] = sum(p.get('type') == 'file' and bool(p.get('file_id')) for p in images)
            receipt['inline_images'] = sum(p.get('type') == 'image_url' for p in images)
            # Bind completed requests to the actual image bytes, not just tool invocations.
            refs = {part['file_id'] for part in images
                    if part.get('type')=='file' and isinstance(part.get('file_id'),str)}
            with self.files.lock:
                records = [self.files.files.get(key,{}) for key in refs]
                valid = all(r.get('validated') and r['cleanup']=='pending' for r in records)
                hashes = {r.get('sha256') for r in records}
            if not valid:
                receipt.update(status='local_rejection',error='图片引用无效或来源冲突，未发送到模型。')
                return handler.reject(400,receipt['error'])
            for part in images:
                if part.get('type') != 'image_url':
                    continue
                inline = part.get('image_url')
                url = inline.get('url') if isinstance(inline,dict) else None
                if isinstance(url,str) and url.startswith('data:image/') and ';base64,' in url:
                    try:
                        hashes.add(hashlib.sha256(base64.b64decode(url.split(',',1)[1],validate=True)).hexdigest())
                    except ValueError:
                        pass  # Cannot be evidence of a delivered page.
            receipt['image_hashes'] = sorted(h for h in hashes if h)
            if (receipt['inline_images'] or receipt['file_images']) and 'image' not in self.profile.input_modalities:
                receipt.update(status='local_rejection',error='纯文本模型不能接收图像')
                return handler.reject(400, receipt['error'])
            if len(body) > 48 * 1024 * 1024:
                receipt.update(status='local_rejection', error='模型请求超过 48 MiB，未发送；需使用图片文件引用。')
                return handler.reject(413, receipt['error'], 'request_body_too_large')
            if receipt['inline_images'] and (error := self.files.inline_error()):
                receipt.update(status='local_rejection', error=error + '；已停止内嵌回退，避免遗漏页面或再次超限。')
                return handler.reject(400, receipt['error'], 'image_upload_failed')
            with open_generation(self.profile, request, self.transport) as upstream:
                receipt['initial_requested_max_output_tokens'] = receipt['requested_max_output_tokens']
                receipt['requested_max_output_tokens'] = json.loads(request.data)[token_parameter]
                receipt.update(request_bytes=len(request.data),request_sha256=hashlib.sha256(request.data).hexdigest())
                if self.capture_exchange: dump(self.audit_dir / f'{number:04d}.request.json', json.loads(request.data))
                receipt['http_status'] = upstream.status
                handler.send_response(upstream.status)
                handler.send_header('Content-Type', 'text/event-stream; charset=utf-8')
                handler.send_header('Connection', 'close')
                handler.end_headers()
                handler.close_connection = True
                sent_headers = True
                capture = None
                if self.capture_exchange:
                    self.audit_dir.mkdir(parents=True, exist_ok=True)
                    capture = (self.audit_dir / f'{number:04d}.response.sse').open('wb')
                try:
                    while True:
                        line = upstream.readline()
                        if not line:
                            break
                        if capture:
                            capture.write(line)
                        handler.wfile.write(line)
                        handler.wfile.flush()
                        if not line.startswith(b'data:'):
                            continue
                        data = line[5:].strip()
                        if data == b'[DONE]':
                            receipt['stream_done'] = True
                            continue
                        try:
                            event = json.loads(data)
                        except ValueError:
                            receipt['malformed_sse'] = True
                            continue
                        if event.get('usage'):
                            receipt['usage'] = event['usage']
                        if event.get('model'):
                            receipt['response_model'] = event['model']
                        for choice in event.get('choices', []):
                            if choice.get('finish_reason'):
                                receipt['finish_reasons'].append(choice['finish_reason'])
                finally:
                    if capture:
                        capture.close()
                reasons = receipt['finish_reasons']
                receipt['status'] = ('complete' if receipt['stream_done'] and reasons
                    and all(v in {'stop', 'tool_calls'} for v in reasons)
                    and not receipt.get('malformed_sse') else 'incomplete')
                receipt['truncated'] = any(v in {'length', 'max_tokens'} for v in reasons)
        except urllib.error.HTTPError as exc:
            detail = self.provider_error(exc)
            if exc.code in (400,404,410):
                self.files.reject_references(refs, detail)
            receipt.update(status='http_error', http_status=exc.code,
                           error=f'模型请求 HTTP {exc.code}（{len(body)/1048576:.2f} MiB）：{detail}')
            if not sent_headers:
                handler.reject(exc.code, receipt['error'])
        except (OSError, ValueError, ModelError) as exc:
            receipt.update(status='transport_error', error_type=type(exc).__name__)
            if not sent_headers:
                handler.reject(502, 'Provider transport failed; no automatic gateway retry')
        finally:
            receipt.update(finished_at=utc_now(), elapsed_seconds=round(time.monotonic()-started, 3))
            dump(self.audit_dir / f'{number:04d}.receipt.json', receipt)
            with self._lock:
                dump(self.audit_dir / 'receipts.json', self.receipts)

    def __exit__(self, *_args):
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.thread.join(timeout=5)
        try:
            self.files.close()
        finally:
            self._key = None

    def usage(self):
        fields = ('prompt_tokens', 'completion_tokens', 'total_tokens',
                  'prompt_cache_hit_tokens', 'prompt_cache_miss_tokens')
        return {**{k: sum((r.get('usage') or {}).get(k, 0) for r in self.receipts) for k in fields},
                'ocr_requests':len(self.ocr_receipts),
                'ocr_usage':{k:sum((r.get('usage') or {}).get(k,0) for r in self.ocr_receipts) for k in fields},
                'requests': len(self.receipts),
                'requests_without_usage': sum(r.get('usage') is None for r in self.receipts),
                'incomplete_requests': sum(r['status'] != 'complete' for r in self.receipts)}
