"""路径管理（兼容开发环境与 PyInstaller 打包环境）"""
import os
import sys
from pathlib import Path


def is_frozen() -> bool:
    """是否为 PyInstaller 打包环境"""
    return getattr(sys, "frozen", False)


def _get_meipass() -> Path:
    """PyInstaller 打包资源目录（_internal/）"""
    return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))


def _get_writable_root() -> Path:
    """可写数据根目录

    - 打包后：%APPDATA%/DouyinCommentDM/（用户可写，避免 Program Files 权限问题）
    - 开发环境：backend/
    """
    if is_frozen():
        if sys.platform == "win32":
            base = Path(os.environ.get("APPDATA", Path.home())) / "DouyinCommentDM"
        elif sys.platform == "darwin":
            base = Path.home() / "Library" / "Application Support" / "DouyinCommentDM"
        else:
            base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "DouyinCommentDM"
        base.mkdir(parents=True, exist_ok=True)
        return base
    return Path(__file__).parent.parent.parent  # backend/


def get_app_root() -> Path:
    """应用根目录

    - 打包后：exe 所在目录（如 dist/DouyinCommentDM/）
    - 开发环境：项目根目录（backend/ 的上级目录）
    """
    if is_frozen():
        return Path(sys.executable).parent
    # paths.py -> utils -> app -> backend -> 项目根目录
    return Path(__file__).parent.parent.parent.parent


def get_backend_root() -> Path:
    """后端目录

    - 打包后：exe 同级 backend 目录（如有）；否则用 app_root 兜底
    - 开发环境：backend/
    """
    if is_frozen():
        # 打包后 backend 目录通常不存在，使用 app_root
        return get_app_root()
    return Path(__file__).parent.parent.parent


def get_data_dir() -> Path:
    """数据目录（数据库、模板图片等）

    打包后位于 %APPDATA%/DouyinCommentDM/data/（用户可写）
    """
    d = _get_writable_root() / "data"
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_config_dir() -> Path:
    """配置目录

    - 打包后：%APPDATA%/DouyinCommentDM/config/（可写）
      首次运行从 _internal/config/ 复制默认配置
    - 开发环境：backend/config/
    """
    if is_frozen():
        user_config = _get_writable_root() / "config"
        if not user_config.exists():
            import shutil
            packed_config = _get_meipass() / "config"
            if packed_config.exists():
                try:
                    shutil.copytree(packed_config, user_config)
                except Exception:
                    return packed_config  # 回退到只读打包资源
            else:
                user_config.mkdir(parents=True, exist_ok=True)
        return user_config
    return get_backend_root() / "config"


def get_db_path() -> Path:
    """SQLite 数据库路径（沿用历史文件名以保留数据）"""
    return get_data_dir() / "boss_auto.db"


def get_template_dir() -> Path:
    """按钮模板图片目录"""
    if is_frozen():
        # 模板图片在打包资源中（只读）
        d = _get_meipass() / "data" / "templates"
        if not d.exists():
            d = get_data_dir() / "templates"
    else:
        d = get_data_dir() / "templates"
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_log_dir() -> Path:
    """日志目录"""
    d = _get_writable_root() / "logs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_report_dir() -> Path:
    """BI 报表输出目录"""
    d = _get_writable_root() / "report" / "output"
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_frontend_dir() -> Path:
    """前端静态文件目录

    - 打包后：_internal/frontend_dist/（打包资源，只读）
    - 开发环境：项目根目录/frontend/dist/
    """
    if is_frozen():
        return _get_meipass() / "frontend_dist"
    return get_app_root() / "frontend" / "dist"
