"""职位筛选引擎

六类过滤：
1. 黑名单匹配 — 公司名命中黑名单公司/关键词 → 跳过
2. 三天去重 — 同一公司 N 天内已投递过 → 跳过
3. 猎头过滤 — 用户关闭投递猎头时，猎头职位 → 跳过
4. 代招过滤 — 用户关闭投递代招时，代招职位 → 跳过
5. 城市过滤 — 用户设置了期望城市（最多3个）时，职位城市不匹配 → 跳过
6. 薪资过滤 — 职位薪资区间与用户期望区间不重叠 → 跳过

对应方案第十三节 + 第一节需求 1/2。
"""
from __future__ import annotations

import re
from typing import Any

from app.models.database import is_company_applied_recently
from app.services.config_service import get_blacklist_companies, get_blacklist_keywords, get_delivery_params
from app.utils.logger import get_logger

logger = get_logger(__name__)


def parse_salary_k(salary_str: str) -> tuple[int | None, int | None]:
    """解析 Boss 薪资字符串为 (min_k, max_k)

    支持:
        "15-25K"       -> (15, 25)
        "15-25K·14薪"  -> (15, 25)
        "20-40K"       -> (20, 40)
        "面议"         -> (None, None)  无法解析时不参与过滤
    """
    if not salary_str:
        return None, None
    m = re.search(r'(\d+)\s*-\s*(\d+)\s*[Kk]', str(salary_str))
    if m:
        return int(m.group(1)), int(m.group(2))
    return None, None


