# -*- coding: utf-8 -*-
"""猎头/代招/城市过滤测试（省市区级联匹配）"""
import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from unittest.mock import patch


def make_filter(params: dict):
    """构造 JobFilter（patch 配置读取与去重查询）"""
    with patch("app.core.filter.get_blacklist_companies", return_value=[]), \
         patch("app.core.filter.get_blacklist_keywords", return_value=[]), \
         patch("app.core.filter.get_delivery_params", return_value=params), \
         patch("app.core.filter.is_company_applied_recently", return_value=False):
        import app.core.filter as f
        flt = f.JobFilter()
    return flt, f


def run():
    # ---- 1. parse_location ----
    _, f = make_filter({})
    assert f.JobFilter.parse_location("深圳·南山区") == ("深圳", "南山区"), "市+区解析"
    assert f.JobFilter.parse_location("深圳") == ("深圳", ""), "纯市名解析"
    assert f.JobFilter.parse_location("") == ("", ""), "空串"
    print("  PASS  1 parse_location: 深圳·南山区 → (深圳, 南山区)")

    # ---- 2. 猎头过滤 ----
    flt, _ = make_filter({"include_headhunter": False})
    r = flt.check({"company": "A公司", "title": "算法", "recruiter_type": "headhunter"})
    assert r["should_skip"] and r["skip_reason"] == "headhunter", f"关闭猎头时应跳过: {r}"
    flt2, _ = make_filter({"include_headhunter": True})
    r = flt2.check({"company": "A公司", "title": "算法", "recruiter_type": "headhunter"})
    assert not r["should_skip"], f"开启猎头时不应跳过: {r}"
    print("  PASS  2 猎头过滤: 关闭时跳过 headhunter，开启时放行")

    # ---- 3. 代招过滤 ----
    flt, _ = make_filter({"include_agent": False})
    r = flt.check({"company": "B公司", "title": "算法", "recruiter_type": "agent"})
    assert r["should_skip"] and r["skip_reason"] == "agent", f"关闭代招时应跳过: {r}"
    r = flt.check({"company": "B公司", "title": "算法", "recruiter_type": "direct"})
    assert not r["should_skip"], f"直招职位不受代招开关影响: {r}"
    print("  PASS  3 代招过滤: 关闭时跳过 agent，direct 不受影响")

    # ---- 4. 缺省 recruiter_type 按 direct 放行（不误杀）----
    flt, _ = make_filter({"include_headhunter": False, "include_agent": False})
    r = flt.check({"company": "C公司", "title": "算法"})
    assert not r["should_skip"], f"缺省类型应放行: {r}"
    print("  PASS  4 缺省 recruiter_type → direct 放行（VLM 漏识别不误杀）")

    # ---- 5. 城市过滤：选到市 [省, 市] ----
    flt, _ = make_filter({"preferred_locations": [["广东省", "深圳市"], ["广东省", "广州市"]]})
    r = flt.check({"company": "D公司", "title": "算法", "city": "上海·浦东新区"})
    assert r["should_skip"] and r["skip_reason"] == "city", f"城市不匹配应跳过: {r}"
    r = flt.check({"company": "D公司", "title": "算法", "city": "深圳·南山区"})
    assert not r["should_skip"], f"选到市时该市任意区都应命中: {r}"
    r = flt.check({"company": "D公司", "title": "算法", "city": "广州·天河区"})
    assert not r["should_skip"], f"第二个市也应命中: {r}"
    r = flt.check({"company": "D公司", "title": "算法", "city": ""})
    assert not r["should_skip"], f"识别失败应放行: {r}"
    print("  PASS  5 选到市: 该市任意区命中/其他市跳过/识别失败放行")

    # ---- 6. 城市过滤：选到区 [省, 市, 区] ----
    flt, _ = make_filter({"preferred_locations": [["广东省", "深圳市", "南山区"]]})
    r = flt.check({"company": "E公司", "title": "算法", "city": "深圳·福田区"})
    assert r["should_skip"] and r["skip_reason"] == "city", f"同市不同区应跳过: {r}"
    r = flt.check({"company": "E公司", "title": "算法", "city": "深圳·南山区"})
    assert not r["should_skip"], f"市+区都匹配应命中: {r}"
    r = flt.check({"company": "E公司", "title": "算法", "city": "深圳"})
    assert not r["should_skip"], f"选到区但职位只识别到市应放行(不误杀): {r}"
    r = flt.check({"company": "E公司", "title": "算法", "city": "上海·南山区"})
    assert r["should_skip"], f"不同市应跳过: {r}"
    print("  PASS  6 选到区: 市区都匹配命中/同市异区跳过/只识别到市放行")

    # ---- 7. 同市多区 ----
    flt, _ = make_filter({"preferred_locations": [
        ["广东省", "深圳市", "南山区"], ["广东省", "深圳市", "福田区"],
    ]})
    r = flt.check({"company": "F公司", "title": "算法", "city": "深圳·福田区"})
    assert not r["should_skip"], f"同市第二个区应命中: {r}"
    r = flt.check({"company": "F公司", "title": "算法", "city": "深圳·罗湖区"})
    assert r["should_skip"], f"同市未选区应跳过: {r}"
    print("  PASS  7 同市多区: 任一选中区命中，未选区跳过")

    # ---- 8. 直辖市（数据源结构 [北京市, 市辖区, 朝阳区]）----
    flt, _ = make_filter({"preferred_locations": [["北京市", "市辖区", "朝阳区"]]})
    r = flt.check({"company": "G公司", "title": "算法", "city": "北京·朝阳区"})
    assert not r["should_skip"], f"直辖市区路径应命中: {r}"
    r = flt.check({"company": "G公司", "title": "算法", "city": "北京·海淀区"})
    assert r["should_skip"], f"直辖市其他区应跳过: {r}"
    flt, _ = make_filter({"preferred_locations": [["北京市", "市辖区"]]})
    r = flt.check({"company": "G公司", "title": "算法", "city": "北京·海淀区"})
    assert not r["should_skip"], f"直辖市选到市级（市辖区）任意区应命中: {r}"
    print("  PASS  8 直辖市: [北京,市辖区,朝阳区] 命中、[北京,市辖区] 全市命中")

    # ---- 9. 旧格式 preferred_cities 兼容 ----
    flt, _ = make_filter({"preferred_cities": ["深圳", "广州"]})
    r = flt.check({"company": "H公司", "title": "算法", "city": "深圳·南山区"})
    assert not r["should_skip"], f"旧格式市名应命中: {r}"
    r = flt.check({"company": "H公司", "title": "算法", "city": "上海·浦东新区"})
    assert r["should_skip"], f"旧格式其他市应跳过: {r}"
    print("  PASS  9 旧格式 preferred_cities 兼容: 市名匹配生效")

    # ---- 10. 未配置不过滤 ----
    flt, _ = make_filter({})
    r = flt.check({"company": "I公司", "title": "算法", "city": "上海·浦东新区"})
    assert not r["should_skip"], f"未配置城市时不过滤: {r}"
    print("  PASS  10 未配置: 不参与过滤")

    # ---- 11. 薪资过滤回归 ----
    flt, _ = make_filter({"salary_min": 20})
    r = flt.check({"company": "J公司", "title": "算法", "salary": "10-15K", "city": "深圳"})
    assert r["should_skip"] and r["skip_reason"] == "salary_low", f"薪资过滤回归: {r}"
    print("  PASS  11 回归: 薪资过滤不受新逻辑影响")

    # ---- 12. VLM 无「·」分隔符格式（2026-08-27 实际误杀 bug 的回归）----
    # VLM 同一晚输出三种格式："广州·海珠区" / "广州海珠区" / "广州·天河区·石碑"，
    # 旧逻辑按·切分取市，无·时整串当市名 → "广州海珠区" != "广州" → 误杀
    flt, _ = make_filter({"preferred_locations": [["广东省", "广州市"]]})
    for loc in ("广州海珠区", "广州·海珠区", "广州·增城区", "广州白云区石井",
                "广州·天河区·石碑", "广州市"):
        r = flt.check({"company": "K公司", "title": "算法", "city": loc})
        assert not r["should_skip"], f"「{loc}」应命中[广东省,广州市]: {r}"
    for loc in ("深圳·南山区", "深圳南山区", "杭州西湖区·西溪", "杭州"):
        r = flt.check({"company": "K公司", "title": "算法", "city": loc})
        assert r["should_skip"] and r["skip_reason"] == "city", f"「{loc}」应跳过: {r}"
    print("  PASS  12 无·格式: 广州海珠区/白云区石井等前缀匹配全命中，异市全跳过")

    # ---- 13. 无·格式 + 选到区 ----
    flt, _ = make_filter({"preferred_locations": [["广东省", "广州市", "天河区"]]})
    r = flt.check({"company": "L公司", "title": "算法", "city": "广州天河区·东圃"})
    assert not r["should_skip"], f"无·格式市+区应命中: {r}"
    r = flt.check({"company": "L公司", "title": "算法", "city": "广州海珠区"})
    assert r["should_skip"] and r["skip_reason"] == "city", f"同市异区应跳过: {r}"
    print("  PASS  13 无·格式选区: 广州天河区命中、广州海珠区跳过")

    print("ALL TESTS PASSED")


if __name__ == "__main__":
    run()
