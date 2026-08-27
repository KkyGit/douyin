"""VLM 视觉识别引擎

支持三种模式：
- ollama    : 本地 Ollama 部署（推荐，完全离线）
- remote    : 远程 OpenAI 兼容 API（如 OpenAI / DashScope / 自建中转）
- disabled  : 禁用视觉识别，降级为纯模板匹配

配置见 config/model_config.yaml。
"""
from __future__ import annotations

import base64
import json
import re
import time
from pathlib import Path
from typing import Any

import requests

from app.utils.logger import get_logger

logger = get_logger(__name__)


# ----------------- Prompt 模板 -----------------

_PROMPT_RECOGNIZE_JOBS = """分析这张Boss直聘职位列表截图，返回JSON格式：
{
  "jobs": [
    {"company": "公司名", "title": "职位名", "salary": "薪资范围", "city": "城市", "tags": ["标签1","标签2"], "card_center": [x, y]}
  ],
  "page_state": "normal | limit_popup | captcha | login_expired",
  "has_limit_popup": false,
  "has_captcha": false
}
card_center 是每个职位卡片中心在截图中的像素坐标 [x, y]（左上角为原点）。
只返回JSON，不要其他文字。"""

_PROMPT_RECOGNIZE_JOBS_LITE = """分析这张Boss直聘左侧职位列表截图，按从上到下的顺序返回每个卡片的JSON：
{
  "jobs": [
    {"company": "公司名", "title": "职位名", "tags": ["标签1", "标签2"], "city": "城市名", "recruiter_type": "direct", "card_center": [x, y]}
  ]
}
识别公司名、职位名、职位标签、城市、招聘方类型和卡片中心坐标，用于快速筛选和精确定位。不要识别薪资等其他信息。
标签是卡片上显示的技术或方向关键词（如 Python、大模型、NLP、RAG 等）。
city 是职位卡片显示的完整位置串：如卡片显示"深圳·南山区"返回"深圳·南山区"（市·区格式，原样保留）；识别不到返回空字符串。
recruiter_type 是招聘方类型："headhunter"=猎头职位（公司名含"猎头"、招聘者身份为"猎头顾问"或卡片带"猎头"标记），"agent"=代招职位（卡片带"代招"标记），其余一律"direct"；识别不到返回"direct"。
card_center 是该职位卡片中心在图片中的像素坐标 [x, y]（图片左上角为原点(0,0)），取卡片矩形区域的几何中心。
按卡片在列表中从上到下的顺序输出。
只返回JSON，不要其他文字。"""

_PROMPT_PREFLIGHT = """分析这张Boss直聘页面截图，返回JSON格式：
{
  "logged_in": true/false,
  "resume_uploaded": true/false,
  "resume_completeness": "high/medium/low/none",
  "has_search_direction": true/false,
  "current_page": "home/jobs/resume/chat/other"
}
只返回JSON，不要其他文字。"""

_PROMPT_FIND_BUTTON = """分析这张Boss直聘页面截图，找到"{button_text}"按钮的位置，返回JSON格式：
{{
  "found": true/false,
  "button_center": [x, y]
}}
button_center 是按钮中心的像素坐标 [x, y]（截图左上角为原点）。
如果找不到该按钮，found 设为 false。
只返回JSON，不要其他文字。"""

_PROMPT_DETECT_NAV = """分析这张Boss直聘页面截图，返回JSON格式：
{{
  "current_page": "home/jobs/resume/chat/other",
  "nav_jobs_active": true/false,
  "has_job_list": true/false,
  "nav_jobs_button": [x, y] 或 null
}}
字段说明：
- current_page: 当前所在页面类型（jobs=职位推荐/列表, resume=简历, chat=消息/聊天, home=首页, other=其他）
- nav_jobs_active: 顶部导航栏的「职位」tab 是否处于选中状态（文字为绿色/高亮表示选中）
- has_job_list: 页面主体区域是否显示职位卡片列表（非聊天列表、非简历表单）
- nav_jobs_button: 顶部导航栏「职位」tab 的中心像素坐标 [x,y]（截图左上角为原点），找不到则 null
只返回JSON，不要其他文字。"""


