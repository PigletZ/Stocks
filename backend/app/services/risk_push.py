"""Opt-in, payload-free Web Push. No market, user or account data leaves the service."""
import base64
from datetime import timedelta
import hashlib
import json
import os
import re
from urllib.parse import urlsplit

from fastapi import HTTPException
import requests
from sqlmodel import select
from sqlalchemy import update, delete, func

from ..config import settings
from ..models import DecisionPlan, RiskSubscription
from .holding_scope import SH, utc
from .runtime_state import RuntimeStore, utc_now
from .short_term import current_events

PUSH_HOSTS = {'web.push.apple.com', 'fcm.googleapis.com', 'updates.push.services.mozilla.com'}


def check_endpoint(value):
    if not re.fullmatch(r'https://[a-z0-9.-]+/[a-zA-Z0-9_./:=+~-]{16,2048}', value) or (
            urlsplit(value).netloc not in PUSH_HOSTS or '..' in value):
        raise HTTPException(422, '当前推送服务暂不支持')


def b64(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b'=').decode('ascii')


def signing_key(create=False):
    from cryptography.hazmat.primitives import serialization as enc
    from cryptography.hazmat.primitives.asymmetric import ec
    path = RuntimeStore().directory / 'webpush-key.pem'
    if create and not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        key = ec.generate_private_key(ec.SECP256R1())
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'wb') as out:
            out.write(key.private_bytes(enc.Encoding.PEM, enc.PrivateFormat.PKCS8, enc.NoEncryption()))
    return enc.load_pem_private_key(path.read_bytes(), password=None)


def public_key(key):
    from cryptography.hazmat.primitives import serialization as enc
    return b64(key.public_key().public_bytes(enc.Encoding.X962, enc.PublicFormat.UncompressedPoint))


def registration(session, endpoint, action):
    check_endpoint(endpoint)
    fingerprint = hashlib.sha256(endpoint.encode()).hexdigest()
    item = session.get(RiskSubscription, fingerprint)
    if action == 'disable':
        if item:
            session.delete(item)
            session.commit()
        return {'enabled': False}
    if action == 'enable' and not item:
        if not settings.public_host:
            raise HTTPException(503, '缺少推送服务配置')
        if session.exec(select(func.count()).select_from(RiskSubscription)).one() >= 12:
            raise HTTPException(409, '设备数已满，请先停用旧设备')
        item = RiskSubscription(fingerprint=fingerprint, endpoint=endpoint,
                                created_at=utc_now().replace(tzinfo=None))
        session.add(item)
        session.commit()
    return {'enabled': bool(item), 'retrying': bool(item and item.failures)}


def send(endpoint, now, key):
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
    check_endpoint(endpoint)
    claims = {'aud': 'https://' + urlsplit(endpoint).netloc, 'exp': int(now.timestamp()) + 3600,
              'sub': 'https://' + settings.public_host}
    token = b64(b'{"typ":"JWT","alg":"ES256"}') + '.' + b64(json.dumps(claims).encode())
    r, s = decode_dss_signature(key.sign(token.encode(), ec.ECDSA(hashes.SHA256())))
    signed = token + '.' + b64(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))
    headers = {'Authorization': 'vapid t=' + signed + ', k=' + public_key(key),
               'TTL': '900', 'Urgency': 'high', 'Topic': 'stocks-risk'}
    with requests.post(endpoint, data=b'', headers=headers, allow_redirects=False, timeout=(3, 5)) as response:
        return response.status_code


def pending(events, item, now):
    day = str(utc(now).astimezone(SH).date())
    previous = json.loads(item.delivered)
    states = previous.get('events', {}) if previous.get('day') == day else {}
    changed = False
    for event in events:
        if (not event.notify or event.notify_after > now or event.detected_at <= item.created_at
                or event.detected_at > now
                or event.detected_at < now - timedelta(minutes=45) or str(event.business_date) != day
                or not event.kind.startswith('risk_')):
            continue
        before = states.get(event.event_key)
        level = event.level if event.active else 0
        if (level and (not before or before[0] != event.cycle or level > before[1])) or (
                not level and before and before[1] and before[0] == event.cycle):
            states[event.event_key] = [event.cycle, level]
            changed = True
    if changed:
        return json.dumps({'day': day, 'events': states}, sort_keys=True)


def dispatch(session, now=None, deliver=send):
    stamp = utc(now or utc_now())
    day, cutoff = stamp.astimezone(SH).date(), stamp.replace(tzinfo=None)
    subs = session.exec(select(RiskSubscription)).all()
    if not subs:
        return 0
    events = [e for mode in ('intraday', 'close') for e in current_events(session, day, mode)]
    codes = {e.subject for e in events if e.kind == 'risk_plan_floor'}
    if codes:
        # A delayed reminder must never point to a superseded or ended plan.
        latest = dict(session.exec(select(DecisionPlan.code, func.max(DecisionPlan.id)).where(
            DecisionPlan.code.in_(codes), DecisionPlan.created_at <= cutoff).group_by(DecisionPlan.code)).all())
        events = [e for e in events if e.kind != 'risk_plan_floor' or
                  (e.subject in latest and json.loads(e.snapshot_json).get('plan_version') == latest[e.subject])]
    session.expunge_all()
    session.rollback()
    sent = 0
    for item in subs:
        if item.retry_at and item.retry_at > cutoff:
            continue
        state = pending(events, item, cutoff)
        if not state:
            continue
        try:
            status = deliver(item.endpoint, stamp, signing_key())
        except (requests.RequestException, HTTPException, OSError, ValueError):
            status = 503
        if status in (404, 410):
            stmt = delete(RiskSubscription)
        elif 200 <= status < 300:
            stmt = update(RiskSubscription).values(delivered=state, retry_at=None, failures=0)
            sent += 1
        else:
            wait = min(15, 2 ** min(item.failures, 4))
            stmt = update(RiskSubscription).values(retry_at=cutoff+timedelta(minutes=wait),
                                                    failures=item.failures+1)
        session.exec(stmt.where(RiskSubscription.fingerprint == item.fingerprint,
                                RiskSubscription.created_at == item.created_at))
        session.commit()
    return sent
