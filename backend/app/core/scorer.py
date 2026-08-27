"""职位评分引擎

评分模型（两层过滤）：
    第一层：大方向匹配（required_keywords）
        - 职位必须包含任一必选关键词，否则直接跳过（不评分）
    第二层：评分
        总分 = base_score + Σ(正向命中) + Σ(负向命中)

判断：
    - 大方向不匹配 → should_apply=false（reasons=["大方向不匹配"]）
    - 任一 "exclude" 关键词命中 → 一票否决，should_apply=false
    - 总分 < threshold → should_apply=false
    - 总分 >= threshold → should_apply=true

对应方案第十节。
"""
from __future__ import annotations

from typing import Any

from app.utils.logger import get_logger

logger = get_logger(__name__)


class JobScorer:
    """职位评分器"""

    def __init__(self, scoring_config: dict):
        self.base_score: int = int(scoring_config.get("base_score", 50))
        self.threshold: int = int(scoring_config.get("threshold", 40))
        self.positive: list[dict] = scoring_config.get("positive_keywords", []) or []
        self.negative: list[dict] = scoring_config.get("negative_keywords", []) or []
        # 大方向必选关键词（第一层过滤），为空时跳过大方向检查
        self.required: list[str] = [
            kw for kw in (scoring_config.get("required_keywords") or [])
            if isinstance(kw, str) and kw.strip()
        ]

    # ----------------- 主入口 -----------------

    def score(self, job_title: str, job_desc: str = "", tags: list[str] | None = None) -> dict[str, Any]:
        """对单个职位打分

        Args:
            job_title: 职位标题
            job_desc: 职位描述（可选）
            tags: 标签列表（可选）

        Returns:
            {
              "score": int,
              "should_apply": bool,
              "reasons": [str, ...],
              "excluded": bool,
              "excluded_by": str | None
            }
        """
        # 拼接所有可匹配文本（统一小写）
        parts = [job_title or "", job_desc or ""]
        if tags:
            parts.extend(tags)
        text = " ".join(parts).lower()

        reasons: list[str] = []
        excluded = False
        excluded_by: str | None = None

        # 0. 第一层过滤：大方向匹配（必选关键词）
        # 职位必须包含至少一个必选关键词，否则直接跳过
        if self.required:
            matched_required = any(
                self._match(kw, text) for kw in self.required
            )
            if not matched_required:
                return {
                    "score": 0,
                    "should_apply": False,
                    "reasons": ["大方向不匹配（未命中必选关键词）"],
                    "excluded": False,
                    "excluded_by": None,
                    "base_score": self.base_score,
                    "threshold": self.threshold,
                    "direction_mismatch": True,
                }

        # 1. 排除关键词（一票否决）
        for kw in self.negative:
            mode = kw.get("mode", "penalty")
            if mode == "exclude" and self._match(kw["keyword"], text):
                excluded = True
                excluded_by = kw["keyword"]
                reasons.append(f"❌ 排除命中: {kw['keyword']}")
                # 不立即 return，记录所有命中便于审计
                break  # 第一个 exclude 即可决定

        # 2. 正向加分
        score = self.base_score
        if not excluded:
            for kw in self.positive:
                if self._match(kw["keyword"], text):
                    w = int(kw.get("weight", 0))
                    score += w
                    reasons.append(f"+{w} {kw['keyword']}")

        # 3. 负向减分（penalty 模式）
        if not excluded:
            for kw in self.negative:
                mode = kw.get("mode", "penalty")
                if mode == "penalty" and self._match(kw["keyword"], text):
                    w = int(kw.get("weight", 0))
                    score += w  # weight 已为负数
                    reasons.append(f"{w} {kw['keyword']}")

        should_apply = (not excluded) and score >= self.threshold

        return {
            "score": score,
            "should_apply": should_apply,
            "reasons": reasons,
            "excluded": excluded,
            "excluded_by": excluded_by,
            "base_score": self.base_score,
            "threshold": self.threshold,
        }

    # ----------------- 内部 -----------------

    @staticmethod
    def _match(keyword: str, text_lower: str) -> bool:
        """关键词匹配（大小写不敏感，子串包含）"""
        if not keyword:
            return False
        return keyword.lower() in text_lower

    # ----------------- 便捷 -----------------

    def score_job(self, job: dict) -> dict[str, Any]:
        """对职位字典打分（兼容 VLM 返回的 job 结构）"""
        return self.score(
            job_title=job.get("title", ""),
            job_desc=job.get("description", ""),
            tags=job.get("tags"),
        )


# ----------------- 全局工厂 -----------------


_default_scorer: JobScorer | None = None


def get_default_scorer() -> JobScorer:
    """从 default.yaml 加载评分规则的全局单例"""
    global _default_scorer
    if _default_scorer is None:
        from app.services.config_service import get_scoring_config
        _default_scorer = JobScorer(get_scoring_config())
    return _default_scorer


def reset_default_scorer() -> None:
    """配置变更后重置"""
    global _default_scorer
    _default_scorer = None
