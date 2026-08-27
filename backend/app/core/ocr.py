"""OCR 文字识别引擎

用于精确定位按钮文字坐标，弥补 VLM(qwen3-vl:4b) 坐标识别不准的问题。

支持四种模式（与 VLM 配置方式一致，方便推广）：
- disabled : 不使用 OCR（按钮定位回退到 VLM）
- ollama   : 本地 ollama VLM 模型做 OCR（直接找目标文字，加 /no_think 关闭推理）
- remote   : OpenAI 兼容远程 API（GPT-4o / qwen-vl-max 等，坐标精度最高）
- local    : 本地 tesseract（纯 OCR，无需模型，需安装 tesseract.exe + 中文语言包）

ollama/remote 模式本质是「用 VLM 做 OCR」：发送只找目标文字的精简 prompt
（不要求全图识别，大幅减少任务量），加 /no_think 关闭 qwen3 推理模式，
让模型直接返回目标文字的 bounding box。

配置见 config/model_config.yaml 的 ocr 段。
"""
from __future__ import annotations

import base64
import json
import re
from pathlib import Path

import requests

from app.utils.logger import get_logger

logger = get_logger(__name__)

_VALID_MODES = ("disabled", "ollama", "remote", "local")


class OCREngine:
    """OCR 文字识别引擎（ollama / remote / local / disabled）"""

    def __init__(self, config: dict) -> None:
        self.config: dict = config or {}
        self.mode: str = self.config.get("mode", "disabled")
        self.timeout: int = int(self.config.get("timeout", 90))

        if self.mode not in _VALID_MODES:
            logger.warning("未知 OCR 模式 %s，降级为 disabled", self.mode)
            self.mode = "disabled"

    # ----------------- 公共接口 -----------------

    def find_text(self, image_path: str | Path, target_text: str) -> dict:
        """在截图中查找指定文字，返回精确坐标

        Args:
            image_path: 截图文件路径
            target_text: 要查找的文字（如 "立即沟通"）

        Returns:
            {"found": bool, "center": [x, y], "bbox": [x1,y1,x2,y2], "text": str, "source": str}
        """
        if self.mode == "disabled":
            return {"found": False, "source": "disabled"}

        try:
            if self.mode in ("ollama", "remote"):
                return self._find_text_vlm(image_path, target_text)
            if self.mode == "local":
                return self._find_text_tesseract(image_path, target_text)
        except Exception as e:
            logger.warning("OCR 识别异常: %s", e)
            return {"found": False, "error": str(e), "source": self.mode}

        return {"found": False, "source": self.mode}

    def test_connection(self) -> dict:
        """测试当前配置是否可用"""
        logger.info("OCR 连接测试开始：mode=%s", self.mode)
        if self.mode == "disabled":
            return {"success": True, "message": "禁用模式，无需连接"}
        if self.mode == "ollama":
            return self._test_ollama()
        if self.mode == "remote":
            return self._test_remote()
        if self.mode == "local":
            return self._test_local()
        return {"success": False, "error": f"未知模式: {self.mode}"}

    # ----------------- VLM 通道（ollama / remote）-----------------

    def _find_text_vlm(self, image_path: str | Path, target_text: str) -> dict:
        """用 VLM prompt 直接找目标文字的 bbox（不识别全图，任务量小）"""
        prompt = (
            f"在图片中查找文字「{target_text}」。\n"
            "/no_think\n"
            "如果找到，返回JSON: {\"found\": true, \"bbox\": [x1,y1,x2,y2]}\n"
            "bbox为文字矩形框[左,上,右,下]像素坐标，图片左上角为原点(0,0)。\n"
            "如果未找到，返回 {\"found\": false}。\n"
            "只返回JSON，不要其他文字。"
        )
        img_b64 = self._encode_image(image_path)

        if self.mode == "ollama":
            content = self._call_ollama(img_b64, prompt)
        else:
            content = self._call_remote(img_b64, prompt)

        parsed = self._parse_json(content)
        if not parsed:
            logger.warning("OCR VLM 返回非JSON: %s", (content or "")[:200])
            return {"found": False, "source": self.mode}

        if parsed.get("found") and parsed.get("bbox") and len(parsed["bbox"]) == 4:
            bbox = [int(v) for v in parsed["bbox"]]
            cx = (bbox[0] + bbox[2]) // 2
            cy = (bbox[1] + bbox[3]) // 2
            logger.info(
                "OCR VLM 命中: target=%s, center=(%d,%d), bbox=%s",
                target_text, cx, cy, bbox,
            )
            return {
                "found": True,
                "center": [cx, cy],
                "bbox": bbox,
                "text": target_text,
                "source": self.mode,
            }

        logger.info("OCR VLM 未找到文字: %s", target_text)
        return {"found": False, "source": self.mode}

    def _call_ollama(self, img_b64: str, prompt: str) -> str:
        url = self.config.get("ollama_url", "http://localhost:11434").rstrip("/")
        model = self.config.get("ollama_model", "")
        if not model:
            logger.warning("ollama_model 未配置")
            return ""
        # 带连接重试的调用（ollama 崩溃/重启时自动等待恢复）
        import time as _time

        max_retries = 3
        for attempt in range(1, max_retries + 1):
            try:
                resp = requests.post(
                    f"{url}/api/chat",
                    json={
                        "model": model,
                        "messages": [{"role": "user", "content": prompt, "images": [img_b64]}],
                        "format": "json",
                        "stream": False,
                        "think": False,
                    },
                    timeout=self.timeout,
                )
                resp.raise_for_status()
                data = resp.json()
                content = data.get("message", {}).get("content", "")
                if not content:
                    thinking = data.get("message", {}).get("thinking", "")
                    if thinking:
                        logger.warning("OCR content 为空，从 thinking 字段兜底")
                        return thinking
                return content
            except (requests.ConnectionError, requests.Timeout) as e:
                logger.warning(
                    "ollama 连接失败 (第 %d/%d 次): %s — 等待 5s 后重试",
                    attempt, max_retries, e,
                )
                if attempt < max_retries:
                    _time.sleep(5)
                else:
                    raise
        return ""

    def _call_remote(self, img_b64: str, prompt: str) -> str:
        url = self.config.get("remote_url", "").rstrip("/")
        api_key = self.config.get("remote_api_key", "")
        model = self.config.get("remote_model", "")
        if not url:
            logger.warning("remote_url 未配置")
            return ""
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

    def _test_ollama(self) -> dict:
        url = self.config.get("ollama_url", "http://localhost:11434").rstrip("/")
        configured = self.config.get("ollama_model")
        try:
            resp = requests.get(f"{url}/api/tags", timeout=5)
            resp.raise_for_status()
            models = [m["name"] for m in resp.json().get("models", [])]
            installed = configured in models if configured else None
            return {"success": True, "models": models, "configured_model_installed": installed}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def _test_remote(self) -> dict:
        url = self.config.get("remote_url", "").rstrip("/")
        api_key = self.config.get("remote_api_key", "")
        if not url:
            return {"success": False, "error": "remote_url 未配置"}
        try:
            resp = requests.get(
                f"{url}/models",
                headers={"Authorization": f"Bearer {api_key}"},
                timeout=10,
            )
            resp.raise_for_status()
            models = [m.get("id", "") for m in resp.json().get("data", [])]
            return {"success": True, "models": models}
        except Exception as e:
            return {"success": False, "error": str(e)}

    # ----------------- 本地 tesseract 通道 -----------------

    def _find_text_tesseract(self, image_path: str | Path, target_text: str) -> dict:
        """tesseract 识别全图文字，再匹配目标文字"""
        results = self._recognize_tesseract(image_path)
        if not results:
            return {"found": False, "source": "local"}

        for r in results:
            text = r.get("text", "") or ""
            if target_text in text or text in target_text:
                bbox = r.get("bbox") or []
                if len(bbox) == 4:
                    cx = (int(bbox[0]) + int(bbox[2])) // 2
                    cy = (int(bbox[1]) + int(bbox[3])) // 2
                    logger.info(
                        "OCR tesseract 命中: target=%s, matched=%s, center=(%d,%d)",
                        target_text, text, cx, cy,
                    )
                    return {
                        "found": True,
                        "center": [cx, cy],
                        "bbox": [int(v) for v in bbox],
                        "text": text,
                        "source": "local",
                    }
        logger.info("OCR tesseract 未找到文字: %s（共识别 %d 段）", target_text, len(results))
        return {"found": False, "source": "local"}

    def _recognize_tesseract(self, image_path: str | Path) -> list[dict]:
        try:
            import pytesseract
            from PIL import Image
        except ImportError as e:
            logger.error("pytesseract/Pillow 未安装: %s", e)
            return []

        cmd = self.config.get("tesseract_cmd") or ""
        if cmd:
            pytesseract.pytesseract.tesseract_cmd = cmd
        lang = self.config.get("tesseract_lang") or "chi_sim+eng"

        img = Image.open(str(image_path))
        data = pytesseract.image_to_data(img, lang=lang, output_type=pytesseract.Output.DICT)
        results: list[dict] = []
        n = len(data.get("text", []))
        for i in range(n):
            txt = (data["text"][i] or "").strip()
            if not txt:
                continue
            x = int(data["left"][i])
            y = int(data["top"][i])
            w = int(data["width"][i])
            h = int(data["height"][i])
            results.append({"text": txt, "bbox": [x, y, x + w, y + h]})
        return results

    def _test_local(self) -> dict:
        try:
            import pytesseract  # noqa: F401
        except ImportError as e:
            return {"success": False, "error": f"依赖未安装: {e}（pip install pytesseract）"}
        try:
            import pytesseract

            cmd = self.config.get("tesseract_cmd") or ""
            if cmd:
                pytesseract.pytesseract.tesseract_cmd = cmd
            version = pytesseract.get_tesseract_version()
            return {"success": True, "message": f"tesseract {version}"}
        except Exception as e:
            return {"success": False, "error": f"tesseract 不可用: {e}"}

    # ----------------- 工具 -----------------

    @staticmethod
    def _encode_image(image_path: str | Path) -> str:
        with open(image_path, "rb") as f:
            return base64.b64encode(f.read()).decode()

    @staticmethod
    def _parse_json(content: str) -> dict:
        """解析 JSON，兼容 ```json ``` 包裹"""
        if not content:
            return {}
        text = content.strip()
        if text.startswith("```"):
            text = re.sub(r"^```(?:json)?\s*", "", text)
            text = re.sub(r"\s*```$", "", text).strip()
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            logger.warning("OCR 返回非 JSON: %s", content[:200])
            return {}


# ----------------- 全局单例 -----------------

_default_ocr: OCREngine | None = None


def get_default_ocr() -> OCREngine:
    """获取全局默认 OCR 引擎（基于 model_config.yaml 的 ocr 段）"""
    global _default_ocr
    if _default_ocr is None:
        config = _load_ocr_config()
        _default_ocr = OCREngine(config)
    return _default_ocr


def _load_ocr_config() -> dict:
    try:
        from app.services.config_service import load_ocr_config
        return load_ocr_config()
    except Exception as e:
        logger.warning("读取 ocr 配置失败，降级 disabled: %s", e)
        return {"mode": "disabled"}


def reset_default_ocr() -> None:
    """重置全局 OCR 引擎（配置变更后调用）"""
    global _default_ocr
    _default_ocr = None
