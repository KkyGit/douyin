"""FastAPI 应用入口

- 注册 API 路由到 /api 前缀
- 打包后挂载前端静态资源并启用 SPA fallback
- 启动时初始化数据库与日志
"""
# ===== DPI Awareness（uvicorn --reload 子进程会重新导入本模块）=====
try:
    import ctypes

    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
except Exception:
    pass

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api.router import api_router
from app.models.database import init_db
from app.utils.logger import get_logger
from app.utils.paths import get_frontend_dir, is_frozen, _get_meipass

logger = get_logger(__name__)


def _load_app_version() -> str:
    """读取版本号：构建时随包发布的 default.yaml（构建常量）

    不能读用户配置目录（%APPDATA%）：打包后配置仅首次运行复制，
    之后永远使用旧副本，版本号会冻结在首次安装的值不再更新
    （前端 /health 显示的版本一直不变的根因）。
    """
    import sys
    from pathlib import Path

    if is_frozen():
        path = _get_meipass() / "config" / "default.yaml"
    else:
        path = Path(__file__).parent.parent / "config" / "default.yaml"
    try:
        import yaml

        with open(path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        return str(data.get("app", {}).get("version", "0.0.0"))
    except Exception as e:
        logger.warning("读取构建版本号失败(%s): %s，回退用户配置", path, e)
        from app.services.config_service import load_default_config

        return str(load_default_config().get("app", {}).get("version", "0.0.0"))


APP_VERSION = _load_app_version()


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Boss直聘自动投递服务启动中...")
    init_db()
    logger.info("数据库初始化完成")
    yield
    logger.info("Boss直聘自动投递服务关闭")


app = FastAPI(
    title="Boss直聘自动投递",
    version=APP_VERSION,
    description="本地 Web 服务 + VLM 视觉理解 + Python 自动化投递",
    lifespan=lifespan,
)

# CORS：开发期前端 dev server (5173) 直连后端 (8088)，避免 Vite 代理在 Windows 上的 IPv6/IPv4 问题
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://[::1]:5173",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 注册 API 路由
app.include_router(api_router, prefix="/api")

# 挂载前端静态资源（打包后才存在）
frontend_dir = get_frontend_dir()
if frontend_dir.exists():
    assets_dir = frontend_dir / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

    # 挂载 guide 目录（校准指引截图）
    guide_dir = frontend_dir / "guide"
    if guide_dir.exists():
        app.mount("/guide", StaticFiles(directory=guide_dir), name="guide")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def serve_spa(full_path: str):
        """SPA fallback：非 API 路由统一返回 index.html"""
        # 命中 API 时不应走到这里，但兜底防止 404
        if full_path.startswith("api/"):
            return {"detail": "Not Found"}
        index = frontend_dir / "index.html"
        if index.exists():
            return FileResponse(str(index))
        return {"detail": "frontend not built"}
else:
    @app.get("/", include_in_schema=False)
    async def root() -> dict:
        return {
            "message": "Boss直聘自动投递 API",
            "docs": "/docs",
            "frontend": "未构建（开发模式请访问前端 dev server）",
        }