class VLMEngine:
    """视觉语言模型引擎"""

    def __init__(self, config: dict):
        self.mode: str = config.get("mode", "disabled")
        self.config: dict = config
        self.timeout: int = int(config.get("timeout", 30))
        self.max_retries: int = int(config.get("max_retries", 2))

        if self.mode not in ("ollama", "remote", "disabled"):
            logger.warning("未知 VLM 模式 %s，降级为 disabled", self.mode)
            self.mode = "disabled"

    # ----------------- 公共接口 -----------------

    def recognize_jobs(self, screenshot_path: str | Path) -> dict:
        """识别职位列表截图，返回结构化数据"""
        if self.mode == "disabled":
            return {"jobs": [], "page_state": "unknown", "error": "VLM disabled"}
        return self._call_with_retry(screenshot_path, _PROMPT_RECOGNIZE_JOBS)

    def recognize_jobs_lite(self, screenshot_path: str | Path) -> dict:
        """轻量识别：只识别公司名、职位名和标签（用于快速筛选）

        相比 recognize_jobs：
        - 只识别 company + title + tags，不识别 salary/city/card_center
        - prompt 更短，VLM 输出更少，识别更快
        - 配合列表区域截图（take_list_screenshot）使用，大幅减少 VLM 输入量
        - tags 保留技术栈/方向关键词，确保评分关键词（NLP/大模型/LLM 等）不漏

        Returns:
            {"jobs": [{"company": "...", "title": "...", "tags": [...]}, ...]}
        """
        if self.mode == "disabled":
            return {"jobs": [], "error": "VLM disabled"}
        return self._call_with_retry(screenshot_path, _PROMPT_RECOGNIZE_JOBS_LITE)

    def check_preflight(self, screenshot_path: str | Path) -> dict:
        """前置检测：分析页面状态"""
        if self.mode == "disabled":
            return {
                "logged_in": None,
                "resume_uploaded": None,
                "has_search_direction": None,
            }
        return self._call_with_retry(screenshot_path, _PROMPT_PREFLIGHT)

    def find_button(self, screenshot_path: str | Path, button_text: str) -> dict:
        """在截图中查找指定按钮的位置"""
        if self.mode == "disabled":
            return {"found": False, "error": "VLM disabled"}
        prompt = _PROMPT_FIND_BUTTON.format(button_text=button_text)
        return self._call_with_retry(screenshot_path, prompt)

    def find_button_precise(
        self,
        screenshot_path: str | Path,
        button_text: str,
        crop_ratio: tuple = (0.5, 0.0, 1.0, 1.0),
    ) -> dict:
        """精确查找按钮：先裁剪指定区域识别（小图坐标更准），找不到再全图兜底

        qwen3-vl:4b 等小模型在全图上像素坐标识别不准（语义判断正确但坐标偏移大），
        裁剪到目标区域后图变小，坐标精度显著提升。

        Args:
            screenshot_path: 截图路径
            button_text: 按钮文字
            crop_ratio: 裁剪区域比例 (left, top, right, bottom)，相对截图尺寸
                        默认 (0.5, 0, 1.0, 1.0) = 右半部分（Boss 详情页按钮在右侧）

        Returns:
            {"found": bool, "button_center": [x, y]}  坐标为全图坐标
        """
        if self.mode == "disabled":
            return {"found": False, "error": "VLM disabled"}

        from PIL import Image

        try:
            img = Image.open(str(screenshot_path))
            w, h = img.size
            crop_box = (
                int(w * crop_ratio[0]),
                int(h * crop_ratio[1]),
                int(w * crop_ratio[2]),
                int(h * crop_ratio[3]),
            )
            cropped = img.crop(crop_box)
            tmp_path = str(screenshot_path).replace(".png", "_crop.png")
            cropped.save(tmp_path)
            logger.info(
                "find_button_precise 裁剪 %s: 原图 %dx%d -> 裁剪区 %s (%dx%d)",
                button_text, w, h, crop_box,
                crop_box[2] - crop_box[0], crop_box[3] - crop_box[1],
            )
        except Exception as e:
            logger.warning("裁剪失败，降级全图识别: %s", e)
            return self.find_button(screenshot_path, button_text)

        # 先在裁剪区域找
        result = self.find_button(tmp_path, button_text)
        if result.get("found") and result.get("button_center"):
            cx = int(result["button_center"][0]) + crop_box[0]
            cy = int(result["button_center"][1]) + crop_box[1]
            logger.info(
                "find_button_precise 裁剪区命中: %s 裁剪坐标=%s -> 全图=(%d,%d)",
                button_text, result["button_center"], cx, cy,
            )
            return {"found": True, "button_center": [cx, cy]}

        # 裁剪区找不到 → 全图兜底
        logger.info("find_button_precise 裁剪区未命中 %s，全图兜底", button_text)
        return self.find_button(screenshot_path, button_text)

    def detect_nav_state(self, screenshot_path: str | Path) -> dict:
        """检测当前页面导航状态

        返回字段：
        - current_page: home/jobs/resume/chat/other
        - nav_jobs_active: 导航栏「职位」tab 是否选中（绿色/高亮）
        - has_job_list: 页面主体是否有职位卡片列表
        - nav_jobs_button: 导航栏「职位」tab 的中心坐标 [x,y] 或 None
        """
        if self.mode == "disabled":
            return {
                "current_page": "unknown",
                "nav_jobs_active": None,
                "has_job_list": None,
                "nav_jobs_button": None,
            }
        return self._call_with_retry(screenshot_path, _PROMPT_DETECT_NAV)

    def find_button_accurate(
        self,
        screenshot_path: str | Path,
        button_text: str,
        ocr_engine=None,
        crop_ratio: tuple[float, float, float, float] | None = None,
        fallback_to_center: bool = False,
    ) -> dict:
        """VLM + OCR 组合精确定位按钮（支持区域裁剪）

        策略（解决 qwen3-vl:4b 坐标不准问题）：
        1. 若 crop_ratio 指定，先裁剪截图（缩小搜索范围，大幅提升精度）
           - 如"立即沟通"在右半边详情区，用 crop_ratio=(0.5,0,1,1) 只搜右半边
        2. OCR 优先：在裁剪图/全图中用 OCR 找文字坐标
        3. OCR 未命中 → VLM find_button 兜底（在裁剪图中找）
        4. 裁剪区都没命中：
           - fallback_to_center=False（默认）→ 全图兜底
           - fallback_to_center=True → 返回裁剪区中心点（适用于弹窗按钮在屏幕中央）
        5. 坐标自动转换回全图坐标

        Args:
            screenshot_path: 截图路径
            button_text: 按钮文字
            ocr_engine: OCREngine 实例，None 则不使用 OCR
            crop_ratio: 裁剪区域 (x1,y1,x2,y2) 比例，None 为全图
            fallback_to_center: 裁剪区未命中时是否返回中心点（而非全图兜底）

        Returns:
            {"found": bool, "button_center": [x,y], "source": "ocr"/"vlm"/"center"/"none"}
        """
        search_path = screenshot_path
        crop_offset = (0, 0)
        crop_size = (0, 0)  # 裁剪图尺寸 (w, h)，用于坐标校验

        # 裁剪截图（缩小搜索范围）
        if crop_ratio is not None:
            try:
                from PIL import Image

                img = Image.open(str(screenshot_path))
                w, h = img.size
                crop_box = (
                    int(w * crop_ratio[0]),
                    int(h * crop_ratio[1]),
                    int(w * crop_ratio[2]),
                    int(h * crop_ratio[3]),
                )
                cropped = img.crop(crop_box)
                search_path = str(screenshot_path).replace(".png", "_crop.png")
                cropped.save(search_path)
                crop_offset = (crop_box[0], crop_box[1])
                crop_size = (crop_box[2] - crop_box[0], crop_box[3] - crop_box[1])
                logger.info(
                    "裁剪「%s」: 原图 %dx%d -> 裁剪区 %s (%dx%d)",
                    button_text, w, h, crop_box,
                    crop_size[0], crop_size[1],
                )
            except Exception as e:
                logger.warning("裁剪失败，降级全图: %s", e)
                search_path = screenshot_path
                crop_offset = (0, 0)
                crop_size = (0, 0)

        def _valid_crop_coord(x: int, y: int) -> bool:
            """校验坐标是否在裁剪图范围内（裁剪模式下）"""
            if crop_size == (0, 0):
                return True
            ok = 0 <= x <= crop_size[0] and 0 <= y <= crop_size[1]
            if not ok:
                logger.warning(
                    "坐标 (%d,%d) 超出裁剪图范围 %s，视为无效",
                    x, y, crop_size,
                )
            return ok

        # 1. OCR 优先（坐标精确）
        if ocr_engine is not None and ocr_engine.mode != "disabled":
            try:
                ocr_result = ocr_engine.find_text(search_path, button_text)
                if ocr_result.get("found") and ocr_result.get("center"):
                    lx = ocr_result["center"][0]
                    ly = ocr_result["center"][1]
                    if _valid_crop_coord(lx, ly):
                        cx = lx + crop_offset[0]
                        cy = ly + crop_offset[1]
                        logger.info(
                            "OCR 定位「%s」成功: 裁剪坐标=%s -> 全图=(%d,%d)",
                            button_text, ocr_result["center"], cx, cy,
                        )
                        return {
                            "found": True,
                            "button_center": [cx, cy],
                            "bbox": ocr_result.get("bbox"),
                            "source": "ocr",
                        }
                    logger.info("OCR 坐标越界「%s」，回退 VLM", button_text)
                else:
                    logger.info("OCR 未命中「%s」，回退 VLM", button_text)
            except Exception as e:
                logger.warning("OCR 定位异常，回退 VLM: %s", e)

        # 2. VLM 兜底（在裁剪图中找）
        result = self.find_button(search_path, button_text)
        if result.get("found") and result.get("button_center"):
            lx = int(result["button_center"][0])
            ly = int(result["button_center"][1])
            if _valid_crop_coord(lx, ly):
                cx = lx + crop_offset[0]
                cy = ly + crop_offset[1]
                logger.info(
                    "VLM 定位「%s」: 裁剪坐标=%s -> 全图=(%d,%d)",
                    button_text, result["button_center"], cx, cy,
                )
                return {"found": True, "button_center": [cx, cy], "source": "vlm"}
            logger.info("VLM 坐标越界「%s」，全图兜底", button_text)

        # 3. 裁剪区没找到/坐标越界
        if crop_ratio is not None:
            # fallback_to_center 模式：直接返回裁剪区中心点（适用于弹窗按钮在屏幕中央）
            if fallback_to_center and crop_size != (0, 0):
                center_x = crop_offset[0] + crop_size[0] // 2
                center_y = crop_offset[1] + crop_size[1] // 2
                logger.info(
                    "裁剪区未命中「%s」，返回中心点 (%d, %d)",
                    button_text, center_x, center_y,
                )
                return {"found": True, "button_center": [center_x, center_y], "source": "center"}

            logger.info("裁剪区未命中「%s」，全图兜底", button_text)
            # 全图用 OCR 再找一次
            if ocr_engine is not None and ocr_engine.mode != "disabled":
                try:
                    ocr_result = ocr_engine.find_text(screenshot_path, button_text)
                    if ocr_result.get("found") and ocr_result.get("center"):
                        logger.info(
                            "全图 OCR 定位「%s」成功: center=%s",
                            button_text, ocr_result["center"],
                        )
                        return {
                            "found": True,
                            "button_center": ocr_result["center"],
                            "bbox": ocr_result.get("bbox"),
                            "source": "ocr",
                        }
                except Exception as e:
                    logger.warning("全图 OCR 异常: %s", e)
            result = self.find_button(screenshot_path, button_text)
            if result.get("found"):
                result["source"] = "vlm"
            else:
                result["source"] = "none"
            return result

        result["source"] = "none"
        return result

    def test_connection(self) -> dict:
        """测试当前配置的连接是否可用"""
        logger.info("VLM 连接测试开始：mode=%s", self.mode)
        if self.mode == "ollama":
            result = self._test_ollama()
        elif self.mode == "remote":
            result = self._test_remote()
        else:
            logger.info("VLM 模式为 disabled，跳过连接测试")
            return {"success": True, "message": "禁用模式，无需连接"}
        if result.get("success"):
            logger.info("VLM 连接测试成功：mode=%s, result=%s", self.mode, result)
        else:
            logger.error(
                "VLM 连接测试失败：mode=%s, error=%s",
                self.mode, result.get("error"),
            )
        return result

    # ----------------- 内部实现 -----------------

    def _call_with_retry(self, image_path: str | Path, prompt: str) -> dict:
        """带重试的 VLM 调用"""
        last_error: str | None = None
        for attempt in range(1, self.max_retries + 2):  # 至少调用 1 次
            try:
                return self._call_vlm(image_path, prompt)
            except Exception as e:
                last_error = str(e)
                logger.warning(
                    "VLM 调用失败 (第 %d/%d 次): %s",
                    attempt, self.max_retries + 1, e,
                )
        logger.error("VLM 调用最终失败: %s", last_error)
        return {"error": last_error or "unknown"}

    def _call_vlm(self, image_path: str | Path, prompt: str) -> dict:
        """统一调用入口"""
        img_b64 = self._encode_image(image_path)
        if self.mode == "ollama":
            raw = self._call_ollama(img_b64, prompt)
        elif self.mode == "remote":
            raw = self._call_remote(img_b64, prompt)
        else:
            return {"error": "VLM disabled"}
        return self._parse_json_response(raw)

    def _encode_image(self, image_path: str | Path) -> str:
        with open(image_path, "rb") as f:
            return base64.b64encode(f.read()).decode()

    def _parse_json_response(self, content: str) -> dict:
        """解析 VLM 返回的 JSON，兼容被 ```json ``` 包裹的情况

        确保始终返回 dict（VLM 偶尔返回 JSON list 会导致下游 result.get() 报错）
        """
        if not content:
            return {"error": "empty response"}
        text = content.strip()
        # 去除 markdown 代码块
        if text.startswith("```"):
            text = re.sub(r"^```(?:json)?\s*", "", text)
            text = re.sub(r"\s*```$", "", text).strip()
        try:
            result = json.loads(text)
        except json.JSONDecodeError as e:
            logger.error("VLM 返回非 JSON 内容: %s", content[:200])
            return {"error": f"JSON 解析失败: {e}", "raw": content[:500]}
        # VLM 可能返回 list 而非 dict，包装为 {"jobs": [...]} 或返回错误
        if not isinstance(result, dict):
            if isinstance(result, list):
                logger.warning("VLM 返回 list 而非 dict，自动包装为 {\"jobs\": [...]}")
                return {"jobs": result}
            logger.warning("VLM 返回非 dict: %s", type(result).__name__)
            return {"error": f"返回类型异常: {type(result).__name__}", "raw": content[:500]}
        return result

    # ----------------- Ollama 通道 -----------------

    def _call_ollama(self, img_b64: str, prompt: str) -> str:
        url = self.config.get("ollama_url", "http://localhost:11434").rstrip("/")
        model = self.config.get("ollama_model", "qwen2.5vl:3b")
        # qwen3 系列需要在 prompt 中加 /no_think 才能真正关闭 thinking 模式
        # （API 的 think:false 参数对 qwen3-vl 不生效，会导致 content 为空、坐标为 thinking 中间值）
        full_prompt = f"{prompt}\n/no_think"
        # 带连接重试的调用（ollama 崩溃/重启时自动等待恢复）
        max_retries = 3
        for attempt in range(1, max_retries + 1):
            try:
                resp = requests.post(
                    f"{url}/api/chat",
                    json={
                        "model": model,
                        "messages": [{"role": "user", "content": full_prompt, "images": [img_b64]}],
                        "format": "json",
                        "stream": False,
                        "think": False,
                    },
                    timeout=self.timeout,
                )
                resp.raise_for_status()
                data = resp.json()
                content = data.get("message", {}).get("content", "")
                # content 为空时，尝试从 thinking 字段兜底提取
                if not content:
                    thinking = data.get("message", {}).get("thinking", "")
                    if thinking:
                        logger.warning("VLM content 为空，从 thinking 字段兜底提取")
                        return thinking
                return content
            except (requests.ConnectionError, requests.Timeout) as e:
                logger.warning(
                    "ollama 连接失败 (第 %d/%d 次): %s — 等待 5s 后重试",
                    attempt, max_retries, e,
                )
                if attempt < max_retries:
                    time.sleep(5)
                else:
                    raise
        return ""

    def _test_ollama(self) -> dict:
        url = self.config.get("ollama_url", "http://localhost:11434").rstrip("/")
        configured = self.config.get("ollama_model")
        logger.info("Ollama 连接测试：url=%s, configured_model=%s", url, configured)
        try:
            resp = requests.get(f"{url}/api/tags", timeout=5)
            resp.raise_for_status()
            models = [m["name"] for m in resp.json().get("models", [])]
            installed = configured in models if configured else None
            logger.info(
                "Ollama 连接成功：已安装模型 %s 个 %s",
                len(models), models,
            )
            if installed is False:
                logger.warning(
                    "配置的模型 %s 未安装在 Ollama 中，请改为已安装模型或执行 ollama pull %s",
                    configured, configured,
                )
            return {
                "success": True,
                "models": models,
                "configured_model_installed": installed,
            }
        except requests.exceptions.ConnectionError as e:
            logger.error(
                "Ollama 连接失败（服务未启动或地址不通）：url=%s, %s",
                url, e,
            )
            return {"success": False, "error": f"连接失败：{e}"}
        except requests.exceptions.Timeout:
            logger.error("Ollama 连接超时（5s）：url=%s", url)
            return {"success": False, "error": "请求超时（5s）"}
        except Exception as e:
            logger.error("Ollama 连接异常：%s", e, exc_info=True)
            return {"success": False, "error": str(e)}

    # ----------------- Remote 通道 -----------------

    def _call_remote(self, img_b64: str, prompt: str) -> str:
        url = self.config.get("remote_url", "").rstrip("/")
        api_key = self.config.get("remote_api_key", "")
        model = self.config.get("remote_model", "gpt-4o")
        if not url:
            raise ValueError("remote_url 未配置")
        resp = requests.post(
            f"{url}/chat/completions",
            json={
                "model": model,
                "messages": [{
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{img_b64}"}},
                    ],
                }],
                "response_format": {"type": "json_object"},
            },
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=self.timeout,
        )
        resp.raise_for_status()
        return resp.json()["choices"][0]["message"]["content"]

    def _test_remote(self) -> dict:
        url = self.config.get("remote_url", "").rstrip("/")
        api_key = self.config.get("remote_api_key", "")
        model = self.config.get("remote_model", "")
        # api_key 脱敏：仅显示前 4 + 后 4 位，避免日志泄露密钥
        if len(api_key) >= 8:
            key_mask = api_key[:4] + "***" + api_key[-4:]
        elif api_key:
            key_mask = "***"
        else:
            key_mask = "(空)"
        logger.info(
            "Remote 连接测试：url=%s, model=%s, api_key=%s",
            url, model, key_mask,
        )
        if not url or not model or not api_key:
            missing = []
            if not url:
                missing.append("remote_url")
            if not model:
                missing.append("remote_model")
            if not api_key:
                missing.append("remote_api_key")
            logger.warning("Remote 配置缺失：%s", " / ".join(missing))
            return {"success": False, "error": " / ".join(missing) + " 未配置"}
        try:
            resp = requests.post(
                f"{url}/chat/completions",
                json={
                    "model": model,
                    "messages": [{"role": "user", "content": "ping"}],
                    "max_tokens": 5,
                },
                headers={"Authorization": f"Bearer {api_key}"},
                timeout=10,
            )
            resp.raise_for_status()
            logger.info(
                "Remote 连接成功：status=%s, model=%s",
                resp.status_code, model,
            )
            return {"success": True}
        except requests.exceptions.HTTPError as e:
            status = e.response.status_code if e.response is not None else "?"
            body = e.response.text[:300] if e.response is not None else ""
            logger.error(
                "Remote 返回 HTTP 错误：status=%s, url=%s, model=%s, body=%s",
                status, url, model, body,
            )
            return {"success": False, "error": f"HTTP {status}: {body or e}"}
        except requests.exceptions.ConnectionError as e:
            logger.error(
                "Remote 连接失败（地址不通或服务不可达）：url=%s, %s",
                url, e,
            )
            return {"success": False, "error": f"连接失败：{e}"}
        except requests.exceptions.Timeout:
            logger.error("Remote 连接超时（10s）：url=%s", url)
            return {"success": False, "error": "请求超时（10s）"}
        except Exception as e:
            logger.error("Remote 连接异常：%s", e, exc_info=True)
            return {"success": False, "error": str(e)}


# ----------------- 工厂 -----------------

_default_engine: VLMEngine | None = None


def get_default_engine() -> VLMEngine:
    """获取全局默认 VLM 引擎（基于 model_config.yaml）"""
    global _default_engine
    if _default_engine is None:
        config = _load_model_config()
        _default_engine = VLMEngine(config)
    return _default_engine


def _load_model_config() -> dict:
    """从 config/model_config.yaml 读取 VLM 配置（委托给 config_service）"""
    try:
        from app.services.config_service import load_model_config
        return load_model_config()
    except Exception as e:
        logger.warning("读取 model_config.yaml 失败，降级 disabled: %s", e)
        return {"mode": "disabled"}


def reset_default_engine() -> None:
    """重置全局引擎（配置变更后调用）"""
    global _default_engine
    _default_engine = None
