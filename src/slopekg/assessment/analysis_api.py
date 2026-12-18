"""Direct multimodal calls. Keep the conversation and tool reasoning in memory only."""
import base64
import http.client
import json
import time
import urllib.error
import urllib.request

from ..models.model_client import CompatibleVisionClient, ModelError, _provider_opener
from ..models.settings import resolve
from ..models.transport import open_generation


def compact(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':'))


def inline(profile, image):
    mime = 'jpeg' if image.startswith(b'\xff\xd8') else 'png'
    url = 'data:image/' + mime + ';base64,' + base64.b64encode(image).decode('ascii')
    return {'type': 'image_url', **profile.image_options, 'image_url': {'url': url, **profile.image_url_options}}


class Incomplete(ModelError):
    pass


class DirectAPI:
    def __init__(self, root, profile=None, transport=None, cancel=None):
        self.profile = profile or resolve(root, 'professional')
        self.client = CompatibleVisionClient(self.profile, root)
        self.cancel = cancel
        self.transport = transport
        self.calls = []

    def answer(self, messages, tools=()):
        profile = self.profile
        data = {**profile.request_options, 'model': profile.model, 'stream': False,
                'messages': messages, profile.token_parameter: profile.max_output_tokens}
        if tools:
            data['tools'] = tools
        if self.transport:
            reply = self.transport(data)
        else:
            reply = self._request(data)
        choice = (reply.get('choices') or [{}])[0]
        finish = choice.get('finish_reason')
        message = choice.get('message') or {}
        self.calls.append(dict(id=reply.get('id'), model=reply.get('model', profile.model),
                               finish=finish, usage=reply.get('usage'), limit=data[profile.token_parameter]))
        if finish not in ('stop', 'tool_calls') or (finish == 'tool_calls' and not message.get('tool_calls')):
            raise Incomplete('模型输出被截断或未完整结束，请拆分方法重新分析。')
        if not message.get('tool_calls') and not (message.get('content') or '').strip():
            raise Incomplete('模型未交付正文。')
        for call in message.get('tool_calls') or []:
            call.pop('index', None)
        return {k: v for k, v in message.items() if k in ('role', 'content', 'reasoning_content', 'tool_calls')}

    def _request(self, data):
        profile = self.profile
        payload = compact(data).encode()
        for attempt in range(3):
            if self.cancel and self.cancel.is_set():
                raise ModelError('请求已取消')
            req = urllib.request.Request(profile.base_url.rstrip('/') + '/chat/completions',
                data=payload, headers={'Content-Type':'application/json',
                                       'Authorization':'Bearer ' + self.client._key()})
            try:
                with open_generation(profile, req, _provider_opener(profile).open) as response:
                    return json.load(response)
            except urllib.error.HTTPError as exc:
                exc.close()
                if exc.code not in (408,429,500,502,503,504):
                    raise ModelError(f'模型请求失败（HTTP {exc.code}），请检查模型权限、额度及输入规模。') from None
                reason = f'HTTP {exc.code}'
            except (OSError, ValueError, http.client.HTTPException) as exc:
                reason = type(getattr(exc,'reason',exc)).__name__
            self.calls.append(dict(model=profile.model,finish='transport_error',error=reason,
                                   limit=data[profile.token_parameter]))
            if attempt < 2:
                wait = self.cancel.wait if self.cancel else time.sleep
                wait(3 * (attempt+1))
        raise ModelError(f'重试后仍未收到完整模型响应（{reason}），可单独重新分析。')
