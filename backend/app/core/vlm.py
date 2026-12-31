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
import os
import re
import time
from datetime import date
from pathlib import Path

import requests

from app.utils.logger import get_logger

logger = get_logger(__name__)


# 状态检测不返回坐标，可缩放输入图以降低视觉 token 编码耗时
# （3024x1654 整图约 12s，缩到 1512 宽约 2.5s；弹窗/验证码文字仍清晰可辨）
STATE_DETECT_MAX_WIDTH = 1512
# 评论区裁剪图文字密集，限制宽度减少远端多模态长尾耗时
COMMENTS_MAX_WIDTH = 1200


# ----------------- 抖音电脑版 Prompt -----------------

# 抖音自动化是一个「状态机」流程：视频流 → 评论区 → 个人主页 → 私信侧边栏。
# 每步操作前先识别当前处于哪一状态，据此决定下一步动作。
_PROMPT_DOUYIN_STATE = """分析这张抖音电脑版客户端截图，判断当前界面所处的状态，只返回JSON：
{
  "state": "feed | comments | profile | dm | login | captcha | other",
  "username": "当前界面显示的用户昵称（个人主页/私信面板时填写，否则留空）"
}
字段说明：
- feed：视频播放主界面，右侧是点赞/评论/收藏等竖排图标，评论区未打开
- comments：视频右侧已展开评论面板（有一列评论，每条评论带头像和昵称）
- profile：某用户的个人主页（顶部有头像、昵称、关注/私信按钮，下方是作品列表）
- dm：个人主页右侧已打开私信聊天侧边栏（顶部是对方昵称，底部有输入框）
- login：出现登录弹窗/需要登录
- captcha：出现滑块/验证码/安全验证
- other：以上都不是
只返回JSON，不要其他文字。"""

# 识别评论面板里的评论者：每条评论左侧的圆形头像 + 昵称。
# 返回头像中心坐标，供 Worker 逐个点击头像进入其主页。
_PROMPT_DOUYIN_COMMENTS = """分析这张抖音评论区截图，从上到下识别每一条评论的发布者，返回JSON：
{
  "comments": [
    {"username": "用户昵称", "avatar_center": [x, y], "comment_text": "评论正文"}
  ]
}
要求：
- 只识别评论区里带头像的普通用户评论，包括点击「展开N条回复 / 展开更多」后显示出来的缩进回复；忽略「作者」置顶标签、广告、空白占位
- avatar_center 是该条评论或回复左侧圆形头像的中心像素坐标 [x, y]（图片左上角为原点；缩进回复的头像更靠右，按实际看到的头像位置填写）
- comment_text 是该用户评论的正文内容；识别不到时留空字符串 ""
- 按评论从上到下的顺序输出
- 昵称识别不准时按看到的原样返回，识别不到头像的条目跳过
只返回JSON，不要其他文字。"""

# 编号头像映射：坐标由像素检测确定，VLM 只负责把红色编号映射到右侧昵称
_PROMPT_DOUYIN_NUMBERED_AVATARS = """分析这张抖音评论区截图：每个圆形头像右上角都有一个红底白字的数字编号（1、2、3...），数字标在哪个头像上，就代表该条评论/回复的头像编号。
只识别带编号的头像右侧紧邻的昵称与评论正文，返回JSON：
{
  "avatars": [
    {"index": 1, "username": "该编号头像对应的昵称", "comment_text": "评论正文", "is_author": false}
  ]
}
要求：
- index 必须是图中实际看到的红色数字编号（整数），不要猜测未出现的编号
- username 是编号头像右侧该条评论或回复的发布者昵称，忽略「作者」标签、广告与无关文字
- 缩进回复同样带编号，按对应编号输出
- comment_text 识别不到时留空字符串 ""
- is_author：昵称旁有「作者」标签，或明显是本视频作者自评/自己回复自己时设为 true，否则 false
- 不要输出任何坐标；只返回JSON，不要其他文字。"""

# 右侧操作栏编号图标：只让 VLM 认语义编号，坐标由像素检测给出
_PROMPT_NUMBERED_FEED_ICON = """分析这张抖音视频右侧竖排操作栏截图：每个白色图标右上角都有一个红底白字的数字编号（1、2、3...）。
哪个编号是「圆角对话气泡，内部有三个小圆点」的评论图标？
只返回JSON：
{
  "index": 3
}
要求：
- index 必须是图中实际看到的红色数字编号（整数），不要猜测未出现的编号
- 不要输出任何坐标；只返回JSON，不要其他文字。
- 识别不到时返回 {"index": 0}。"""

