"""请求级访客上下文，ASGI 到同步端点的线程上下文中保持一致。"""
from contextvars import ContextVar

guest_read_only = ContextVar('stocks_guest_read_only', default=False)


class GuestContextMiddleware:
    def __init__(self, app):self.app=app
    async def __call__(self,scope,receive,send):
        from .auth import principal,bearer_token
        headers=dict(scope.get('headers',[]))
        value=headers.get(b'authorization',b'').decode('latin1')
        identity=principal(bearer_token(value)) if scope['type']=='http' else None
        token=guest_read_only.set(bool(identity and identity['role']=='guest'))
        try:await self.app(scope,receive,send)
        finally:guest_read_only.reset(token)
