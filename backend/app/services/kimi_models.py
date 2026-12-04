"""Follow newer verified stable Kimi Code Pro models for AI reviews."""
import json
import re
import threading
import time

import requests

from ..config import settings
from .runtime_state import RuntimeStore


CODE_ENDPOINTS = {'https://api.kimi.com/coding/v1', 'https://api.kimi.ai/coding/v1'}
CLIENT_ID = 'Stocks-Review-Assistant/1.0'
STATE = 'kimi-review-model'
CHECK_INTERVAL = 24 * 60 * 60
_lock = threading.Lock()


def pro_version(model):
    matched = re.fullmatch(r'k(\d{1,3})(?:\.(\d{1,3}))?(?:\.(\d{1,3}))?-pro', model)
    return tuple(int(part or 0) for part in matched.groups()) if matched else None


def discover_pro(base, minimum):
    headers = {'Authorization': 'Bearer ' + settings.ai_api_key, 'User-Agent': CLIENT_ID}
    with requests.get(base + '/models', headers=headers, timeout=(4, 8), stream=True, allow_redirects=False) as response:
        if response.status_code != 200:
            return None
        data = bytearray()
        for chunk in response.iter_content(chunk_size=8192):
            data.extend(chunk)
            if len(data) > 256 * 1024:
                raise ValueError('Kimi model catalogue exceeded limit')
    models = json.loads(data)['data']
    eligible = []
    for entry in models:
        identifier = entry.get('id') if isinstance(entry, dict) else None
        version = pro_version(identifier) if isinstance(identifier, str) else None
        if version is not None and version >= minimum:
            eligible.append((version, identifier))
    return max(eligible)[1] if eligible else None


def resolve_model(*, refresh=False):
    fixed = settings.ai_model
    base = settings.ai_base_url.rstrip('/')
    minimum = pro_version(fixed)
    if not settings.ai_model_auto_update or not settings.ai_api_key or base not in CODE_ENDPOINTS or minimum is None:
        return fixed
    store = RuntimeStore()
    cached = store.read(STATE) or {}
    if cached.get('base') != base or cached.get('fixed') != fixed:
        cached = {}
    active = cached.get('model')
    version = pro_version(active) if isinstance(active, str) else None
    active = active if version is not None and version >= minimum else fixed
    checked = cached.get('checked_at')
    now = time.time()
    if not refresh or isinstance(checked, (int, float)) and 0 <= now - checked < CHECK_INTERVAL:
        return active
    if not _lock.acquire(blocking=False):
        return active
    previous = active
    try:
        from .review_ai import AuditUnavailable, verify_review_model
        try:
            candidate = discover_pro(base, pro_version(active))
            if candidate and pro_version(candidate) > pro_version(active):
                verify_review_model(candidate)
                active = candidate
        except (AuditUnavailable, requests.RequestException, ValueError, TypeError, KeyError):
            pass
        try:
            store.write(STATE, {'base': base, 'fixed': fixed, 'model': active, 'checked_at': now})
        except OSError:
            return previous
        return active
    finally:
        _lock.release()