# 展开回复编号链接：像素给出候选行，VLM 只认「展开」语义编号，不报坐标
_PROMPT_NUMBERED_EXPAND_LINK = """分析这张抖音评论区截图：每个候选链接行旁边都有一个红底白字的数字编号（1、2、3...）。
哪个编号对应的文字是「展开N条回复」或「展开更多」（带向下小箭头的折叠回复链接）？
只返回JSON：
{
  "index": 2
}
要求：
- index 必须是图中实际看到的红色数字编号（整数），不要猜测未出现的编号
- 不要输出任何坐标；只返回JSON，不要其他文字。
- 没有符合的返回 {"index": 0}。"""

# 评论意向语义匹配：字面未命中时，由 VLM 判断是否与配置关键词语义相近
_PROMPT_DOUYIN_INTENT_MATCH = """分析这条抖音评论与给定关键词的语义关系，只返回JSON：
{
  "matched": true/false,
  "keyword": "命中的意向关键词；未命中留空",
  "exclude_keyword": "命中的排除关键词；未命中留空"
}
评论内容：__COMMENT__
意向关键词：__INTENTS__
排除关键词：__EXCLUDES__
匹配模式：__MODE__（any=命中任一意向词，all=全部意向词都需命中）
要求：
- 字面命中或语义相近都算命中：如「怎么买/哪儿入手/有链接吗/想了解/多少钱/什么价/怎么订」与「价格/怎么买/想要/联系」语义相近
- 排除词字面或语义相近都算命中排除，且排除优先
- 不要扩大到明显无关内容；拿不准时 matched 设为 false
- 意向关键词为空时 matched 按是否命中排除词判断
只返回JSON，不要其他文字。"""

# 编号搜索卡片：像素检测候选卡片矩形并标红编号，VLM 只选「第一行最左侧第一个视频」
_PROMPT_DOUYIN_SEARCH_NUMBERED_CARDS = """分析这张抖音搜索结果截图：图中红色圆圈数字 1、2、3... 标出了候选视频卡片的编号。
找出「第一行最左侧第一个真实视频封面」对应的红色编号，返回JSON：
{
  "index": 1
}
要求：
- 只返回图中实际看到的编号整数；忽略未编号的搜索框、分类标签和加载占位图
- 如果编号卡片里没有符合条件的视频封面，返回 {"index": 0}
- 不要输出坐标或昵称，只返回JSON，不要其他文字。"""

# 在私信「消息」列表里定位指定用户的会话行（避免盲点第一行误发旧会话）
_PROMPT_DOUYIN_FIND_CONVERSATION = """分析这张抖音私信会话列表截图（只包含会话行，没有顶部搜索框），从上到下读取每条会话的昵称，找到昵称为「{target}」的那条会话，返回JSON：
{{
  "found": true/false,
  "center": [x, y]
}}
要求：
- 允许少量 OCR 噪音与表情符号差异，但必须是同一用户；不要拿相近昵称的其它会话充数
- center 是该会话昵称文字所在的整行中心像素坐标 [x, y]（以本图左上角为原点）
- 不要返回顶部搜索框、标题栏或空白区域
- 列表里还没有「{target}」时 found 设为 false，center 为 null，不要猜位置
只返回JSON，不要其他文字。"""

# 视频级前置筛选：读取左下角视频标题与 #话题，不写死屏幕坐标
_PROMPT_DOUYIN_VIDEO_CAPTION = """分析这张抖音视频页面截图，读取左下角视频标题、#话题，并判断是否为广告，返回JSON：
{
  "title": "左下角视频标题正文",
  "topics": ["旅游出行", "富游中国"],
  "text": "标题正文 #旅游出行 #富游中国",
  "author": "左下角作者昵称",
  "is_ad": false,
  "ad_reason": ""
}
要求：
- 只依据左下角作者/标题区域和左下角推广卡片判断：作者昵称旁出现「广告」标识，或左下角出现带橙色/高亮行动按钮（如「测一测」「立即下载」「去下载」「领取」「了解详情」）的推广卡片，视为广告，is_ad 设为 true，ad_reason 写明依据
- 普通视频哪怕画面中有测试题、商品展示或评论讨论，只要左下角没有「广告」标识或推广卡片，is_ad 必须为 false
- 只识别左下角视频标题和 #话题，忽略顶部搜索框、发布日期、弹幕、画面中央字幕、评论文字、右侧悬浮话题和底部弹幕输入框
- topics 去掉开头的 # 号，只保留话题文字；没有话题时返回空数组
- text 为标题与话题合并后的完整可检索文本；识别不到时 title/topics/text 均为空
只返回JSON，不要其他文字。"""

