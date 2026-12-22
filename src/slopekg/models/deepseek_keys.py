"""Named, write-once credentials for the project's official DeepSeek profiles."""
import base64
import json
import os
from pathlib import Path
import re
import tempfile
import uuid

DEFAULT_FILE = '.secrets/deepseek_api_key.txt'
_STORE = '.secrets/deepseek-keys.json'
_ORIGINAL = 'original'
_DEFAULT_NAME = '项目原 Key'


def official(url):
    return isinstance(url, str) and url.rstrip('/').lower() in (
        'https://api.deepseek.com', 'https://api.deepseek.com/v1')


def _path(root, filename):
    base = Path(root).resolve()
    path = base / filename
    if path.resolve() != path:
        raise ValueError('DeepSeek 密钥存储路径异常')
    return path


def _dpapi(data, protect):
    """Use the service user's Windows credential protection, without a UI prompt."""
    import ctypes as c

    class Blob(c.Structure):
        _fields_ = [('size', c.c_uint32), ('data', c.c_void_p)]

    buf = c.create_string_buffer(data)
    source, result = Blob(len(data), c.addressof(buf)), Blob()
    api = c.windll.crypt32
    fn = api.CryptProtectData if protect else api.CryptUnprotectData
    if not fn(c.byref(source), None, None, None, None, 1, c.byref(result)):
        raise ValueError('Windows 无法保护或读取密钥，请检查运行服务的用户账户')
    try:
        return c.string_at(result.data, result.size)
    finally:
        c.windll.kernel32.LocalFree(c.c_void_p(result.data))


def _seal(value):
    if os.name == 'nt':
        return {'dpapi': base64.b64encode(_dpapi(value.encode(), True)).decode('ascii')}
    # On POSIX the secret file is private to its owner (mkstemp, 0600).
    return {'value': value}


def _load(root):
    path = _path(root, _STORE)
    try:
        raw = path.read_text(encoding='utf-8')
    except FileNotFoundError:
        return {'active': _ORIGINAL, 'original_name': _DEFAULT_NAME, 'keys': {}}
    try:
        state = json.loads(raw)
        if (not isinstance(state['keys'], dict) or
                state['active'] not in {_ORIGINAL, *state['keys']}):
            raise ValueError
        for name in [state['original_name'], *(row['name'] for row in state['keys'].values())]:
            _validate_name(name)
        return state
    except (TypeError, KeyError, ValueError):
        raise ValueError('DeepSeek 密钥配置损坏，未切换或覆盖密钥') from None


def _write(root, state):
    path = _path(root, _STORE)
    path.parent.mkdir(exist_ok=True)
    f = tempfile.NamedTemporaryFile(dir=path.parent, mode='w', encoding='utf-8', delete=False)
    tmp = Path(f.name)
    try:
        with f:
            json.dump(state, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def _names(root, state):
    names = {}
    original = _path(root, DEFAULT_FILE)
    if original.is_file() and original.stat().st_size:
        names[_ORIGINAL] = state['original_name']
    names.update({uid: row['name'] for uid, row in state['keys'].items()})
    return names


def public(root):
    state = _load(root)
    names = _names(root, state)
    return {'active': state['active'] if state['active'] in names else None,
            'items': [{'id': uid, 'name': name} for uid, name in names.items()]}


def _read(root, state, uid):
    if uid == _ORIGINAL:
        try:
            return _path(root, DEFAULT_FILE).read_text(encoding='utf-8-sig').strip()
        except FileNotFoundError:
            return ''
    row = state['keys'][uid]
    try:
        if 'dpapi' in row and os.name == 'nt':
            return _dpapi(base64.b64decode(row['dpapi'], validate=True), False).decode('ascii')
        if os.name != 'nt' and isinstance(row.get('value'), str):
            return row['value']
    except (ValueError, TypeError):
        pass
    raise ValueError('无法读取已保存的 DeepSeek 密钥，请检查服务账户或运行环境')


def selected(root, uid=None):
    state = _load(root)
    uid = uid or state['active']
    if uid != _ORIGINAL and uid not in state['keys']:
        raise ValueError('原先使用的 DeepSeek 密钥不可用')
    return uid, _read(root, state, uid)


def _validate_name(name):
    if (not isinstance(name, str) or not 1 <= len(name.strip()) <= 40
            or not name.isprintable() or 'sk-' in name.lower()):
        raise ValueError('请填写 1 至 40 字的名称，不要把密钥填入名称')


def change(root, body):
    """Called under settings.LOCK. No operation can update the value of an existing ID."""
    state = _load(root)
    names = _names(root, state)
    op = body.get('operation')
    fields = {'deepseek_add': {'name', 'api_key'}, 'deepseek_switch': {'id'},
              'deepseek_rename': {'id', 'name'}, 'deepseek_delete': {'id', 'confirm_name'}}
    if op not in fields or set(body) != fields[op] | {'operation'}:
        raise ValueError('密钥只能在新增时填写')
    uid = body.get('id')
    if op != 'deepseek_add' and (not isinstance(uid, str) or uid not in names):
        raise ValueError('未找到该密钥，请刷新设置')
    if op == 'deepseek_delete':
        if uid == state['active']:
            raise ValueError('请先切换到其他密钥，再删除当前密钥')
        if body['confirm_name'] != names[uid]:
            raise ValueError('密钥名称已变化，请刷新后重新确认')
        if uid == _ORIGINAL:
            _path(root, DEFAULT_FILE).unlink()
            return
        del state['keys'][uid]
        _write(root, state)
        return
    if 'name' in body:
        _validate_name(body['name'])
        name = body['name'].strip()
        if any(n.casefold() == name.casefold() for k, n in names.items() if k != uid):
            raise ValueError('名称已使用，请换一个名称')
    if op == 'deepseek_add':
        key = body['api_key']
        if not isinstance(key, str) or not re.fullmatch(r'sk-[a-zA-Z0-9_-]{8,256}', key):
            raise ValueError('请填写完整的 DeepSeek API Key，不能包含空格或换行')
        if any(_read(root, state, k) == key for k in names):
            raise ValueError('这把密钥已保存，请直接按名称切换')
        uid = uuid.uuid4().hex
        state['keys'][uid] = {'name': name, **_seal(key)}
        if not names:
            state['active'] = uid
    elif op == 'deepseek_switch':
        value = _read(root, state, uid)
        if not value or any(c.isspace() for c in value):
            raise ValueError('密钥不可用，未切换')
        state['active'] = uid
    elif uid == _ORIGINAL:
        state['original_name'] = name
    else:
        state['keys'][uid]['name'] = name
    _write(root, state)
