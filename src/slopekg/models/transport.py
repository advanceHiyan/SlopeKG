"""Maximum-budget negotiation for private deployments; never retry generation failures."""
import base64
import io
import json
import re
import urllib.error
import urllib.request

from .prompts import Agent
from .model_client import CompatibleVisionClient, ModelError, _provider_opener


def remaining_budget(message, context):
    # Only a provider's explicit pre-generation token-count rejection is usable.
    maximum = re.search(r'maximum context length is\s+(\d+)', message, re.I)
    count = re.search(r'(\d+)\s+(?:tokens?\s+)?in (?:the )?(?:messages|prompt)', message, re.I)
    if not count:
        count = re.search(r'(?:your messages resulted in|has)\s+(\d+)\s+(?:input\s+)?tokens', message, re.I)
    if not count:
        count = re.search(r'(\d+)\s+input tokens', message, re.I)
    if maximum and count and int(maximum[1]) == context:
        value = context-int(count[1])
        if 0 < value < context:
            return value
    return None


def open_generation(profile, request, transport):
    profile.check_transport()
    try:
        return transport(request, timeout=profile.timeout_seconds)
    except urllib.error.HTTPError as exc:
        if exc.code != 400 or profile.output_budget != 'server_remaining':
            raise
        body = exc.read()
        allowed = remaining_budget(body.decode('utf-8', errors='replace'), profile.context_window)
        if allowed is None:
            exc.fp = io.BytesIO(body)
            raise
        payload = json.loads(request.data)
        if allowed >= payload[profile.token_parameter]:
            exc.fp = io.BytesIO(body)
            raise
        exc.close()
        payload[profile.token_parameter] = allowed
        request.data = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        # Exactly one retry, only after definitive validation failure (no tokens generated).
        profile.check_transport()
        return transport(request, timeout=profile.timeout_seconds)


def read_page(profile, root, png):
    if profile.kind != 'ocr':
        raise ModelError('页面识字只能使用 OCR 模型')
    payload = {'model': profile.model, 'stream': False,
               profile.token_parameter: profile.max_output_tokens,
               'messages': [{'role': 'user', 'content': [
                   {'type': 'text', 'text': Agent.OCR_REQUEST},
                   {'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,'+base64.b64encode(png).decode('ascii')}}]}],
               **profile.request_options}
    client = CompatibleVisionClient(profile, root)
    request = urllib.request.Request(profile.base_url.rstrip('/')+'/chat/completions',
        data=json.dumps(payload).encode(), headers={'Content-Type':'application/json','Authorization':'Bearer '+client._key()})
    opener = _provider_opener(profile)
    try:
        with open_generation(profile, request, opener.open) as response:
            result = json.load(response)
    except urllib.error.HTTPError as exc:
        raise ModelError(f'OCR HTTP {exc.code}；本页未识别完成') from None
    choices = result.get('choices', [])
    if len(choices) != 1 or choices[0].get('finish_reason') != 'stop':
        raise ModelError('OCR 输出未完整结束；本页识别失败')
    content = choices[0].get('message', {}).get('content')
    if not isinstance(content, str) or not content.strip():
        raise ModelError('OCR 未返回可读文字；需核对原页')
    return {'text': content, 'model': profile.model, 'usage': result.get('usage', {}),
            'requested_max_output_tokens': json.loads(request.data)[profile.token_parameter],
            'reading_mode': 'ocr', 'image_viewed': False,
            'limitation': Agent.OCR_LIMITATION}
