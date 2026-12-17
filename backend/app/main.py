import os
from pathlib import Path
from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from contextlib import asynccontextmanager

from .database import create_db_and_tables
from .routers import stocks, bars, watchlist, overview, auth as auth_routes, etf, financial, review, journal, system, short_term, hot_money, broad_funds, notifications
from .auth import require_auth
from .routers import data_revisions, strategies
from .access import GuestContextMiddleware
from .request_limits import RequestLimitsMiddleware
from .config import settings


@asynccontextmanager
async def lifespan(app: FastAPI):
    create_db_and_tables()
    yield


app = FastAPI(
    title="Stocks 复盘 API",
    description="个人股票复盘软件后端接口",
    version="0.1.0",
    lifespan=lifespan,
)
app.add_middleware(GuestContextMiddleware)
app.add_middleware(RequestLimitsMiddleware)

# CORS：允许本地开发环境以及公网 IP 访问
# 警告：直接暴露到公网存在安全风险，建议配合 Nginx 基本认证或 VPN 使用
allow_origins = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
]
# 如果配置了 PUBLIC_HOST，也加入 CORS 白名单
if settings.public_host:
    allow_origins.append(f"http://{settings.public_host}")
    allow_origins.append(f"https://{settings.public_host}")

app.add_middleware(
    CORSMiddleware,
    allow_origins=allow_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 登录接口（无需认证）
app.include_router(auth_routes.router, prefix="/api/auth", tags=["auth"])

# 业务接口统一要求登录（携带有效 Bearer token）
_protected = [Depends(require_auth)]
app.include_router(stocks.router, prefix="/api/stocks", tags=["stocks"], dependencies=_protected)
app.include_router(bars.router, prefix="/api/bars", tags=["bars"], dependencies=_protected)
app.include_router(watchlist.router, prefix="/api/watchlist", tags=["watchlist"], dependencies=_protected)
app.include_router(overview.router, prefix="/api/overview", tags=["overview"], dependencies=_protected)
app.include_router(etf.router, prefix="/api/etfs", tags=["etfs"], dependencies=_protected)
app.include_router(financial.router, prefix="/api/financial", tags=["financial"], dependencies=_protected)
app.include_router(data_revisions.router, prefix="/api/data-revisions", tags=["data-revisions"], dependencies=_protected)
app.include_router(review.router, prefix="/api/review", tags=["review"], dependencies=_protected)
app.include_router(journal.router, prefix="/api/journal", tags=["journal"], dependencies=_protected)
app.include_router(system.router, prefix="/api/system", tags=["system"], dependencies=_protected)
app.include_router(short_term.router,prefix='/api/short-term',tags=['short-term'],dependencies=_protected)
app.include_router(hot_money.router, prefix='/api/hot-money', tags=['hot-money'], dependencies=_protected)
app.include_router(broad_funds.router, prefix='/api/etfs/funds', tags=['broad-funds'], dependencies=_protected)
app.include_router(notifications.router, prefix='/api/notifications', tags=['notifications'], dependencies=_protected)
app.include_router(strategies.router, prefix='/api/strategies', tags=['strategies'], dependencies=_protected)


@app.get("/api/health")
def health():
    return {"status": "ok"}


# 如果前端构建产物存在，则挂载静态文件服务
# 生产环境由 HTTPS 入口转发至本机应用，开发环境直接访问 Vite。
_dist_path = Path(__file__).resolve().parent.parent.parent / "frontend" / "dist"
class ImmutableStaticFiles(StaticFiles):
    """带内容 hash 的静态资源（JS/CSS），使用长期不可变缓存。

    Vite 构建产物文件名含 hash，内容变更即文件名变更，因此可安全地长期缓存。
    """

    async def get_response(self, path: str, scope):
        response = await super().get_response(path, scope)
        if response.status_code == 200:
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


if _dist_path.exists() and (_dist_path / "index.html").exists():
    app.mount("/assets", ImmutableStaticFiles(directory=str(_dist_path / "assets")), name="assets")

    @app.get("/risk-worker.js", include_in_schema=False)
    async def risk_worker():
        return FileResponse(_dist_path / "risk-worker.js", media_type="application/javascript",
                            headers={"Cache-Control": "no-cache"})

    @app.get("/manifest.webmanifest", include_in_schema=False)
    async def web_manifest():
        return FileResponse(_dist_path / "manifest.webmanifest", media_type="application/manifest+json",
                            headers={"Cache-Control": "no-cache"})

    @app.get("/{full_path:path}")
    async def serve_spa(full_path: str):
        # API 路径已在上面处理，其余都返回 index.html（单页应用）
        if full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="Not Found")
        # index.html 禁用强缓存（仅做协商缓存），确保前端发版后浏览器
        # 每次都能拿到最新的带 hash 资源引用，而不是加载旧入口页。
        return FileResponse(
            str(_dist_path / "index.html"),
            headers={"Cache-Control": "no-cache"},
        )
