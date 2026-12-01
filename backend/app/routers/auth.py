"""登录认证路由：POST /api/auth/login、GET /api/auth/me。"""

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from ..auth import create_token, require_auth, verify_credentials
from ..access import guest_read_only
from ..config import settings

router = APIRouter()

@router.get('/options')
def options():return {'guest_enabled':settings.guest_enabled}

@router.post('/guest')
def guest():
    if not settings.guest_enabled:raise HTTPException(403,'访客入口未启用')
    return {**create_token('访客','guest'),'username':'访客','role':'guest'}


class LoginRequest(BaseModel):
    username: str
    password: str


@router.post("/login")
def login(req: LoginRequest):
    if not verify_credentials(req.username, req.password):
        raise HTTPException(status_code=401, detail="账号或密码错误")
    result = create_token(req.username)
    return {
        "token": result["token"],
        "expires_at": result["expires_at"],
        "username": req.username,
        'role':'admin',
    }


@router.get("/me")
def me(username: str = Depends(require_auth)):
    """校验当前 token 是否有效，返回用户名。"""
    return {"username": username,'role':'guest' if guest_read_only.get() else 'admin'}
