"""前置检测 API

对应方案第十一节「前置检测」部分。
"""
import webbrowser

from fastapi import APIRouter

from app.core.preflight import run_preflight

router = APIRouter(prefix="/preflight", tags=["preflight"])


@router.get("")
async def preflight() -> dict:
    """执行前置检测

    返回字段：
    - passed: 是否全部通过
    - browser_running: 浏览器是否运行
    - on_boss_page: 是否在 Boss 直聘页面
    - logged_in: 是否已登录（VLM 启用时）
    - resume_uploaded: 简历是否上传
    - resume_completeness: 简历完整度
    - has_direction: 是否已选定投递方向
    - screenshot_path: 截图路径
    - errors / warnings: 错误与警告列表
    """
    return run_preflight()


@router.post("/open-boss")
async def open_boss() -> dict:
    """打开默认浏览器跳转到 Boss 直聘职位推荐页"""
    url = "https://www.zhipin.com/web/geek/jobs"
    ok = webbrowser.open(url)
    if not ok:
        return {"success": False, "error": "无法打开浏览器"}
    return {"success": True, "url": url}
