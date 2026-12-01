"""登录认证：基于 HMAC 签名的轻量 token，零第三方依赖。

适用于个人单账号工具：登录校验 .env 中配置的账号密码，签发带过期时间的
token；后续请求通过 require_auth 依赖校验 token。token 结构为
`<base64url(payload)>.<hmac_sha256 签名>`，payload 含用户名与过期时间戳。
"""

import base64
import hashlib
import hmac
import json
import time
from typing import Optional

from fastapi import Header, HTTPException, Request

from .config import settings


def _sign(raw: str) -> str:
    return hmac.new(
        settings.auth_secret.encode(), raw.encode(), hashlib.sha256
    ).hexdigest()


def _b64encode(data: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")


def _b64decode(raw: str) -> dict:
    pad = "=" * (-len(raw) % 4)
    return json.loads(base64.urlsafe_b64decode(raw + pad))


def _credential_tag() -> str:
    """绑定当前账号密码，凭据变化后旧 token 自动失效。"""
    return _sign(json.dumps(["credentials-v1", settings.auth_username, settings.auth_password]))


def create_token(username: str, role: str = 'admin') -> dict:
    """签发 token，返回 {token, expires_at}（expires_at 为 Unix 秒）。"""
    if role not in ('admin','guest'):raise ValueError('Invalid role')
    expires_at = int(time.time()) + (min(settings.auth_token_ttl,7200) if role=='guest' else settings.auth_token_ttl)
    raw = _b64encode({"u": username, "exp": expires_at, "cv": _credential_tag(), 'r':role})
    return {"token": f"{raw}.{_sign(raw)}", "expires_at": expires_at}


def principal(token: str) -> Optional[dict]:
    """校验 token，有效则返回用户名，否则返回 None。"""
    if not token or "." not in token:
        return None
    raw, sig = token.rsplit(".", 1)
    if not hmac.compare_digest(sig.encode(), _sign(raw).encode()):
        return None
    try:
        payload = _b64decode(raw)
    except Exception:
        return None
    if not isinstance(payload, dict):
        return None
    expires_at = payload.get("exp")
    if type(expires_at) is not int or expires_at <= time.time():
        return None
    role=payload.get('r','admin')
    if role not in ('admin','guest') or (role=='guest' and not settings.guest_enabled):
        return None
    if payload.get("u") != (settings.auth_username if role=='admin' else '访客'):
        return None
    credential_tag = payload.get("cv")
    if not isinstance(credential_tag, str) or not hmac.compare_digest(
        credential_tag.encode(), _credential_tag().encode()
    ):
        return None
    return {'username':payload['u'],'role':role}


def verify_token(token: str) -> Optional[str]:
    identity=principal(token)
    return identity['username'] if identity else None


def bearer_token(value):
    value=value.strip()
    return value[7:].strip() if value.lower().startswith('bearer ') else value


def verify_credentials(username: str, password: str) -> bool:
    """校验账号密码（常量时间比较，避免时序侧信道）。"""
    return hmac.compare_digest((username or "").encode(), settings.auth_username.encode()) and hmac.compare_digest(
        (password or "").encode(), settings.auth_password.encode()
    )


GUEST_GET = {
    '/api/auth/me','/api/stocks','/api/stocks/industries','/api/stocks/{code}',
    '/api/stocks/{code}/daily-history','/api/bars/{code}', '/api/overview/dashboard',
    '/api/overview/trade-dates','/api/overview/market-history','/api/overview/index-bars/{code}',
    '/api/overview/limit-up','/api/overview/limit-down','/api/overview/opened-limit',
    '/api/overview/top-gainers','/api/overview/sectors-daily','/api/review/limit-ladder','/api/review/limit-performance',
    '/api/etfs/dashboard','/api/etfs/list','/api/etfs/categories','/api/etfs/gainers',
    '/api/financial/statements','/api/financial/highlight-rank',
}


def require_auth(authorization: str = Header(default=""), request: Request = None) -> str:
    """FastAPI 依赖：从 Authorization 头校验 Bearer token，失败抛 401。"""
    token = bearer_token(authorization)
    identity = principal(token)
    if not identity:
        raise HTTPException(status_code=401, detail="未登录或登录已过期")
    if identity['role']=='guest':
        route=getattr(request.scope.get('route'),'path','') if request is not None else ''
        allowed=request is not None and ((request.method=='GET' and route in GUEST_GET) or
            (request.method=='POST' and route=='/api/financial/compare'))
        if not allowed:raise HTTPException(403,'访客仅可查看公共行情，不能访问个人记录或执行管理操作')
    return identity['username']