# 识别个人主页顶部的身份信息，用于排除同行/营销号
_PROMPT_DOUYIN_PROFILE_INFO = """分析这张抖音个人主页截图，只识别顶部个人资料区的身份信息，返回JSON：
{
  "username": "用户昵称",
  "works_count": "0",
  "following_count": "360",
  "followers_count": "53",
  "likes_count": "39",
  "douyin_id": "60658294"
}
字段说明：
- works_count：作品数量（顶部「作品 0」或作品页签旁数字）
- following_count：「关注」后面的数字
- followers_count：「粉丝」后面的数字
- likes_count：「获赞」后面的数字
- douyin_id：「抖音号」后面的字符串，只保留号码本身，不要带「抖音号：」
- 如果数字带「万/w/k/千」，按画面原样保留，例如「1.2万」「3k」
- 任一字段识别不到时填空字符串 ""
只返回JSON，不要其他文字。"""

# 识别视频播放页上这条视频的发布日期，用于排除长期未更新/营销同行
_PROMPT_DOUYIN_VIDEO_DATE = """今天是 {today}。分析这张抖音视频左下角的信息栏，识别这条视频的发布时间并换算成标准日期，返回JSON：
{{
  "publish_date": "YYYY-MM-DD",
  "raw_text": "6天前"
}}
要求：
- 发布时间通常在圆点「·」后面，例如「@作者 文案 · 6天前」「@作者 文案 · 2025年3月1日」「@作者 文案 · 3小时前」
- raw_text 原样抄录画面上的时间文字；publish_date 结合「今天是 {today}」换算成 YYYY-MM-DD
- 换算参考：「刚刚 / N分钟前 / N小时前 / 今天 / 昨天」→ 今天或昨天；「前天」→ 减 2 天；「N天前」→ 减 N 天；「N周前」→ 减 7×N 天；「N个月前」→ 减 30×N 天；「N年前」→ 减 365×N 天；无年份的「12月20日」按 {year} 年补全；「上周X」按最近 7 天内推算
- 只取这条视频本身的发布时间，不要返回评论时间或作者注册时间
- 找不到发布时间时两个字段都填空字符串 ""
只返回JSON，不要其他文字。"""

# 通用「找元素」：给一段中文描述，让 VLM 返回该元素中心坐标。
# 用于定位右侧评论图标、「私信」按钮、私信输入框、发送按钮等无文字或文字很小的图标按钮。
_PROMPT_DOUYIN_FIND_ELEMENT = """分析这张抖音电脑版客户端截图，找到{description}的位置，返回JSON：
{{
  "found": true/false,
  "center": [x, y]
}}
center 是目标元素中心的像素坐标 [x, y]（截图左上角为原点）。找不到则 found 设为 false。
定位注意：右侧操作栏从上到下通常是「作者头像 → 爱心点赞 → 圆角对话气泡评论图标（下方带评论数字）→ 星形收藏 → 分享箭头」。评论图标是爱心正下方的对话气泡，不是头像、不是爱心、不是星星；请按相邻图标的相对位置判断。
只返回JSON，不要其他文字。"""