class JobFilter:
    """职位筛选器"""

    def __init__(self) -> None:
        self.companies = [c.lower() for c in get_blacklist_companies()]
        self.keywords = [k.lower() for k in get_blacklist_keywords()]
        params = get_delivery_params()
        self.dedup_days = int(params.get("dedup_days", 3))
        # 薪资区间（K），0/999 表示不限
        self.salary_min: int = int(params.get("salary_min", 0))
        self.salary_max: int = int(params.get("salary_max", 999))
        # 猎头/代招职位投递开关（默认投递；关闭后对应职位直接跳过）
        self.include_headhunter: bool = bool(params.get("include_headhunter", True))
        self.include_agent: bool = bool(params.get("include_agent", True))
        # 期望地区（最多3项）：每项 [省, 市] 或 [省, 市, 区]；空 = 不限。
        # 兼容旧格式 preferred_cities（纯市名数组）→ [ [市] ]
        self.preferred_locations: list[list[str]] = [
            [str(x).strip() for x in loc if str(x).strip()]
            for loc in (params.get("preferred_locations") or [])
            if isinstance(loc, (list, tuple)) and loc
        ] or [
            [str(c).strip()] for c in (params.get("preferred_cities") or [])
            if str(c).strip()
        ]

    # ----------------- 黑名单 -----------------

    def is_blacklisted(self, company_name: str) -> tuple[bool, str | None]:
        """公司是否命中黑名单

        Returns:
            (is_hit, matched_keyword) — matched_keyword 命中的具体词
        """
        if not company_name:
            return False, None
        name_lower = company_name.lower()

        # 1. 公司名精确子串匹配
        for c in self.companies:
            if c and c in name_lower:
                return True, c

        # 2. 关键词模糊匹配（外包/驻场/人力/派遣等）
        for k in self.keywords:
            if k and k in name_lower:
                return True, k

        return False, None

    # ----------------- 去重 -----------------

    def is_duplicate(self, company_name: str) -> bool:
        """公司是否在 dedup_days 内已投递过"""
        if not company_name:
            return False
        return is_company_applied_recently(company_name, days=self.dedup_days)

    # ----------------- 招聘方类型 / 城市 -----------------

    @staticmethod
    def parse_location(city_str: str) -> tuple[str, str]:
        """解析职位卡片位置串："深圳·南山区" → ("深圳", "南山区")；无区返回 ("深圳", "") """
        if not city_str:
            return "", ""
        parts = [p.strip() for p in str(city_str).split("·") if p.strip()]
        city = parts[0] if parts else ""
        district = parts[1] if len(parts) > 1 else ""
        return city, district

    def _match_location(self, city_str: str) -> bool:
        """职位位置是否命中期望地区（preferred_locations 已配置时才调用）

        匹配规则（省市区级联，参考快递/淘宝地址选择）：
        - 用户选到市 [省, 市]   → 职位市名匹配即命中（任意区）
        - 用户选到区 [省, 市, 区] → 职位市+区都匹配才命中；
          职位只识别到市（VLM 漏识别区）时按市匹配放行（不误杀）
        - 市名比较去掉"市"后缀（"深圳市" vs 卡片"深圳"）

        VLM 输出格式不稳定（实测同一晚出现三种）：
        "广州·海珠区" / "广州海珠区"（无·）/ "广州·天河区·石碑"（带商圈），
        因此不做"按·切分取市"的结构化解析，改为「市名前缀匹配」：
        职位串以期望市名开头（如"广州海珠区"以"广州"开头）即市命中，
        剩余部分视为区信息再匹配区（子串包含，容忍商圈后缀）。
        """
        loc = str(city_str or "").strip()
        if not loc:
            return True  # 识别不到城市 → 放行（不误杀）
        for path in self.preferred_locations:
            # 兼容旧格式 [市]（单元素）与新格式 [省, 市, (区)]；
            # 直辖市数据源为 [北京市, 市辖区, 朝阳区]：市级取省名，区取第三级
            if len(path) >= 2:
                if path[1] in ("市辖区", "县", "直辖市"):
                    sel_city = path[0]
                    sel_district = path[2] if len(path) >= 3 else ""
                else:
                    sel_city = path[1]
                    sel_district = path[2] if len(path) >= 3 else ""
            else:
                sel_city = path[0]
                sel_district = ""
            # 市级前缀匹配（去"市"后缀）："广州海珠区"/"广州·海珠区" 均以 "广州" 开头
            city_n = sel_city.rstrip("市")
            if not city_n or not loc.startswith(city_n):
                continue
            # 市命中，剩余为区信息（去掉分隔符·和"市"）："·海珠区"→"海珠区"
            rest = loc[len(city_n):].lstrip("·市")
            # 选到市即命中
            if not sel_district:
                return True
            # 选到区：职位只识别到市时按市匹配放行（不误杀）
            if not rest:
                return True
            # 区名匹配（子串包含，容忍商圈后缀："天河区·东圃" 含 "天河"）
            district_n = sel_district.rstrip("市区县")
            if district_n and district_n in rest:
                return True
            # 同市不同区：继续看其他路径（如同时选了南山区+福田区）
        return False

    # ----------------- 综合过滤 -----------------

    def check(self, job: dict) -> dict[str, Any]:
        """综合检查单个职位是否应该跳过

        Returns:
            {
              "should_skip": bool,
              "skip_reason": str | None,  # blacklist / duplicate / headhunter / agent / city / salary_high / salary_low / None
              "matched_keyword": str | None,
            }
        """
        company = job.get("company", "")

        hit, matched = self.is_blacklisted(company)
        if hit:
            return {
                "should_skip": True,
                "skip_reason": "blacklist",
                "matched_keyword": matched,
            }

        if self.is_duplicate(company):
            return {
                "should_skip": True,
                "skip_reason": "duplicate",
                "matched_keyword": None,
            }

        # 猎头/代招过滤（用户选择不投时跳过；VLM 识别不到类型时按 direct 放行，不误杀）
        recruiter_type = str(job.get("recruiter_type") or "direct").strip().lower()
        if recruiter_type == "headhunter" and not self.include_headhunter:
            logger.info("[filter] 猎头过滤: %s/%s 为猎头职位，用户关闭投递猎头", company, job.get("title", ""))
            return {
                "should_skip": True,
                "skip_reason": "headhunter",
                "matched_keyword": None,
            }
        if recruiter_type == "agent" and not self.include_agent:
            logger.info("[filter] 代招过滤: %s/%s 为代招职位，用户关闭投递代招", company, job.get("title", ""))
            return {
                "should_skip": True,
                "skip_reason": "agent",
                "matched_keyword": None,
            }

        # 城市过滤：用户配置了期望地区（省/市/区级联）时，职位位置不匹配 → 跳过；
        # 职位城市缺失（识别失败）时在 _match_location 内放行，避免 VLM 漏识别误杀
        if self.preferred_locations:
            job_city, _ = self.parse_location(job.get("city", ""))
            if not self._match_location(job.get("city", "")):
                logger.info(
                    "[filter] 城市过滤: %s/%s 位置「%s」不在期望地区 %s",
                    company, job.get("title", ""), job_city, self.preferred_locations,
                )
                return {
                    "should_skip": True,
                    "skip_reason": "city",
                    "matched_keyword": job_city,
                }

        # 薪资过滤：仅在用户设置了薪资限制时触发（0/999 为默认值，表示"未输入"）
        # - salary_min>0 时判断下限：职位最高 < 用户最低 → salary_low
        # - salary_max<999 时判断上限：职位最低 > 用户最高 → salary_high
        if self.salary_min > 0 or self.salary_max < 999:
            job_min, job_max = parse_salary_k(job.get("salary", ""))
            if job_min is not None and job_max is not None:
                if self.salary_max < 999 and self.salary_max < job_min:
                    logger.info(
                        "[filter] 薪资过滤-太高: %s 职位%s-%sK > 用户上限%sK",
                        company, job_min, job_max, self.salary_max,
                    )
                    return {
                        "should_skip": True,
                        "skip_reason": "salary_high",
                        "matched_keyword": None,
                    }
                if self.salary_min > 0 and self.salary_min > job_max:
                    logger.info(
                        "[filter] 薪资过滤-太低: %s 职位%s-%sK < 用户下限%sK",
                        company, job_min, job_max, self.salary_min,
                    )
                    return {
                        "should_skip": True,
                        "skip_reason": "salary_low",
                        "matched_keyword": None,
                    }

        return {"should_skip": False, "skip_reason": None, "matched_keyword": None}


# ----------------- 全局工厂 -----------------


_default_filter: JobFilter | None = None


def get_default_filter() -> JobFilter:
    """全局单例"""
    global _default_filter
    if _default_filter is None:
        _default_filter = JobFilter()
    return _default_filter


def reset_default_filter() -> None:
    """配置变更后重置"""
    global _default_filter
    _default_filter = None
