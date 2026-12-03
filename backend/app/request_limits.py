"""Bound request rates and concurrent work on the public entry points."""
from collections import OrderedDict, deque
from math import ceil
from time import monotonic

from starlette.responses import JSONResponse

from .auth import bearer_token, principal


WINDOW_SECONDS = 60
LIMITS = {
    '/api/auth/login': 8,
    '/api/auth/guest': 15,
    '/api/financial/compare': 8,
}
COMPARE_LIMIT = {'admin': 1, 'guest': 2}
MAX_CLIENTS_PER_ROUTE = 2048


class RequestLimitsMiddleware:
    def __init__(self, app, clock=monotonic):
        self.app = app
        self.clock = clock
        self.clients = {path: OrderedDict() for path in LIMITS}
        self.active_compares = {role: 0 for role in COMPARE_LIMIT}

    def retry_after(self, path, ip):
        now = self.clock()
        cutoff = now - WINDOW_SECONDS
        clients = self.clients[path]
        while clients and next(iter(clients.values()))[-1] <= cutoff:
            clients.popitem(last=False)
        attempts = clients.get(ip)
        if attempts is None:
            if len(clients) >= MAX_CLIENTS_PER_ROUTE:
                return ceil(next(iter(clients.values()))[-1] - cutoff)
            attempts = clients[ip] = deque()
        while attempts and attempts[0] <= cutoff:
            attempts.popleft()
        if len(attempts) >= LIMITS[path]:
            return ceil(attempts[0] - cutoff)
        attempts.append(now)
        clients.move_to_end(ip)
        return 0

    @staticmethod
    async def reject(scope, receive, send, retry):
        response = JSONResponse({'detail': '请求过于频繁，请稍后重试。'}, status_code=429,
                                headers={'Retry-After': str(retry), 'Cache-Control': 'no-store'})
        await response(scope, receive, send)

    async def __call__(self, scope, receive, send):
        path = scope.get('path', '').rstrip('/')
        if scope['type'] != 'http' or scope.get('method') != 'POST' or path not in LIMITS:
            await self.app(scope, receive, send)
            return
        client = scope.get('client')
        retry = self.retry_after(path, client[0] if client else '')
        if retry:
            await self.reject(scope, receive, send, retry)
            return
        role = None
        if path == '/api/financial/compare':
            auth = next((value for name, value in scope['headers'] if name == b'authorization'), b'')
            identity = principal(bearer_token(auth.decode('latin-1')))
            role = identity['role'] if identity else None
        if role and self.active_compares[role] >= COMPARE_LIMIT[role]:
            await self.reject(scope, receive, send, 3)
            return
        if role:
            self.active_compares[role] += 1
        try:
            await self.app(scope, receive, send)
        finally:
            if role:
                self.active_compares[role] -= 1