class VLMEngine:
    """视觉语言模型引擎"""

    def __init__(self, config: dict):
        self.mode: str = config.get("mode", "disabled")
        self.config: dict = config
        self.timeout: int = int(config.get("timeout", 30))
        self.max_retries: int = int(config.get("max_retries", 2))
        # 由 worker 注入停止检查：远端超时重试期间也要能立刻响应「停止任务」
        self.stop_check = None

        if self.mode not in ("ollama", "remote", "disabled"):
            logger.warning("未知 VLM 模式 %s，降级为 disabled", self.mode)
            self.mode = "disabled"

        # remote 模式缺密钥时提前告警：否则每轮识别都静默返回 error，
        # 表现为「识别不到评论/界面状态 → 流程停止」，很难定位
        if self.mode == "remote" and not (
            config.get("remote_api_key") or os.environ.get("DEEPSEEK_API_KEY")
        ):
            logger.warning(
                "VLM 为 remote 模式但未配置密钥：请设置环境变量 DEEPSEEK_API_KEY "
                "或填写 model_config.yaml 的 remote_api_key"
            )

    # ----------------- 抖音电脑版 -----------------

    def detect_douyin_state(self, screenshot_path: str | Path) -> dict:
        """识别抖音当前界面状态（feed/comments/profile/dm/login/captcha/other）

        状态检测不需要坐标，缩放输入图以降低视觉 token 耗时。

        Returns:
            {"state": ..., "username": ...}  失败时含 "error"
        """
        if self.mode == "disabled":
            return {"state": "unknown", "username": "", "error": "VLM disabled"}
        return self._call_with_retry(
            screenshot_path, _PROMPT_DOUYIN_STATE, max_width=STATE_DETECT_MAX_WIDTH
        )

    def recognize_douyin_comments(self, screenshot_path: str | Path) -> dict:
        """识别评论面板中的评论者（昵称 + 头像中心坐标 + 评论正文）

        Returns:
            {"comments": [{"username": ..., "avatar_center": [x, y],
                           "comment_text": ...}, ...]}
            失败时含 "error"
        """
        if self.mode == "disabled":
            return {"comments": [], "error": "VLM disabled"}
        result = self._call_with_retry(
            screenshot_path, _PROMPT_DOUYIN_COMMENTS, max_width=COMMENTS_MAX_WIDTH
        )
        if isinstance(result, dict) and isinstance(result.get("comments"), list):
            # 过滤非法项：必须是 dict 且带二元坐标；comment_text 识别不到留空，不过滤
            kept: list[dict] = []
            for c in result["comments"]:
                if not (isinstance(c, dict)
                        and isinstance(c.get("avatar_center"), (list, tuple))
                        and len(c["avatar_center"]) == 2):
                    continue
                item = dict(c)
                item["comment_text"] = str(item.get("comment_text") or "")
                kept.append(item)
            result["comments"] = kept
        return result

    def recognize_numbered_expand_link(
        self, screenshot_path: str | Path, count: int,
    ) -> dict:
        """从带红圈编号的候选行中认出「展开N条回复/展开更多」的编号（坐标由像素给出）"""
        if self.mode == "disabled":
            return {"error": "VLM disabled"}
        result = self._call_with_retry(
            screenshot_path, _PROMPT_NUMBERED_EXPAND_LINK,
            max_width=COMMENTS_MAX_WIDTH,
        )
        if not isinstance(result, dict) or "error" in result:
            return result if isinstance(result, dict) else {"error": "VLM 返回异常"}
        try:
            idx = int(result.get("index"))
        except (TypeError, ValueError):
            return {"index": 0}
        return {"index": idx if 1 <= idx <= count else 0}

    def recognize_numbered_feed_icon(
        self, screenshot_path: str | Path, count: int,
    ) -> dict:
        """从带红圈编号的右侧操作栏图标中认出评论气泡的编号（坐标由像素给出）

        Returns:
            {"index": 1..count，识别不到为 0}；失败时含 "error"
        """
        if self.mode == "disabled":
            return {"error": "VLM disabled"}
        result = self._call_with_retry(
            screenshot_path, _PROMPT_NUMBERED_FEED_ICON,
            max_width=COMMENTS_MAX_WIDTH,
        )
        if not isinstance(result, dict) or "error" in result:
            return result if isinstance(result, dict) else {"error": "VLM 返回异常"}
        try:
            idx = int(result.get("index"))
        except (TypeError, ValueError):
            return {"index": 0}
        return {"index": idx if 1 <= idx <= count else 0}

    def recognize_numbered_avatars(
        self, screenshot_path: str | Path, count: int,
    ) -> dict:
        """把图中红色数字编号映射到评论者昵称（坐标由像素检测给出，VLM 不输出坐标）

        Returns:
            {"avatars": [{"index": 1, "username": ..., "comment_text": ...}, ...]}
            失败时含 "error"
        """
        if self.mode == "disabled":
            return {"avatars": [], "error": "VLM disabled"}
        result = self._call_with_retry(
            screenshot_path, _PROMPT_DOUYIN_NUMBERED_AVATARS,
            max_width=COMMENTS_MAX_WIDTH,
        )
        if isinstance(result, dict):
            items = result.get("avatars")
            if items is None:
                items = result.get("comments")
            if isinstance(items, list):
                kept: list[dict] = []
                for c in items:
                    if not isinstance(c, dict):
                        continue
                    try:
                        idx = int(c.get("index"))
                    except (TypeError, ValueError):
                        continue
                    if not (1 <= idx <= count):
                        continue
                    item = dict(c)
                    item["index"] = idx
                    item["username"] = str(item.get("username") or "").strip()
                    item["comment_text"] = str(item.get("comment_text") or "")
                    if item["username"]:
                        kept.append(item)
                result["avatars"] = kept
        return result

    def recognize_numbered_search_card(
        self, screenshot_path: str | Path, count: int,
    ) -> dict:
        """从带红色编号的搜索结果卡片中选择「第一行最左侧第一个视频」编号。"""
        if self.mode == "disabled":
            return {"index": 0, "error": "VLM disabled"}
        result = self._call_with_retry(
            screenshot_path, _PROMPT_DOUYIN_SEARCH_NUMBERED_CARDS,
            max_width=COMMENTS_MAX_WIDTH,
        )
        if isinstance(result, dict) and "index" in result:
            try:
                idx = int(result["index"])
            except (TypeError, ValueError):
                idx = 0
            result["index"] = idx if 1 <= idx <= count else 0
        return result

    def match_comment_intent(
        self, screenshot_path: str | Path, comment_text: str,
        intent_keywords: list[str], exclude_keywords: list[str],
        match_mode: str = "any",
    ) -> dict:
        """VLM 语义判断评论是否与意向/排除关键词相近（字面未命中时兜底）。"""
        if self.mode == "disabled":
            return {"matched": False, "keyword": "", "exclude_keyword": "", "error": "VLM disabled"}
        prompt = (_PROMPT_DOUYIN_INTENT_MATCH
                  .replace("__COMMENT__", str(comment_text or "")[:300])
                  .replace("__INTENTS__", "、".join(intent_keywords or []) or "（无）")
                  .replace("__EXCLUDES__", "、".join(exclude_keywords or []) or "（无）")
                  .replace("__MODE__", match_mode))
        result = self._call_with_retry(
            screenshot_path, prompt, max_width=COMMENTS_MAX_WIDTH
        )
        if isinstance(result, dict) and "error" not in result:
            exclude_kw = str(result.get("exclude_keyword") or "").strip()
            matched = bool(result.get("matched")) and not exclude_kw
            result.update({
                "matched": matched,
                "keyword": "" if not matched else str(result.get("keyword") or "").strip(),
                "exclude_keyword": exclude_kw,
            })
        return result

    def recognize_video_caption(self, screenshot_path: str | Path) -> dict:
        """识别视频左下角标题与 #话题，用于视频级关键词前置筛选。"""
        if self.mode == "disabled":
            return {"title": "", "topics": [], "text": "", "error": "VLM disabled"}
        result = self._call_with_retry(
            screenshot_path, _PROMPT_DOUYIN_VIDEO_CAPTION, max_width=1600
        )
        if isinstance(result, dict) and "error" not in result:
            title = str(result.get("title") or "").strip()
            raw_topics = result.get("topics")
            topics = [
                str(t).strip().lstrip("#") for t in (raw_topics or [])
                if str(t).strip().lstrip("#")
            ] if isinstance(raw_topics, list) else []
            text = str(result.get("text") or "").strip()
            if not text:
                text = " ".join([title] + [f"#{t}" for t in topics]).strip()
            author = str(result.get("author") or "").strip()
            is_ad = bool(result.get("is_ad"))
            ad_reason = str(result.get("ad_reason") or "").strip()
            result.update({
                "title": title, "topics": topics, "text": text,
                "author": author, "is_ad": is_ad, "ad_reason": ad_reason,
            })
        return result

    def recognize_douyin_profile_info(
        self,
        screenshot_path: str | Path,
        crop_ratio: tuple[float, float, float, float] | None = None,
    ) -> dict:
        """识别个人主页顶部身份信息（作品/关注/粉丝/获赞/抖音号）

        Returns:
            {"username": ..., "works_count": ..., "following_count": ...,
             "followers_count": ..., "likes_count": ..., "douyin_id": ...}
            失败时含 "error"
        """
        if self.mode == "disabled":
            return {"error": "VLM disabled"}

        search_path = screenshot_path
        if crop_ratio is not None:
            try:
                from PIL import Image

                img = Image.open(str(screenshot_path))
                w, h = img.size
                crop_box = (
                    int(w * crop_ratio[0]), int(h * crop_ratio[1]),
                    int(w * crop_ratio[2]), int(h * crop_ratio[3]),
                )
                cropped = img.crop(crop_box)
                tmp_path = str(screenshot_path).replace(".png", "_profilecrop.png")
                cropped.save(tmp_path)
                search_path = tmp_path
            except Exception as e:
                logger.warning("主页身份识别裁剪失败，降级全图: %s", e)
                search_path = screenshot_path

        return self._call_with_retry(
            search_path, _PROMPT_DOUYIN_PROFILE_INFO, max_width=STATE_DETECT_MAX_WIDTH
        )

    def recognize_douyin_video_date(
        self,
        screenshot_path: str | Path,
        crop_ratio: tuple[float, float, float, float] | None = None,
    ) -> dict:
        """识别视频播放页中当前视频的发布日期。

        Returns:
            {"publish_date": "YYYY-MM-DD"}，找不到或失败时 publish_date 为空 / 含 "error"
        """
        if self.mode == "disabled":
            return {"error": "VLM disabled"}

        search_path = screenshot_path
        if crop_ratio is not None:
            try:
                from PIL import Image

                img = Image.open(str(screenshot_path))
                w, h = img.size
                crop_box = (
                    int(w * crop_ratio[0]), int(h * crop_ratio[1]),
                    int(w * crop_ratio[2]), int(h * crop_ratio[3]),
                )
                cropped = img.crop(crop_box)
                tmp_path = str(screenshot_path).replace(".png", "_videodatecrop.png")
                cropped.save(tmp_path)
                search_path = tmp_path
            except Exception as e:
                logger.warning("裁剪视频日期区域失败: %s", e)

        today = date.today()
        prompt = _PROMPT_DOUYIN_VIDEO_DATE.format(
            today=today.isoformat(), year=today.year,
        )
        return self._call_with_retry(
            search_path, prompt, max_width=STATE_DETECT_MAX_WIDTH
        )

    def find_douyin_element(
        self,
        screenshot_path: str | Path,
        description: str,
        crop_ratio: tuple[float, float, float, float] | None = None,
    ) -> dict:
        """按中文描述在抖音截图中定位 UI 元素（评论图标/私信按钮/输入框/发送按钮等）

        支持先裁剪指定区域（小图坐标更准），再把命中坐标换算回全图坐标。

        Args:
            screenshot_path: 截图路径
            description: 元素描述，如「视频右侧的评论图标」「右上角的私信按钮」
            crop_ratio: 裁剪区域 (left, top, right, bottom) 比例，None 为全图

        Returns:
            {"found": bool, "center": [x, y]}  坐标为全图坐标，失败含 "error"
        """
        if self.mode == "disabled":
            return {"found": False, "error": "VLM disabled"}

        search_path = screenshot_path
        crop_box = None
        if crop_ratio is not None:
            try:
                from PIL import Image

                img = Image.open(str(screenshot_path))
                w, h = img.size
                crop_box = (
                    int(w * crop_ratio[0]), int(h * crop_ratio[1]),
                    int(w * crop_ratio[2]), int(h * crop_ratio[3]),
                )
                cropped = img.crop(crop_box)
                tmp_path = str(screenshot_path).replace(".png", "_dycrop.png")
                cropped.save(tmp_path)
                search_path = tmp_path
                logger.info(
                    "find_douyin_element 裁剪「%s」: 原图 %dx%d -> %s",
                    description, w, h, crop_box,
                )
            except Exception as e:
                logger.warning("裁剪失败「%s」，降级全图: %s", description, e)
                crop_box = None
                search_path = screenshot_path

        prompt = _PROMPT_DOUYIN_FIND_ELEMENT.format(description=description)
        result = self._call_with_retry(search_path, prompt)
        if not isinstance(result, dict):
            return {"found": False, "error": "bad_response"}

        if result.get("found") and isinstance(result.get("center"), (list, tuple)):
            lx, ly = int(result["center"][0]), int(result["center"][1])
            if crop_box:
                cx = lx + crop_box[0]
                cy = ly + crop_box[1]
                logger.info(
                    "find_douyin_element 命中「%s」: 裁剪坐标=(%d,%d) -> 全图=(%d,%d)",
                    description, lx, ly, cx, cy,
                )
                return {"found": True, "center": [cx, cy], "source": "vlm_crop"}
            return {"found": True, "center": [lx, ly], "source": "vlm"}

        return result

    def find_douyin_conversation(
        self,
        screenshot_path: str | Path,
        target_username: str,
        crop_ratio: tuple[float, float, float, float] = (0.7, 0.0, 1.0, 1.0),
    ) -> dict:
        """在私信消息列表中定位目标用户的会话行（坐标为全图坐标）

        Returns:
            {"found": bool, "center": [x, y] | None}  失败含 "error"
        """
        if self.mode == "disabled":
            return {"found": False, "error": "VLM disabled"}
        search_path = screenshot_path
        crop_box = None
        try:
            from PIL import Image

            img = Image.open(str(screenshot_path))
            w, h = img.size
            crop_box = (
                int(w * crop_ratio[0]), int(h * crop_ratio[1]),
                int(w * crop_ratio[2]), int(h * crop_ratio[3]),
            )
            tmp_path = str(screenshot_path).replace(".png", "_inboxcrop.png")
            img.crop(crop_box).save(tmp_path)
            search_path = tmp_path
        except Exception as e:
            logger.warning("消息列表裁剪失败，降级全图: %s", e)
            crop_box = None
            search_path = screenshot_path

        prompt = _PROMPT_DOUYIN_FIND_CONVERSATION.format(target=target_username)
        result = self._call_with_retry(search_path, prompt)
        if not isinstance(result, dict):
            return {"found": False, "error": "bad_response"}
        if result.get("found") and isinstance(result.get("center"), (list, tuple)):
            if len(result["center"]) == 2:
                try:
                    lx, ly = int(result["center"][0]), int(result["center"][1])
                    if crop_box:
                        lx += crop_box[0]
                        ly += crop_box[1]
                    return {"found": True, "center": [lx, ly]}
                except (TypeError, ValueError):
                    pass
        return {"found": False, "center": None}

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

    def _call_with_retry(
        self, image_path: str | Path, prompt: str, max_width: int | None = None
    ) -> dict:
        """带重试的 VLM 调用"""
        last_error: str | None = None
        for attempt in range(1, self.max_retries + 2):  # 至少调用 1 次
            if self.stop_check and self.stop_check():
                logger.info("收到停止请求，中止 VLM 调用/重试")
                return {"error": "任务已停止"}
            try:
                return self._call_vlm(image_path, prompt, max_width=max_width)
            except Exception as e:
                last_error = str(e)
                if self.stop_check and self.stop_check():
                    logger.info("收到停止请求，中止 VLM 重试")
                    return {"error": "任务已停止"}
                logger.warning(
                    "VLM 调用失败 (第 %d/%d 次): %s",
                    attempt, self.max_retries + 1, e,
                )
        logger.error("VLM 调用最终失败: %s", last_error)
        return {"error": last_error or "unknown"}

    def _call_vlm(
        self, image_path: str | Path, prompt: str, max_width: int | None = None
    ) -> dict:
        """统一调用入口"""
        img_b64 = self._encode_image(image_path, max_width=max_width)
        if self.mode == "ollama":
            raw = self._call_ollama(img_b64, prompt)
        elif self.mode == "remote":
            raw = self._call_remote(img_b64, prompt)
        else:
            return {"error": "VLM disabled"}
        return self._parse_json_response(raw)

    def _encode_image(self, image_path: str | Path, max_width: int | None = None) -> str:
        """编码图片为 base64

        max_width: 超过该宽度则等比缩小后再编码。图像编码（视觉 token）耗时
        与像素数近似线性：整图 3024x1654 约 4175 token、约 12s；缩到 1512
        宽后约 1355 token、约 2.5s。仅用于不需要坐标的识别（如状态检测）。
        """
        if max_width:
            try:
                import io

                from PIL import Image

                img = Image.open(image_path)
                if img.width > max_width:
                    ratio = max_width / img.width
                    img = img.convert("RGB").resize(
                        (max_width, max(1, round(img.height * ratio))),
                        Image.LANCZOS,
                    )
                    buf = io.BytesIO()
                    img.save(buf, format="PNG")
                    return base64.b64encode(buf.getvalue()).decode()
            except Exception as e:
                logger.warning("图片缩放失败，改用原图: %s", e)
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
        # 抖音方法均要求 dict 结构，非 dict 统一返回错误
        if not isinstance(result, dict):
            logger.warning("VLM 返回非 dict: %s", type(result).__name__)
            return {"error": f"返回类型异常: {type(result).__name__}", "raw": content[:500]}
        return result

    # ----------------- Ollama 通道 -----------------

    def _call_ollama(self, img_b64: str, prompt: str) -> str:
        url = self.config.get("ollama_url", "http://localhost:11434").rstrip("/")
        model = self.config.get("ollama_model", "qwen2.5vl:3b")
        # 必须显式指定 num_ctx：ollama 默认按模型最大上下文（qwen3-vl 为 262144）
        # 预分配 KV 缓存，实测占用 42GB，在 64GB 机器上与 Chrome 抢占内存后
        # 推理速度掉到 1/10（状态检测 0.4s → 10s）。16384 足够容纳整图
        # （3024x1654 ≈ 4200 prompt token）与输出。
        num_ctx = int(self.config.get("num_ctx", 16384))
        temperature = float(self.config.get("temperature", 0.1))
        # 会话常驻，避免两次运行之间模型被卸载后从外置硬盘重新加载（约 10s）
        keep_alive = str(self.config.get("keep_alive", "30m"))
        # 思考模型（如 qwen3-vl:4b / 8b 的 thinking 版）需要在 prompt 末尾加
        # /no_think 才能真正减少思考（API 的 think:false 对它不生效）。
        # 非思考模型（instruct 版）相反：实测同一请求带 think:false + /no_think
        # 会走异常慢路径（24.76s），去掉后 3.45s，输出完全一致。
        is_thinking_model = "instruct" not in model.lower()
        full_prompt = f"{prompt}\n/no_think" if is_thinking_model else prompt
        payload = {
            "model": model,
            "messages": [{"role": "user", "content": full_prompt, "images": [img_b64]}],
            "format": "json",
            "stream": False,
            "keep_alive": keep_alive,
            "options": {
                "num_ctx": num_ctx,
                "temperature": temperature,
            },
        }
        if is_thinking_model:
            payload["think"] = False
        # 带连接重试的调用（ollama 崩溃/重启时自动等待恢复）
        max_retries = 3
        for attempt in range(1, max_retries + 1):
            try:
                resp = requests.post(
                    f"{url}/api/chat",
                    json=payload,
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
        # 密钥优先取配置，其次读环境变量（配置文件在 git 跟踪范围内，
        # 把 key 写进 yaml 有提交泄露风险，推荐用 DEEPSEEK_API_KEY 注入）
        api_key = self.config.get("remote_api_key") or os.environ.get(
            "DEEPSEEK_API_KEY", ""
        )
        model = self.config.get("remote_model", "gpt-4o")
        if not url:
            raise ValueError("remote_url 未配置")
        if not api_key:
            raise ValueError("remote_api_key 未配置（可设置环境变量 DEEPSEEK_API_KEY）")
        payload = {
            "model": model,
            "messages": [{
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{img_b64}"}},
                ],
            }],
            "response_format": {"type": "json_object"},
        }
        # DeepSeek 的 deepseek-flash 默认开启思考模式：截图提取只要求按 schema
        # 输出，思考会让单次耗时增加 3~5 倍。OpenAI 等其他端点不接受该字段，
        # 因此仅在配置显式开启时发送。
        if self.config.get("remote_disable_thinking"):
            payload["thinking"] = {"type": "disabled"}
        resp = requests.post(
            f"{url}/chat/completions",
            json=payload,
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=self.timeout,
        )
        resp.raise_for_status()
        return resp.json()["choices"][0]["message"]["content"]

    def _test_remote(self) -> dict:
        url = self.config.get("remote_url", "").rstrip("/")
        api_key = self.config.get("remote_api_key") or os.environ.get(
            "DEEPSEEK_API_KEY", ""
        )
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
