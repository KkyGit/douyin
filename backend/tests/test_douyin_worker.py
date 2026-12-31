# -*- coding: utf-8 -*-
"""抖音私信 Worker 状态机测试（无 GUI 依赖）

用 fake VLM / Browser / Action 驱动状态机，验证：
- feed→comments→profile→dm 的状态分发与点击链路
- 去重（已私信用户跳过）
- 每日上限停止
- dry_run 走同一流程但不写数据库
- status() 字段结构与前端兼容
"""
import sys
import tempfile
from pathlib import Path
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app.core.douyin_worker as dw
from app.core.douyin_worker import DouyinWorker


def _draw_dm_panel_signature(draw):
    """真实私信聊天面板的组合特征：左上角返回箭头 + 右上角标题栏 X（3024x1898）"""
    draw.line((222, 42, 206, 56), fill=(150, 150, 150), width=4)
    draw.line((206, 56, 222, 70), fill=(150, 150, 150), width=4)
    draw.line((2940, 156, 2960, 176), fill=(150, 150, 150), width=4)
    draw.line((2940, 176, 2960, 156), fill=(150, 150, 150), width=4)


@pytest.fixture(autouse=True)
def _no_real_db(monkeypatch):
    """默认隔离数据库写入；需要断言 DB 调用的用例覆盖即可"""
    monkeypatch.setattr(dw, "record_douyin_click", lambda *a, **k: 1)
    monkeypatch.setattr(dw, "update_douyin_click_result", lambda *a, **k: None)
    monkeypatch.setattr(dw, "record_douyin_message", lambda *a, **k: 1)
    monkeypatch.setattr(dw, "is_douyin_user_messaged_recently", lambda name, days, *a, **k: False)
    monkeypatch.setattr(dw, "get_douyin_today_count", lambda *a, **k: 0)


def make_worker(dry_run=False, state_seq=None, sent=None, today_count=0,
                disable_profile_filter=True):
    """构造 DouyinWorker + 注入 fakes"""
    vlm = MagicMock()
    vlm.mode = "ollama"
    browser = MagicMock()
    browser.find_douyin_window.return_value = 1
    browser.bring_douyin_to_front.return_value = True
    browser.take_douyin_screenshot.return_value = "/tmp/dy.png"
    browser.get_douyin_window_rect.return_value = (0, 0, 1000, 800)
    browser.douyin_screenshot_to_screen.side_effect = lambda x, y: (x, y)

    # 状态序列：每次 detect 调用返回一个状态
    if state_seq is None:
        state_seq = ["feed", "comments", "profile", "dm", "comments"]
    states = list(state_seq)
    vlm.detect_douyin_state.side_effect = lambda shot: {"state": states.pop(0) if states else "comments", "username": "koi"}
    vlm.find_douyin_element.side_effect = [
        {"found": True, "center": [900, 300]},   # 评论图标
        {"found": True, "center": [950, 200]},   # 私信按钮
        {"found": True, "center": [950, 700]},   # 输入框
        {"found": True, "center": [980, 700]},   # 发送按钮
    ]
    vlm.recognize_douyin_comments.return_value = {
        "comments": [
            {"username": "koi", "avatar_center": [880, 150]},
            {"username": "alice", "avatar_center": [880, 300]},
        ]
    }

    w = DouyinWorker(vlm=vlm, browser=browser, dry_run=dry_run, max_iterations=10, message="你好")
    # 旧测试验证的是单视频状态机；自动切视频和意向筛选由专项测试显式开启
    w.users_per_video = 0
    w._stats["users_per_video"] = 0
    w.intent_keywords = []
    w.exclude_intent_keywords = []
    # 旧状态机用例从当前视频流开始；默认搜索关键词由专项测试验证
    w.search_keyword = ""
    # 周期节奏测试会真实等待 30~40s，其余状态机用例默认关闭；专项测试显式开启
    w.cycle_enabled = False
    # 旧状态机用例不启用主页身份筛选；专项测试显式打开对应开关
    if disable_profile_filter:
        for key in list(w.profile_filter):
            if key.endswith("_enabled"):
                w.profile_filter[key] = False
    w.action = MagicMock()
    w.action.stats.return_value = {"click_count": 0}
    w.action.type_chinese.return_value = True
    w.action.click.return_value = True
    # GUI-free: 不真正裁剪图片，返回占位路径 + 零偏移
    w._crop = lambda shot, ratio: ("/tmp/region.png", 0, 0)

    _sent = sent if sent is not None else set()
    w.config["wait"] = {k: 0 for k in w.config["wait"]}
    w.wait = w.config["wait"]
    return w, vlm, browser, _sent


def test_state_dispatch_feed_to_dm(monkeypatch):
    """feed→comments→profile→dm 各状态触发正确点击与输入"""
    w, vlm, browser, sent = make_worker(
        state_seq=["feed", "comments", "profile", "dm"]
    )
    clicks = []
    messages = []
    results = []
    monkeypatch.setattr(
        dw, "record_douyin_click",
        lambda *a, **k: clicks.append(a) or len(clicks),
    )
    monkeypatch.setattr(
        dw, "record_douyin_message",
        lambda *a, **k: messages.append((a, k)) or 1,
    )
    monkeypatch.setattr(
        dw, "update_douyin_click_result",
        lambda *a, **k: results.append((a, k)),
    )

    w._run()

    assert w._stats["sent_count"] == 1
    assert w._stats["clicked_count"] >= 1
    assert w._stats["unique_users"] >= 1
    assert "koi" in [d["username"] for d in w._decisions]
    assert w._decisions[-1]["status"] == "sent"
    # 至少点击了：评论图标、头像、私信按钮、输入框、发送按钮
    assert w.action.click.call_count >= 5
    assert w.action.type_chinese.call_args[0][0] == "你好"
    # 头像点击有落库，发送记录关联该事件并标记 sent
    assert clicks and clicks[0][0] == "koi"
    assert messages and messages[0][1]["click_event_id"] == 1
    assert messages[0][1]["panel_username"] is not None
    assert messages[0][1]["normalized_username"] == "koi"
    assert any(call[0][1] == "sent" for call in results)


def test_dedup_skips_recent_user(monkeypatch):
    """数据库命中的去重用户跳过，不发送"""
    w, vlm, browser, sent = make_worker(
        state_seq=["comments", "comments"]
    )
    monkeypatch.setattr(dw, "is_douyin_user_messaged_recently", lambda name, days, *a, **k: name == "koi")
    clicks = []
    results = []
    monkeypatch.setattr(dw, "record_douyin_click", lambda *a, **k: clicks.append(a) or 1)
    monkeypatch.setattr(
        dw, "update_douyin_click_result",
        lambda *a, **k: results.append((a, k)),
    )

    # 只跑一轮 comments 分发
    w._run_real_iteration(1)
    # koi 被去重，alice 可发 → 点的是第二个头像坐标（含 ±3px jitter）
    clicked = [c.args for c in w.action.click.call_args_list]
    assert any(c and abs(c[0] - 880) <= 6 and abs(c[1] - 300) <= 6 for c in clicked), clicked
    # 且没有点到第一个（koi）头像
    assert not any(c and abs(c[0] - 880) <= 6 and abs(c[1] - 150) <= 6 for c in clicked), clicked
    # 重复用户落一条 skipped 事件（不点击、不计入 clicked_count）
    assert any(c[0] == "koi" for c in clicks), clicks
    assert any(r[0][1] == "skipped" and "重复" in (r[1].get("skip_reason") or "")
               for r in results), results
    assert w._stats["duplicate_skipped"] >= 1
    assert w._stats["clicked_count"] == 1


def test_daily_limit_stops_before_loop(monkeypatch):
    """今日已达上限时不进入循环"""
    w, vlm, browser, sent = make_worker()
    monkeypatch.setattr(dw, "get_douyin_today_count", lambda *a, **k: 999)
    w._run()
    assert w._stats["sent_count"] == 0
    assert "上限" in w._current_step


def test_dry_run_no_db_write(monkeypatch):
    """dry_run 不写数据库（点击Event/结果更新/私信记录均不调用）"""
    called = []
    for name in ("record_douyin_click", "update_douyin_click_result", "record_douyin_message"):
        monkeypatch.setattr(
            dw, name,
            lambda *a, _name=name, **k: called.append((_name, a)),
        )
    w, *_ = make_worker(dry_run=True)
    w.max_iterations = 10
    w._run()
    assert called == []
    assert w._stats["sent_count"] > 0
    assert "clicked_count" in w._stats


def test_status_shape_compatible():
    """status() 含前端所需字段"""
    w, *_ = make_worker()
    s = w.status()
    for key in ("state", "dry_run", "stats", "last_decisions", "action_stats",
                "vlm_mode", "stop_requested", "current_plan", "platform"):
        assert key in s, f"missing {key}"
    assert s["platform"] == "douyin"
    for key in (
        "clicked_count", "sent_count", "scanned_count", "duplicate_skipped",
        "mismatch_skipped", "failed_skipped", "no_position_skipped",
        "total_skipped", "unique_users", "total_applied",
    ):
        assert key in s["stats"], f"missing stat: {key}"
    # 决策/计划改为 Douyin 语义，不再出现 company/title
    w._set_plan(["koi"])
    plan = w.status()["current_plan"][0]
    assert {"username", "message", "status", "reason"} <= set(plan)
    assert "company" not in plan and "title" not in plan
    w._add_decision("koi", "applied")
    for d in w.status()["last_decisions"]:
        assert {"username", "message", "status", "reason"} <= set(d)
        assert "company" not in d and "title" not in d


def test_detect_profile_dm_button_from_image():
    """个人主页右上角灰色「私信」按钮走确定性检测（取最右侧候选），不再依赖 VLM 坐标"""
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (3024, 1898), (28, 33, 46))
    draw = ImageDraw.Draw(img)
    # 左侧红色「关注」+ 右侧灰色「私信」
    draw.rounded_rectangle((2522, 316, 2771, 381), radius=33, fill=(234, 68, 90))
    draw.rounded_rectangle((2788, 316, 2963, 381), radius=33, fill=(109, 111, 117))
    td = tempfile.TemporaryDirectory()
    path = Path(td.name) / "profile.png"
    img.save(path)

    w, vlm, _browser, _sent = make_worker()
    assert w._detect_profile_dm_button(str(path)) == (2875, 348)

    # 点击链路使用检测坐标，且不调用 VLM find_douyin_element
    calls_before = vlm.find_douyin_element.call_count
    w._pending_user = "koi"
    w._after_send = False
    w._action_on_profile(str(path), "koi")
    cx, cy = w.action.click.call_args[0][:2]
    assert abs(cx - 2875) <= 6 and abs(cy - 348) <= 6
    assert vlm.find_douyin_element.call_count == calls_before


def test_dm_send_then_close_and_return_comments(monkeypatch):
    """dm 面板：确定性定位输入条/发送按钮 → 发送后不重复发；再关闭面板 → 主页返回箭头回评论区"""
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (3024, 1898), (37, 38, 49))
    draw = ImageDraw.Draw(img)
    # 底部灰色输入条 + 暗红发送按钮
    draw.rounded_rectangle((2345, 1760, 2960, 1848), radius=40, fill=(70, 71, 80))
    draw.ellipse((2883, 1775, 2936, 1828), fill=(119, 70, 83))
    # 面板右上角关闭 X
    draw.line((2940, 156, 2960, 176), fill=(150, 150, 150), width=4)
    draw.line((2940, 176, 2960, 156), fill=(150, 150, 150), width=4)
    # 左上角返回箭头 <
    draw.line((222, 42, 206, 56), fill=(150, 150, 150), width=4)
    draw.line((206, 56, 222, 70), fill=(150, 150, 150), width=4)
    td = tempfile.TemporaryDirectory()
    dm_path = Path(td.name) / "dm.png"
    img.save(dm_path)

    # 关闭私信面板后的个人主页（只有私信按钮 + 返回箭头，没有输入条）
    prof = Image.new("RGB", (3024, 1898), (28, 33, 46))
    pdraw = ImageDraw.Draw(prof)
    pdraw.rounded_rectangle((2522, 316, 2771, 381), radius=33, fill=(234, 68, 90))
    pdraw.rounded_rectangle((2788, 316, 2963, 381), radius=33, fill=(109, 111, 117))
    pdraw.line((222, 42, 206, 56), fill=(150, 150, 150), width=4)
    pdraw.line((206, 56, 222, 70), fill=(150, 150, 150), width=4)
    profile_path = Path(td.name) / "profile.png"
    prof.save(profile_path)

    recorded = []
    monkeypatch.setattr(dw, "is_douyin_user_messaged_recently", lambda name, days, *a, **k: False)
    monkeypatch.setattr(dw, "record_douyin_message", lambda *a, **k: recorded.append(a) or 1)

    w, vlm, browser, _sent = make_worker(state_seq=["dm", "dm", "profile"])
    browser.take_douyin_screenshot.side_effect = [
        str(dm_path), str(dm_path), str(dm_path), str(profile_path),
    ]
    w._pending_user = "koi"

    # 第 1 轮：dm 且未发送 → 点输入条 + 发送按钮，不调用 VLM
    w._run_real_iteration(1)
    assert w._after_send is True
    assert len(recorded) == 1 and recorded[0][0] == "koi"
    assert vlm.find_douyin_element.call_count == 0
    clicks = [c.args[:2] for c in w.action.click.call_args_list]
    assert any(abs(x - 2482) <= 6 and abs(y - 1801) <= 6 for x, y in clicks), clicks  # 输入条
    assert any(abs(x - 2909) <= 6 and abs(y - 1801) <= 6 for x, y in clicks), clicks  # 发送按钮

    # 第 2 轮：dm 且已发送 → 只关闭面板，不重复发送
    clicks_before = w.action.click.call_count
    w._run_real_iteration(2)
    assert len(recorded) == 1
    new_clicks = [c.args[:2] for c in w.action.click.call_args_list[clicks_before:]]
    assert any(abs(x - 2950) <= 6 and abs(y - 167) <= 6 for x, y in new_clicks), new_clicks  # 关闭 X
    assert w._after_send is True

    # 第 3 轮：profile 且已发送 → 点返回箭头回评论区并清理状态
    clicks_before = w.action.click.call_count
    w._run_real_iteration(3)
    new_clicks = [c.args[:2] for c in w.action.click.call_args_list[clicks_before:]]
    assert any(abs(x - 215) <= 6 and abs(y - 55) <= 6 for x, y in new_clicks), new_clicks  # 返回箭头
    assert w._after_send is False and w._pending_user == ""
    assert vlm.find_douyin_element.call_count == 0


def test_dm_inbox_opens_first_conversation(monkeypatch):
    """新会话点私信后打开「消息」列表：点第一行会话；VLM 误判 other 时也按 dm 兜底处理"""
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (3024, 1898), (37, 38, 49))
    draw = ImageDraw.Draw(img)
    # 面板上方灰色「搜索」条
    draw.rounded_rectangle((2346, 244, 2884, 306), radius=30, fill=(70, 71, 80))
    td = tempfile.TemporaryDirectory()
    path = Path(td.name) / "inbox.png"
    img.save(path)

    w, vlm, browser, _sent = make_worker(state_seq=["dm", "other"])
    browser.take_douyin_screenshot.return_value = str(path)
    w._pending_user = "ming"
    monkeypatch.setattr(dw, "record_douyin_message", lambda *a, **k: 1)

    # 第 1 轮：dm 但无输入条 → 消息列表 → 点第一行会话（不写发送记录）
    w._run_real_iteration(1)
    clicks = [c.args[:2] for c in w.action.click.call_args_list]
    assert any(abs(x - 2615) <= 6 and abs(y - 400) <= 6 for x, y in clicks), clicks
    assert w._stats["sent_count"] == 0

    # 第 2 轮：VLM 误判 other → 确定性检测到消息列表 → 仍点第一行会话，而不是按 Esc
    clicks_before = w.action.click.call_count
    w._run_real_iteration(2)
    new_clicks = [c.args[:2] for c in w.action.click.call_args_list[clicks_before:]]
    assert any(abs(x - 2615) <= 6 and abs(y - 400) <= 6 for x, y in new_clicks), new_clicks
    w.action.press_key.assert_not_called()
    assert vlm.find_douyin_element.call_count == 0


def test_pixel_classifier_states_and_skip_vlm(monkeypatch):
    """像素状态分类：comments/profile/dm/dm_inbox 直接命中，跳过 VLM 状态识别；视频画面回退 VLM"""
    from PIL import Image, ImageDraw

    td = tempfile.TemporaryDirectory()

    # 评论区：暗色右侧面板 + 「评论」tab 红色下划线 + 头像列
    comments = Image.new("RGB", (3024, 1898), (28, 28, 40))
    draw = ImageDraw.Draw(comments)
    draw.rectangle((2186, 206, 2243, 208), fill=(254, 44, 85))
    for cy in (396, 691, 983):
        draw.ellipse((2195, cy - 43, 2281, cy + 43), fill=(120, 120, 120))
    c_path = Path(td.name) / "comments.png"
    comments.save(c_path)

    # 个人主页：右上灰色私信按钮 + 左上返回箭头
    profile = Image.new("RGB", (3024, 1898), (28, 33, 46))
    pdraw = ImageDraw.Draw(profile)
    pdraw.rounded_rectangle((2522, 316, 2771, 381), radius=33, fill=(234, 68, 90))
    pdraw.rounded_rectangle((2788, 316, 2963, 381), radius=33, fill=(109, 111, 117))
    pdraw.line((222, 42, 206, 56), fill=(150, 150, 150), width=4)
    pdraw.line((206, 56, 222, 70), fill=(150, 150, 150), width=4)
    p_path = Path(td.name) / "profile.png"
    profile.save(p_path)

    # 私信聊天面板：底部灰色输入条 + 红色发送按钮
    dm = Image.new("RGB", (3024, 1898), (37, 38, 49))
    ddraw = ImageDraw.Draw(dm)
    ddraw.rounded_rectangle((2345, 1760, 2960, 1848), radius=40, fill=(70, 71, 80))
    ddraw.ellipse((2883, 1775, 2936, 1828), fill=(119, 70, 83))
    _draw_dm_panel_signature(ddraw)
    dm_path = Path(td.name) / "dm.png"
    dm.save(dm_path)

    # 消息列表：上方灰色搜索条
    inbox = Image.new("RGB", (3024, 1898), (37, 38, 49))
    idraw = ImageDraw.Draw(inbox)
    idraw.rounded_rectangle((2346, 244, 2884, 306), radius=30, fill=(70, 71, 80))
    i_path = Path(td.name) / "inbox.png"
    inbox.save(i_path)

    # 视频流画面（右侧亮色视频，无暗面板/无红线）→ 未命中，交回 VLM
    feed = Image.new("RGB", (3024, 1898), (150, 170, 200))
    f_path = Path(td.name) / "feed.png"
    feed.save(f_path)

    w, vlm, browser, _sent = make_worker(state_seq=["feed", "comments"])
    # 本用例用真实裁剪图验证头像列像素检测（VLM 返回 0~1000 归一化坐标）
    w._crop = lambda shot, ratio: DouyinWorker._crop(w, shot, ratio)
    vlm.recognize_douyin_comments.return_value = {
        "comments": [
            {"username": "clipped", "avatar_center": [130, 80]},  # 顶部被裁掉、头像列检测不到 → 应跳过
            {"username": "koi", "avatar_center": [130, 209]},     # ≈ y=396
            {"username": "alice", "avatar_center": [130, 364]},   # ≈ y=691
        ]
    }
    assert w._classify_pixel_state(str(c_path)) == "comments"
    assert w._classify_pixel_state(str(p_path)) == "profile"
    assert w._classify_pixel_state(str(dm_path)) == "dm"
    assert w._classify_pixel_state(str(i_path)) == "dm_inbox"
    assert w._classify_pixel_state(str(f_path)) is None
    assert w._classify_pixel_state("/tmp/not_exist_dy.png") is None

    # comments 状态用像素分类 → 识别评论用户，但不调用 VLM 状态识别
    monkeypatch.setattr(dw, "is_douyin_user_messaged_recently", lambda name, days, *a, **k: False)
    monkeypatch.setattr(dw, "record_douyin_message", lambda *a, **k: 1)
    browser.take_douyin_screenshot.return_value = str(c_path)
    w._run_real_iteration(1)
    assert vlm.detect_douyin_state.call_count == 0
    assert vlm.recognize_douyin_comments.call_count >= 1
    clicks = [c.args[:2] for c in w.action.click.call_args_list]
    assert any(abs(x - 2240) <= 8 and abs(y - 396) <= 8 for x, y in clicks), clicks
    assert w._pending_user == "koi"

    # 视频流画面像素未命中 → 回退 VLM
    browser.take_douyin_screenshot.return_value = str(f_path)
    w._run_real_iteration(2)
    assert vlm.detect_douyin_state.call_count == 1


def test_dm_send_aborts_when_recipient_mismatch(monkeypatch):
    """发送前面板昵称与目标不一致时放弃发送、不写库、不输入消息"""
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (3024, 1898), (37, 38, 49))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle((2345, 1760, 2960, 1848), radius=40, fill=(70, 71, 80))
    draw.ellipse((2883, 1775, 2936, 1828), fill=(119, 70, 83))
    _draw_dm_panel_signature(draw)
    td = tempfile.TemporaryDirectory()
    path = Path(td.name) / "dm.png"
    img.save(path)

    recorded = []
    results = []
    monkeypatch.setattr(dw, "record_douyin_message", lambda *a, **k: recorded.append(a) or 1)
    monkeypatch.setattr(
        dw, "update_douyin_click_result",
        lambda *a, **k: results.append((a, k)),
    )

    w, vlm, browser, _sent = make_worker(state_seq=["dm"])
    browser.take_douyin_screenshot.return_value = str(path)
    w._pending_user = "target_user"
    w._from_inbox = True  # 只有从消息列表点进来的会话才校验
    w._current_click_event_id = 77  # 模拟本轮点击过头像
    # 面板实际是「另一个人」：校验必须拦截
    verify_calls = []
    def fake_detect(shot):
        verify_calls.append(shot)
        return {"state": "dm", "username": "另一个人"}
    vlm.detect_douyin_state.side_effect = fake_detect

    w._run_real_iteration(1)

    assert recorded == []
    w.action.type_chinese.assert_not_called()
    assert verify_calls, "发送前应读一次面板昵称校验"
    assert w._stats["failed_skipped"] >= 1
    assert w._stats["mismatch_skipped"] >= 1
    assert any("会话对象不匹配" in (d.get("reason") or "") for d in w._decisions), w._decisions
    assert any(call[0] == (77, "failed") for call in results), results
    # 目标用户进入去重集合，避免本轮反复点进错误会话
    from app.models.database import normalize_douyin_username
    assert normalize_douyin_username("target_user") in w._processed_users


def test_dm_send_proceeds_when_recipient_matches_or_unknown(monkeypatch):
    """消息列表路径：截断/未读到放行，明确读到不同昵称才拦截"""
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (3024, 1898), (37, 38, 49))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle((2345, 1760, 2960, 1848), radius=40, fill=(70, 71, 80))
    draw.ellipse((2883, 1775, 2936, 1828), fill=(119, 70, 83))
    _draw_dm_panel_signature(draw)
    td = tempfile.TemporaryDirectory()
    path = Path(td.name) / "dm.png"
    img.save(path)

    cases = (
        ("ming", {"state": "dm", "username": "ming.🐰"}, True),   # 归一化后一致
        ("zuohaozi198711", {"state": "dm", "username": "zuohaoziji198711"}, True),  # OCR 噪音变体 → 模糊匹配放行
        ("ming", {"state": "dm", "username": ""}, True),          # 会话行已按昵称定位 → 放行
        ("ming", {"state": "dm", "error": "timeout"}, True),      # 识别超时 → 放行
        ("ming", {"state": "dm", "username": "别人"}, False),     # 明确不同昵称 → 拦截
    )
    for target, result, should_send in cases:
        monkeypatch.setattr(dw, "record_douyin_message", lambda *a, **k: 1)
        w, vlm, browser, _sent = make_worker(state_seq=["dm"])
        browser.take_douyin_screenshot.return_value = str(path)
        w._pending_user = target
        w._from_inbox = True
        vlm.detect_douyin_state.side_effect = lambda shot, r=result: dict(r)
        w._run_real_iteration(1)
        assert w._after_send is True, f"应结束本轮: target={target}, panel={result}"
        if should_send:
            w.action.type_chinese.assert_called_once()
        else:
            assert w.action.type_chinese.call_count == 0
            assert w._stats["mismatch_skipped"] == 1


def test_username_variants_dedup(monkeypatch):
    """VLM 对同一用户返回不同变体（ming.🐰 / ming 🐰 / ming🐰）时，去重仍应命中并跳过"""
    from app.models.database import normalize_douyin_username

    assert normalize_douyin_username("ming.🐰") == "ming"
    assert normalize_douyin_username("ming 🐰") == "ming"
    assert normalize_douyin_username("ming🐰") == "ming"
    assert normalize_douyin_username("奶片爱吃奶片") == "奶片爱吃奶片"
    assert normalize_douyin_username("") == ""

    w, vlm, _browser, _sent = make_worker(state_seq=["comments", "comments"])
    monkeypatch.setattr(dw, "record_douyin_message", lambda *a, **k: 1)
    monkeypatch.setattr(dw, "get_douyin_today_count", lambda *a, **k: 0)

    # 1) 数据库去重：首个候选（变体名）已私信过 → 跳过，点第二个候选头像
    monkeypatch.setattr(
        dw, "is_douyin_user_messaged_recently",
        lambda name, days, *a, **k: normalize_douyin_username(name) == "ming",
    )
    vlm.recognize_douyin_comments.return_value = {
        "comments": [
            {"username": "ming.🐰", "avatar_center": [880, 150]},
            {"username": "alice", "avatar_center": [880, 300]},
        ]
    }
    w._run_real_iteration(1)
    clicked = [c.args for c in w.action.click.call_args_list]
    assert any(c and abs(c[0] - 880) <= 6 and abs(c[1] - 300) <= 6 for c in clicked), clicked
    assert not any(c and abs(c[0] - 880) <= 6 and abs(c[1] - 150) <= 6 for c in clicked), clicked

    # 2) 内存集合去重：已发过 "ming.🐰"，本屏识别到 "ming🐰" 时也应跳过，点 alice
    w._processed_users.clear()
    w._processed_users.add(normalize_douyin_username("ming.🐰"))
    monkeypatch.setattr(dw, "is_douyin_user_messaged_recently", lambda name, days, *a, **k: False)
    vlm.recognize_douyin_comments.return_value = {
        "comments": [
            {"username": "ming🐰", "avatar_center": [880, 150]},
            {"username": "alice", "avatar_center": [880, 300]},
        ]
    }
    w.action.click.reset_mock()
    w._run_real_iteration(2)
    clicked = [c.args for c in w.action.click.call_args_list]
    assert any(c and abs(c[0] - 880) <= 6 and abs(c[1] - 300) <= 6 for c in clicked), clicked
    assert not any(c and abs(c[0] - 880) <= 6 and abs(c[1] - 150) <= 6 for c in clicked), clicked


def test_douyin_usernames_match_fuzzy():
    """昵称模糊匹配：容忍 OCR 噪音变体，同时能区分真正不同的用户"""
    from app.models.database import douyin_usernames_match

    # 同一用户的 OCR 噪音变体 → 匹配
    assert douyin_usernames_match("zuohaozi198711", "zuohaoziji198711") is True
    assert douyin_usernames_match("zuohaoziil198711", "zuohaoziji198711") is True
    assert douyin_usernames_match("zuohaozi ji198711", "zuohaoziji198711") is True
    assert douyin_usernames_match("ming.🐰", "ming🐰") is True
    assert douyin_usernames_match("调味料🎂", "调味料🧂") is True

    # 真正不同的用户 → 不匹配
    assert douyin_usernames_match("无夕梦", "蹲后续（魔女嘉莉") is False
    assert douyin_usernames_match("别来无恙", "无夕梦") is False
    assert douyin_usernames_match("消消痛", "玩摄影的昊先生") is False

    # 空名 → 不匹配（避免空串误命中）
    assert douyin_usernames_match("", "ming") is False


def test_comments_recognition_cache(monkeypatch):
    """返回评论区同屏时命中缓存，跳过 VLM 识别；滚动后缓存失效重新识别"""
    from PIL import Image, ImageDraw

    td = tempfile.TemporaryDirectory()
    img = Image.new("RGB", (3024, 1898), (28, 28, 40))
    draw = ImageDraw.Draw(img)
    draw.rectangle((2186, 206, 2243, 208), fill=(254, 44, 85))
    for cy in (396, 691, 983):
        draw.ellipse((2195, cy - 43, 2281, cy + 43), fill=(120, 120, 120))
    path = Path(td.name) / "comments.png"
    img.save(path)

    w, vlm, browser, _sent = make_worker(state_seq=["comments", "comments"])

    def fake_crop(shot, ratio):
        return DouyinWorker._crop(w, shot, ratio)
    w._crop = fake_crop
    vlm.recognize_douyin_comments.side_effect = [
        {"comments": [
            {"username": "koi", "avatar_center": [130, 209]},
            {"username": "alice", "avatar_center": [130, 364]},
        ]},
        {"comments": [{"username": "should_not_be_used", "avatar_center": [130, 209]}]},
    ]

    w._pending_user = ""
    w._after_send = False
    calls_before = vlm.recognize_douyin_comments.call_count
    w._action_pick_commenter(str(path))
    assert vlm.recognize_douyin_comments.call_count == calls_before + 1
    assert w._pending_user == "koi"

    # 同屏再次识别：命中缓存，不再调用 VLM
    w._pending_user = ""
    w._processed_users.clear()
    w._action_pick_commenter(str(path))
    assert vlm.recognize_douyin_comments.call_count == calls_before + 1, "同屏应跳过 VLM"
    assert w._pending_user == "koi"

    # 滚动后缓存失效：重新调用 VLM
    w._pending_user = ""
    w._processed_users.clear()
    w._comments_cache = None
    w._action_pick_commenter(str(path))
    assert vlm.recognize_douyin_comments.call_count == calls_before + 2, "缓存清除后应重新识别"


def _make_expand_vlm_crop(path: Path) -> None:
    """构造一个头像 + 细横线+灰字候选行，供编号 VLM 兜底单测使用"""
    import numpy as np
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (908, 1674), (28, 30, 40))
    d = ImageDraw.Draw(img)
    d.ellipse((60, 140, 154, 234), fill=(130, 140, 160))
    d.line((196, 480, 250, 480), fill=(110, 110, 110), width=2)
    d.rectangle((260, 468, 360, 494), fill=(140, 140, 140))
    img.save(path)


def test_expand_collapsed_replies_before_scroll(monkeypatch):
    """本屏候选处理完后先点「展开N条回复」，下一轮识别露出的回复用户并点头像"""
    w, vlm, browser, _ = make_worker()
    w._detect_comment_avatars = lambda path: []
    vlm.recognize_douyin_comments.side_effect = [
        {"comments": [{"username": "main", "avatar_center": [880, 150]}]},
        {"comments": [
            {"username": "main", "avatar_center": [880, 150]},
            {"username": "reply", "avatar_center": [950, 320], "comment_text": "我也觉得"},
        ]},
    ]
    w._processed_users.add("main")
    vlm.recognize_numbered_expand_link.return_value = {"index": 1}
    crop_file = Path(tempfile.gettempdir()) / "dy_expand_vlm_crop.png"
    _make_expand_vlm_crop(crop_file)
    w._crop_right_panel = lambda shot, key: (str(crop_file), 0, 0)
    clicks, scrolls = [], []
    w._click = lambda x, y, desc: clicks.append((x, y, desc))
    w._scroll_comments = lambda: scrolls.append(1)
    w._verify_state = lambda *a, **k: True

    w._action_pick_commenter("/tmp/dy.png")
    assert clicks == [(310, 480, "展开评论回复")]
    assert scrolls == [], "有折叠回复时不应直接滚走"
    assert w._comments_cache is None
    assert w._pending_user == ""

    w._action_pick_commenter("/tmp/dy.png")
    assert w._pending_user == "reply"
    assert any(c[2] == "点击头像-reply" for c in clicks)
    assert scrolls == []


def test_expand_link_no_change_falls_back_to_scroll(monkeypatch):
    """展开点击后画面未变化时不死循环，回退为滚动"""
    w, vlm, browser, _ = make_worker()
    w._detect_comment_avatars = lambda path: []
    vlm.recognize_douyin_comments.return_value = {
        "comments": [{"username": "main", "avatar_center": [880, 150]}]
    }
    w._processed_users.add("main")
    vlm.recognize_numbered_expand_link.return_value = {"index": 1}
    crop_file = Path(tempfile.gettempdir()) / "dy_expand_vlm_crop.png"
    _make_expand_vlm_crop(crop_file)
    w._crop_right_panel = lambda shot, key: (str(crop_file), 0, 0)
    clicks, scrolls = [], []
    w._click = lambda x, y, desc: clicks.append(desc)
    w._scroll_comments = lambda: scrolls.append(1)
    w._note_no_progress = lambda: None

    w._action_pick_commenter("/tmp/dy.png")
    assert clicks == ["展开评论回复"]
    assert scrolls == []
    w._action_pick_commenter("/tmp/dy.png")
    assert clicks == ["展开评论回复"], "同屏同一链接不应重复点击"
    assert scrolls == [1], "应回退为滚动加载"


def test_dm_inbox_clicks_recognized_target_row(monkeypatch):
    """消息列表先识别目标用户的会话行再点，不盲点第一行旧会话"""
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (3024, 1898), (37, 38, 49))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle((2346, 244, 2884, 306), radius=30, fill=(70, 71, 80))
    td = tempfile.TemporaryDirectory()
    path = Path(td.name) / "inbox.png"
    img.save(path)

    w, vlm, browser, _sent = make_worker(state_seq=["dm"])
    browser.take_douyin_screenshot.return_value = str(path)
    w._pending_user = "target"
    w.wait["inbox_settle"] = 1.2
    vlm.find_douyin_conversation.return_value = {"found": True, "center": [2655, 620]}
    monkeypatch.setattr(dw, "record_douyin_message", lambda *a, **k: 1)

    slept = []
    monkeypatch.setattr(dw.time, "sleep", lambda s: slept.append(s))

    w._run_real_iteration(1)

    assert vlm.find_douyin_conversation.call_count >= 1
    clicks = [c.args[:2] for c in w.action.click.call_args_list]
    assert any(abs(x - 2655) <= 6 and abs(y - 620) <= 6 for x, y in clicks), clicks
    assert not any(abs(y - 400) <= 6 for _x, y in clicks), "不应点第一行旧会话"
    td.cleanup()


def test_dm_inbox_no_blind_click_when_target_missing(monkeypatch):
    """消息列表里还没识别出目标用户时，一个会话都不点，等下轮重试"""
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (3024, 1898), (37, 38, 49))
    ImageDraw.Draw(img).rounded_rectangle((2346, 244, 2884, 306), radius=30, fill=(70, 71, 80))
    td = tempfile.TemporaryDirectory()
    path = Path(td.name) / "inbox.png"
    img.save(path)

    w, vlm, browser, _ = make_worker(state_seq=["dm"])
    browser.take_douyin_screenshot.return_value = str(path)
    w._pending_user = "target"
    w.wait["inbox_settle"] = 0.8
    vlm.find_douyin_conversation.return_value = {"found": False, "center": None}
    monkeypatch.setattr(dw.time, "sleep", lambda s: None)

    w._action_send_dm(str(path), "target")
    assert vlm.find_douyin_conversation.call_count >= 1
    assert not any(
        "会话" in (c.kwargs.get("description") or "")
        for c in w.action.click.call_args_list
    ), "识别不到目标会话不应盲点会话行"
    td.cleanup()


def test_direct_dm_with_numeric_id_sends(monkeypatch):
    """从主页直接进 dm、面板显示抖音号（数字）时：不做昵称校验，正常发送"""
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (3024, 1898), (37, 38, 49))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle((2345, 1760, 2960, 1848), radius=40, fill=(70, 71, 80))
    draw.ellipse((2883, 1775, 2936, 1828), fill=(119, 70, 83))
    _draw_dm_panel_signature(draw)
    td = tempfile.TemporaryDirectory()
    path = Path(td.name) / "dm.png"
    img.save(path)

    recorded = []
    monkeypatch.setattr(dw, "record_douyin_message", lambda *a, **k: recorded.append(a) or 1)
    w, vlm, browser, _sent = make_worker(state_seq=["dm"])
    browser.take_douyin_screenshot.return_value = str(path)
    w._pending_user = "招财进堡🍔"
    w._from_inbox = False  # 从主页直接进，会话天然属于当前用户

    # VLM 即便被调用也返回抖音号（模拟面板显示数字）——但直接路径不应触发校验
    vlm.detect_douyin_state.side_effect = lambda shot: {"state": "dm", "username": "91740098519"}

    w._run_real_iteration(1)

    assert w._after_send is True, "直接进 dm 应正常发送"
    w.action.type_chinese.assert_called_once()
    assert len(recorded) == 1
    # 未触发校验读取昵称
    assert vlm.detect_douyin_state.call_count == 0


def test_switch_video_after_user_limit(monkeypatch):
    """每个视频处理 N 个头像后自动切下一条视频，并重置本视频计数。"""
    monkeypatch.setattr(dw, "is_douyin_user_messaged_recently", lambda name, days, *a, **k: False)
    monkeypatch.setattr(dw, "record_douyin_click", lambda *a, **k: 1)
    monkeypatch.setattr(dw, "record_douyin_message", lambda *a, **k: 1)

    w, vlm, browser, _ = make_worker(state_seq=["comments"])
    w.users_per_video = 2
    w.next_video_scroll_clicks = 3
    w._stats["users_per_video"] = 2

    # 模拟当前视频处理了 koi / alice 两个头像
    w._action_pick_commenter("/tmp/dy.png")
    w._mark_processed("koi")
    w._action_pick_commenter("/tmp/dy.png")
    w._mark_processed("alice")
    assert w._video_processed_count == 2
    assert w._stats["current_video_processed"] == 2

    w.action.press_key.reset_mock()
    w.action.scroll_down.reset_mock()
    w.action.click.reset_mock()

    # 第三次仍在评论区：应先切视频，而不是继续点本视频评论
    w._action_pick_commenter("/tmp/dy.png")

    assert any(c.args[0] == "esc" for c in w.action.press_key.call_args_list)
    assert w.action.scroll_down.call_count == 1
    assert w.action.scroll_down.call_args.kwargs.get("clicks") == 3
    assert w._video_processed_count == 0
    assert w._video_index == 2
    assert w._stats["videos_switched"] == 1
    assert w._stats["current_video_processed"] == 0
    assert w._comments_cache is None
    # 重新打开了新视频评论区（VLM 评论图标定位被调用）
    assert vlm.find_douyin_element.call_count >= 1


# ----------------- 截流获客：意向筛选 / 话术模板 -----------------


def test_comment_intent_match_any_all_exclude():
    """意向关键词：any/all 命中、排除词优先、空关键词全部通过（casefold 子串）"""
    w, *_ = make_worker()
    w.intent_keywords = ["想学", "Buy"]
    w.exclude_intent_keywords = ["广告"]
    w.intent_match_mode = "any"

    # any：命中任一，返回第一个命中词（原样）
    assert w._comment_intent_match("我想学这个") == (True, "想学")
    assert w._comment_intent_match("I WANT TO BUY") == (True, "Buy")
    # 排除词优先：命中直接跳过，带"排除:"前缀
    assert w._comment_intent_match("广告 想学") == (False, "排除:广告")
    # 未命中任何意向词
    assert w._comment_intent_match("随便看看") == (False, "")

    # all：需全部命中
    w.intent_match_mode = "all"
    assert w._comment_intent_match("想学 buy 哦") == (True, "全部命中")
    assert w._comment_intent_match("只想学") == (False, "")

    # 空关键词：全部通过，匹配词为空
    w.intent_keywords = []
    w.exclude_intent_keywords = []
    assert w._comment_intent_match("任意内容") == (True, "")


def test_pick_commenter_intent_skip(monkeypatch):
    """未命中意向的评论：跳过、计数、落 decision 与 skipped 事件，不点其头像"""
    clicked_events = []
    result_updates = []

    def fake_click(*a, **k):
        clicked_events.append((a, k))
        return len(clicked_events)

    def fake_update(*a, **k):
        result_updates.append((a, k))

    monkeypatch.setattr(dw, "record_douyin_click", fake_click)
    monkeypatch.setattr(dw, "update_douyin_click_result", fake_update)
    monkeypatch.setattr(dw, "record_douyin_message", lambda *a, **k: 1)
    monkeypatch.setattr(dw, "is_douyin_user_messaged_recently", lambda name, days, *a, **k: False)

    w, vlm, browser, _ = make_worker(state_seq=["comments"])
    w.users_per_video = 0
    w._stats["users_per_video"] = 0
    w.intent_keywords = ["想学"]
    w.exclude_intent_keywords = ["广告"]
    w.intent_match_mode = "any"
    w._detect_comment_avatars = lambda path: []  # 用 VLM 原始坐标，避免图片依赖
    vlm.recognize_douyin_comments.return_value = {"comments": [
        {"username": "ad_user", "avatar_center": [880, 150], "comment_text": "加群看广告"},
        {"username": "target", "avatar_center": [880, 300], "comment_text": "想学这个"},
    ]}

    w._action_pick_commenter("/tmp/dy.png")

    # 未命中用户被跳过并计数
    assert w._stats["intent_skipped"] == 1
    assert w._stats["total_skipped"] == 1
    assert any(
        d["username"] == "ad_user" and "未命中意向关键词" in d["reason"]
        for d in w._decisions
    ), w._decisions
    # 跳过事件落库：带视频序号与排除词
    assert clicked_events and clicked_events[0][0][0] == "ad_user"
    assert clicked_events[0][1]["video_index"] == 1
    assert clicked_events[0][1]["intent_keyword"] == "排除:广告"
    assert any(r[0][1] == "skipped" for r in result_updates)
    # 真正点击的是命中意向的 target
    assert w._pending_user == "target"
    assert w._pending_intent_keyword == "想学"
    assert w._pending_video_index == 1
    # 点击记录也带意向词
    assert any(c[0][0] == "target" and c[1]["intent_keyword"] == "想学"
               for c in clicked_events)


def test_next_message_templates_round_robin_and_random(monkeypatch):
    """模板变量替换 + round_robin 轮转 + random 策略"""
    templates = [
        {"name": "A", "text": "您好 {username}，关于「{comment}」在{video}看到您"},
        {"name": "B", "text": "{username} 你好，{video}"},
    ]
    monkeypatch.setattr(dw, "get_douyin_params", lambda: {
        "templates": templates, "template_strategy": "round_robin",
    })
    w = DouyinWorker(vlm=MagicMock(), browser=MagicMock(), dry_run=True, message=None)
    w._video_index = 3

    text1, name1 = w._next_message("小明", "我想咨询", "咨询")
    assert name1 == "A"
    assert text1 == "您好 小明，关于「我想咨询」在视频#3看到您"
    text2, name2 = w._next_message("小红", "hi", "")
    assert name2 == "B"
    assert text2 == "小红 你好，视频#3"
    text3, name3 = w._next_message("小刚", "hello", "")
    assert name3 == "A"  # 循环回到第一个

    # random 策略：固定 choice 返回第二个模板
    w.template_strategy = "random"
    monkeypatch.setattr(dw.random, "choice", lambda seq: seq[1])
    text4, name4 = w._next_message("小丽", "c", "")
    assert name4 == "B" and text4 == "小丽 你好，视频#3"


def test_send_record_carries_video_intent_template(monkeypatch):
    """发送记录携带 video_index / intent_keyword / template_name，且发送用模板文本"""
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (3024, 1898), (37, 38, 49))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle((2345, 1760, 2960, 1848), radius=40, fill=(70, 71, 80))
    draw.ellipse((2883, 1775, 2936, 1828), fill=(119, 70, 83))
    _draw_dm_panel_signature(draw)
    td = tempfile.TemporaryDirectory()
    path = Path(td.name) / "dm.png"
    img.save(path)

    recorded = []
    monkeypatch.setattr(
        dw, "record_douyin_message",
        lambda *a, **k: recorded.append((a, k)) or 1,
    )
    w, vlm, browser, _ = make_worker(state_seq=["dm"])
    browser.take_douyin_screenshot.return_value = str(path)
    w._pending_user = "koi"
    w._pending_message = "你好小明，视频#4"
    w._pending_template_name = "模板A"
    w._pending_intent_keyword = "咨询"
    w._pending_comment_text = "想咨询"
    w._pending_video_index = 4

    w._run_real_iteration(1)

    # 输入的是实际模板文本，不是固定 self.message
    assert w.action.type_chinese.call_args[0][0] == "你好小明，视频#4"
    assert recorded and recorded[0][0][1] == "你好小明，视频#4"
    assert recorded[0][1]["video_index"] == 4
    assert recorded[0][1]["intent_keyword"] == "咨询"
    assert recorded[0][1]["template_name"] == "模板A"
    # 决策里的 message 也是实际发送文本
    sent = [d for d in w._decisions if d["status"] == "sent"]
    assert sent and sent[-1]["message"] == "你好小明，视频#4"


def test_explicit_message_overrides_templates(monkeypatch):
    """启动参数显式 message 优先于模板，模板名记为"启动参数" """
    monkeypatch.setattr(dw, "get_douyin_params", lambda: {
        "templates": [{"name": "A", "text": "模板-{username}"}],
        "template_strategy": "round_robin",
    })
    w = DouyinWorker(
        vlm=MagicMock(), browser=MagicMock(), dry_run=True, message="显式消息",
    )
    assert w._explicit_message is True
    text, name = w._next_message("小明", "评论", "")
    assert (text, name) == ("显式消息", "启动参数")

    # 未显式传 message 时走模板，变量正常替换
    w2 = DouyinWorker(
        vlm=MagicMock(), browser=MagicMock(), dry_run=True, message=None,
    )
    text2, name2 = w2._next_message("小明", "评论", "")
    assert (text2, name2) == ("模板-小明", "A")


def test_fresh_stats_has_new_fields():
    """新增统计字段存在，且保留 total_applied 兼容别名"""
    w, *_ = make_worker()
    for key in (
        "intent_skipped", "profile_filter_skipped", "replied_count",
        "converted_count", "total_applied",
    ):
        assert key in w._stats, f"missing stat: {key}"


# ----------------- 主页身份筛选（排除同行） -----------------


def test_parse_profile_count():
    """主页数量文本解析：普通数字、逗号、万/w/k/千、非法值"""
    parse = DouyinWorker._parse_profile_count
    assert parse("123") == 123
    assert parse(0) == 0
    assert parse("1,234") == 1234
    assert parse("1.2万") == 12000
    assert parse("3.5w") == 35000
    assert parse("2k") == 2000
    assert parse("1千") == 1000
    assert parse("") is None
    assert parse(None) is None
    assert parse(True) is None
    assert parse("作品") is None


def test_parse_douyin_id_len():
    """抖音号位数：忽略前缀与分隔符，兼容字母数字混合号"""
    parse = DouyinWorker._parse_douyin_id_len
    assert parse("60658294") == 8
    assert parse("抖音号：60658294") == 8
    assert parse("抖音号: dy_123456789") == 11
    assert parse("") == 0
    assert parse(None) == 0


def test_profile_identity_match_strictly_greater_and_any_failure(monkeypatch):
    """开关全部关闭时放行；开启后严格大于阈值，任一不满足即拒绝"""
    monkeypatch.setattr(dw, "get_douyin_params", lambda: {})
    w = DouyinWorker(vlm=MagicMock(), browser=MagicMock(), dry_run=True)
    assert w._profile_filter_enabled() is False
    assert w._profile_identity_match({}) == (True, "")

    info = {
        "works_count": 20,
        "following_count": 201,
        "followers_count": 100,
        "likes_count": 101,
        "douyin_id_len": 9,
    }
    # 打开所有开关：作品 > 20、关注 > 200、粉丝 > 100、获赞 > 100、抖音号位数 > 9
    w.profile_filter.update({
        "works_enabled": True,
        "following_enabled": True,
        "followers_enabled": True,
        "likes_enabled": True,
        "douyin_id_enabled": True,
    })
    assert w._profile_filter_enabled() is True
    ok, reason = w._profile_identity_match(info)
    assert ok is False and "作品数20<=20" in reason

    info["works_count"] = 21
    ok, reason = w._profile_identity_match(info)
    assert ok is False and "粉丝数100<=100" in reason

    info["followers_count"] = 101
    ok, reason = w._profile_identity_match(info)
    assert ok is False and "抖音号位数9<=9" in reason

    info["douyin_id_len"] = 10
    assert w._profile_identity_match(info) == (True, "")

    # 识别失败按不通过处理
    info["likes_count"] = None
    ok, reason = w._profile_identity_match(info)
    assert ok is False and "识别失败" in reason


def test_action_on_profile_skips_dm_when_identity_fails(monkeypatch):
    """主页身份校验不通过：不点私信按钮、不发送、统计与决策日志正确"""
    monkeypatch.setattr(dw, "get_douyin_params", lambda: {
        "profile_filter": {"works_enabled": True, "works_min": 20},
    })
    w, vlm, browser, _ = make_worker(
        state_seq=["profile"], disable_profile_filter=False,
    )
    vlm.recognize_douyin_profile_info.return_value = {
        "username": "同行用户",
        "works_count": "5",
        "following_count": "300",
        "followers_count": "500",
        "likes_count": "800",
        "douyin_id": "1234567890",
    }
    result_updates = []
    monkeypatch.setattr(
        dw, "update_douyin_click_result",
        lambda *a, **k: result_updates.append((a, k)),
    )
    w._pending_user = "同行用户"
    w._pending_message = "你好"
    w._current_click_event_id = 7

    w._action_on_profile("/tmp/dy.png", "同行用户")

    vlm.recognize_douyin_profile_info.assert_called_once()
    vlm.find_douyin_element.assert_not_called()
    assert w._stats["profile_filter_skipped"] == 1
    assert w._stats["total_skipped"] == 1
    assert w._after_send is True
    assert w._pending_user == ""
    assert any(
        d["username"] == "同行用户" and "主页身份不符:作品数5<=20" in d["reason"]
        for d in w._decisions
    ), w._decisions
    assert result_updates and result_updates[0][0][1] == "skipped"


def test_check_profile_identity_passes_and_uses_vlm(monkeypatch):
    """开启身份筛选时调用 VLM 识别并把结果解析成数值"""
    monkeypatch.setattr(dw, "get_douyin_params", lambda: {
        "profile_filter": {
            "works_enabled": True,
            "works_min": 20,
            "douyin_id_enabled": True,
            "douyin_id_min_len": 9,
        },
    })
    w, vlm, _, _ = make_worker(disable_profile_filter=False)
    vlm.recognize_douyin_profile_info.return_value = {
        "username": "目标用户",
        "works_count": "1.2万",
        "following_count": "360",
        "followers_count": "53",
        "likes_count": "39",
        "douyin_id": "抖音号：12345678901",
    }

    ok, reason, info = w._check_profile_identity("/tmp/dy.png", "目标用户")

    assert ok is True and reason == ""
    assert info["works_count"] == 12000
    assert info["following_count"] == 360
    assert info["followers_count"] == 53
    assert info["likes_count"] == 39
    assert info["douyin_id_len"] == 11


# ----------------- 第一个作品发布日期筛选 -----------------


def test_parse_publish_date():
    """发布日期解析：标准日期、中文日期、月日、相对时间、非法值"""
    from datetime import date

    parse = DouyinWorker._parse_publish_date
    today = date(2026, 12, 24)
    assert parse("2026-12-20", today) == date(2026, 12, 20)
    assert parse("2026/1/5", today) == date(2026, 1, 5)
    assert parse("2026年11月8日", today) == date(2026, 11, 8)
    assert parse("12月20日", today) == date(2026, 12, 20)
    assert parse("3天前", today) == date(2026, 12, 21)
    assert parse("6天前", today) == date(2026, 12, 18)
    assert parse("2周前", today) == date(2026, 12, 10)
    assert parse("1个月前", today) == date(2026, 11, 24)
    assert parse("30天前", today) == date(2026, 11, 24)
    assert parse("昨天", today) == date(2026, 12, 23)
    assert parse("刚刚", today) == today
    assert parse("3小时前", today) == today
    assert parse("1分钟前", today) == today
    assert parse("前天", today) == date(2026, 12, 22)
    assert parse("1年前", today) == date(2025, 12, 24)
    assert parse("", today) is None
    assert parse("无法识别", today) is None
    assert parse("2026-02-30", today) is None


def test_video_date_filter_enabled_and_strictly_later(monkeypatch):
    """仅开启日期开关时身份筛选生效；发布日期必须严格晚于设定日期"""
    monkeypatch.setattr(dw, "get_douyin_params", lambda: {
        "profile_filter": {"video_date_enabled": True, "video_date_min": "2026-10-01"},
    })
    w, vlm, _, _ = make_worker(disable_profile_filter=False)
    assert w._profile_filter_enabled() is True
    assert w._video_date_rule_enabled() is True

    vlm.recognize_douyin_video_date.return_value = {"publish_date": "2026-10-01"}
    ok, reason, info = w._check_first_video_date("/tmp/dy.png", "同行", 3)
    assert ok is False and "2026-10-01<=2026-10-01" in reason
    assert info["publish_date"] == "2026-10-01"
    w.action.press_key.assert_called()

    vlm.recognize_douyin_video_date.return_value = {"publish_date": "2026-12-01"}
    ok, reason, _ = w._check_first_video_date("/tmp/dy.png", "客户", 3)
    assert ok is True and reason == ""


def test_video_date_no_works_or_unreadable_passes(monkeypatch):
    """主页无作品、未找到第一个作品、日期无法识别时均放行，避免误杀真实客户"""
    monkeypatch.setattr(dw, "get_douyin_params", lambda: {
        "profile_filter": {"video_date_enabled": True, "video_date_min": "2026-10-01"},
    })
    w, vlm, _, _ = make_worker(disable_profile_filter=False)

    ok, _, info = w._check_first_video_date("/tmp/dy.png", "无作品", 0)
    assert ok is True and info.get("no_works") is True
    vlm.find_douyin_element.assert_not_called()

    vlm.find_douyin_element.side_effect = None
    vlm.find_douyin_element.return_value = {"found": False}
    ok, _, info = w._check_first_video_date("/tmp/dy.png", "无封面", 2)
    assert ok is True and info.get("no_video_found") is True

    vlm.find_douyin_element.return_value = {"found": True, "center": [100, 400]}
    vlm.recognize_douyin_video_date.return_value = {"publish_date": ""}
    ok, _, info = w._check_first_video_date("/tmp/dy.png", "无日期", 2)
    assert ok is True and info.get("publish_date") is None


def test_action_on_profile_skips_dm_when_video_date_fails(monkeypatch):
    """作品发布日期不符时：跳过私信、不点私信按钮、统计与决策日志正确"""
    monkeypatch.setattr(dw, "get_douyin_params", lambda: {
        "profile_filter": {"video_date_enabled": True, "video_date_min": "2026-10-01"},
    })
    w, vlm, _, _ = make_worker(
        state_seq=["profile"], disable_profile_filter=False,
    )
    vlm.recognize_douyin_profile_info.return_value = {
        "username": "同行",
        "works_count": "3",
        "following_count": "300",
        "followers_count": "500",
        "likes_count": "800",
        "douyin_id": "1234567890",
    }
    vlm.find_douyin_element.return_value = {"found": True, "center": [100, 400]}
    vlm.recognize_douyin_video_date.return_value = {"publish_date": "2025-05-01"}
    result_updates = []
    monkeypatch.setattr(
        dw, "update_douyin_click_result",
        lambda *a, **k: result_updates.append((a, k)),
    )
    w._pending_user = "同行"
    w._current_click_event_id = 9

    w._action_on_profile("/tmp/dy.png", "同行")

    vlm.recognize_douyin_video_date.assert_called_once()
    prompts = [c.args[1] for c in vlm.find_douyin_element.call_args_list]
    assert any("第一个视频封面" in p for p in prompts)
    assert not any("私信" in p for p in prompts)
    assert w._stats["profile_filter_skipped"] == 1
    assert w._stats["total_skipped"] == 1
    assert w._after_send is True
    assert any(
        "作品发布日期2025-05-01<=2026-10-01" in d["reason"]
        for d in w._decisions
    ), w._decisions
    assert result_updates and result_updates[0][0][1] == "skipped"


def test_video_date_check_uses_bottom_left_crop_and_clicks_back_arrow(monkeypatch):
    """日期裁剪取左下角 @作者 · 日期区域，返回主页优先点左上角返回按钮"""
    monkeypatch.setattr(dw, "get_douyin_params", lambda: {
        "profile_filter": {"video_date_enabled": True, "video_date_min": "2026-12-01"},
    })
    w, vlm, browser, _ = make_worker(disable_profile_filter=False)
    vlm.find_douyin_element.side_effect = None
    vlm.find_douyin_element.return_value = {"found": True, "center": [100, 400]}
    vlm.recognize_douyin_video_date.return_value = {"publish_date": "2025-03-01"}
    monkeypatch.setattr(w, "_detect_video_back", lambda shot: (80, 76))

    ok, reason, info = w._check_first_video_date("/tmp/dy.png", "同行", 3)

    assert ok is False and "2025-03-01<=2026-12-01" in reason
    assert info["publish_date"] == "2025-03-01"
    assert vlm.recognize_douyin_video_date.call_args[1]["crop_ratio"] == (0.0, 0.90, 0.40, 1.0)
    assert any(
        c.kwargs.get("description") == "点击视频页返回主页按钮"
        for c in w.action.click.call_args_list
    )
    w.action.press_key.assert_not_called()


def test_video_date_falls_back_to_raw_text(monkeypatch):
    """VLM 未给出 YYYY-MM-DD 时，用原始时间文本兜底解析（如 3小时前 / 40天前）"""
    monkeypatch.setattr(dw, "get_douyin_params", lambda: {
        "profile_filter": {"video_date_enabled": True, "video_date_min": "2026-12-01"},
    })
    w, vlm, _, _ = make_worker(disable_profile_filter=False)
    vlm.find_douyin_element.side_effect = None
    vlm.find_douyin_element.return_value = {"found": True, "center": [100, 400]}
    monkeypatch.setattr(w, "_detect_video_back", lambda shot: (80, 76))

    vlm.recognize_douyin_video_date.return_value = {
        "publish_date": "", "raw_text": "3小时前",
    }
    ok, _, info = w._check_first_video_date("/tmp/dy.png", "活跃用户", 3)
    from datetime import date as _date
    assert ok is True and info["publish_date"] == _date.today().isoformat()

    vlm.recognize_douyin_video_date.return_value = {
        "publish_date": "", "raw_text": "40天前",
    }
    ok, reason, _ = w._check_first_video_date("/tmp/dy.png", "老作品", 3)
    assert ok is False and "作品发布日期" in reason


def test_wait_for_works_grid_until_thumbnail_loaded():
    """作品区还在加载转圈时等待刷新，直到缩略图出现再找第一个作品"""
    from PIL import Image, ImageDraw

    w, _, browser, _ = make_worker()
    w.wait["after_avatar"] = 2.0
    td = tempfile.TemporaryDirectory()
    dark = Path(td.name) / "loading.png"
    loaded = Path(td.name) / "loaded.png"
    Image.new("RGB", (1000, 800), (25, 27, 36)).save(dark)
    img = Image.new("RGB", (1000, 800), (25, 27, 36))
    ImageDraw.Draw(img).rectangle((0, 300, 250, 650), fill=(180, 160, 140))
    img.save(loaded)
    browser.take_douyin_screenshot.side_effect = [str(loaded)]

    assert w._wait_for_works_grid(str(dark)) == str(loaded)
    browser.take_douyin_screenshot.assert_called_once()


def test_search_and_open_video(monkeypatch):
    """启动关键词检索：点搜索框 -> 输入关键词回车 -> 点开结果第一个视频"""
    from app.core.douyin_worker import DouyinWorker

    w, vlm, browser, _ = make_worker()
    w.search_keyword = "釜山行2"
    w._wait = lambda *a, **k: None
    vlm.find_douyin_element.side_effect = None
    vlm.find_douyin_element.return_value = {"found": True, "center": [500, 40]}
    w.action.type_chinese.return_value = True

    w._search_and_open_video()

    assert w.action.type_chinese.call_args[0][0] == "釜山行2"
    w.action.clear_input.assert_called_once()
    assert w.action.clear_input.call_args.kwargs["description"] == "清空搜索框旧关键词"
    assert any(c.args[0] == "enter" for c in w.action.press_key.call_args_list)
    descs = [c.kwargs.get("description") for c in w.action.click.call_args_list]
    assert "点击顶部搜索框" in descs
    assert "点击搜索结果第一个视频" in descs
    assert vlm.find_douyin_element.call_count == 2
    assert "顶部中间的搜索框" in vlm.find_douyin_element.call_args_list[0][0][1]
    assert "第一个视频封面" in vlm.find_douyin_element.call_args_list[1][0][1]

    # 空关键词时不执行任何检索动作
    w2, vlm2, _, _ = make_worker()
    w2.search_keyword = ""
    w2._search_and_open_video()
    vlm2.find_douyin_element.assert_not_called()


def test_detect_feed_comment_icon_by_holes_not_position():
    """按气泡孔洞识别评论图标，与图标数量、排列顺序无关"""
    import numpy as np

    def make_icons(count, bubble_idx, height=1400, width=3024, base_y=500, gap=160):
        arr = np.full((height, width, 3), (25, 27, 36), dtype=np.uint8)
        centers = []
        for i in range(count):
            cx, cy = 2781, base_y + i * gap
            arr[cy - 26:cy + 27, cx - 26:cx + 27] = (240, 240, 240)
            if i == bubble_idx:
                for dx in (-11, 0, 11):
                    arr[cy - 4:cy + 5, cx + dx - 4:cx + dx + 5] = (25, 27, 36)
            centers.append((cx, cy))
        return arr, centers

    w, *_ = make_worker()
    for count, idx in ((5, 4), (7, 1), (4, 2)):
        arr, centers = make_icons(count, idx)
        assert w._detect_feed_comment_icon_arr(arr) == centers[idx]


def test_detect_feed_comment_icon_vlm_numbered_fallback(monkeypatch):
    """孔洞不可辨时用 VLM 认编号，落点仍取对应像素中心而非 VLM 坐标"""
    import numpy as np

    arr = np.full((1400, 3024, 3), (25, 27, 36), dtype=np.uint8)
    centers = []
    for i in range(5):
        cx, cy = 2781, 500 + i * 160
        arr[cy - 26:cy + 27, cx - 26:cx + 27] = (240, 240, 240)
        centers.append((cx, cy))
    w, vlm, _browser, _ = make_worker()
    monkeypatch.setattr(
        vlm, "recognize_numbered_feed_icon",
        lambda path, count: {"index": 3},
    )
    assert w._detect_feed_comment_icon_arr(arr) == centers[2]


def test_detect_search_first_video_arr():
    """搜索结果第一个视频通过封面矩形像素识别中心，不落边缘/空白带"""
    import numpy as np

    w, *_ = make_worker()
    arr = np.full((1000, 1600, 3), (22, 24, 34), dtype=np.uint8)
    # 模拟多列卡片：第一行三个封面，封面内部含深色画面避免单行误判
    for left in (35, 345, 655):
        arr[140:380, left:left + 250] = (150, 130, 110)
        arr[200:240, left + 40:left + 120] = (30, 30, 35)
    assert w._detect_search_first_video_arr(arr) == (160, 259)

    # 仍是搜索结果网格；视频详情页（右侧竖排图标）不算
    assert w._is_search_results_grid(_save_tmp_arr(arr, "grid")) is True
    detail = np.full((1000, 1600, 3), (22, 24, 34), dtype=np.uint8)
    for cy in (380, 480, 580, 680, 780):
        detail[cy - 12:cy + 12, 958:982] = (240, 240, 240)
    assert w._is_search_results_grid(_save_tmp_arr(detail, "detail")) is False


def _save_tmp_arr(arr, name: str = "grid") -> str:
    from PIL import Image

    path = Path(tempfile.gettempdir()) / f"dy_search_{name}_test.png"
    Image.fromarray(arr).save(path)
    return str(path)


def test_search_and_open_video_retries_when_still_on_grid(monkeypatch):
    """首张候选卡点击无效后，排除该卡并重试下一张候选卡"""
    import numpy as np

    w, vlm, browser, _ = make_worker()
    w.search_keyword = "熊大"
    w._wait = lambda *a, **k: None
    w.click_jitter = 0
    vlm.find_douyin_element.side_effect = None
    vlm.find_douyin_element.return_value = {"found": True, "center": [200, 250]}
    browser.douyin_screenshot_to_screen.side_effect = lambda x, y: (x, y)

    grid = np.full((1000, 1600, 3), (22, 24, 34), dtype=np.uint8)
    for left in (35, 345, 655):
        grid[140:380, left:left + 250] = (150, 130, 110)
    grid_path = _save_tmp_arr(grid, "retry_grid")
    detail = np.full((1000, 1600, 3), (22, 24, 34), dtype=np.uint8)
    for cy in (380, 480, 580, 680, 780):
        detail[cy - 12:cy + 12, 958:982] = (240, 240, 240)
    detail_path = _save_tmp_arr(detail, "retry_detail")

    # 搜索前截图 → 搜索结果截图 → 第一次点击后仍为网格 → 第二次点击后详情页
    browser.take_douyin_screenshot.side_effect = [
        "/tmp/dy.png", grid_path, grid_path, detail_path,
    ]
    w.action.type_chinese.return_value = True

    w._search_and_open_video()

    clicks = [c for c in w.action.click.call_args_list
              if c.kwargs.get("description") == "点击搜索结果第一个视频"]
    assert len(clicks) == 2
    # 第一次点击首张封面中心；无效后排除该卡，改点下一张候选卡片中心
    assert clicks[0].args == (160, 259)
    assert clicks[1].args == (470, 259)


def test_has_comments_tab_both_layouts():
    """评论区红线在推荐页约 11% 高度、搜索详情页约 5% 高度，两种都要识别"""
    import numpy as np

    w, *_ = make_worker()
    for y_ratio in (0.05, 0.11):
        arr = np.full((1000, 1600, 3), (22, 24, 34), dtype=np.uint8)
        arr[int(1000 * y_ratio):int(1000 * y_ratio) + 4, 1220:1270] = (235, 50, 60)
        assert w._has_comments_tab(arr) is True
        assert w._classify_pixel_state_arr(arr) == "comments"

    # 右上角红色按钮不算评论区
    arr = np.full((1000, 1600, 3), (22, 24, 34), dtype=np.uint8)
    arr[30:36, 1420:1500] = (235, 50, 60)
    assert w._has_comments_tab(arr) is False


def test_comments_with_bright_images_not_misclassified_as_dm():
    """评论正文带亮图压低整块暗度时，仍必须靠顶部评论红线判为 comments 而非 dm"""
    import numpy as np

    w, *_ = make_worker()
    arr = np.full((1898, 3024, 3), (28, 30, 40), dtype=np.uint8)
    # 评论 tab 红线（实测 y=58..63, x≈2220..2278）
    arr[58:64, 2220:2278] = (235, 50, 60)
    # 评论正文里的亮图（实测 0.12~0.90 高度区暗度会跌到 0.797）
    arr[400:1250, 2310:2840] = (190, 180, 165)
    # 评论区底部输入框（与私信输入条像素特征相同）
    arr[1760:1848, 2345:2960] = (70, 71, 80)
    arr[1775:1828, 2883:2936] = (119, 70, 83)
    assert w._has_comments_tab(arr) is True
    assert w._classify_pixel_state_arr(arr) == "comments"


def test_comments_not_misclassified_as_dm_before_dm_button(monkeypatch):
    """评论区输入条不能单独判成 dm（缺返回箭头+标题栏 X），必须走点头像分支"""
    import numpy as np
    from PIL import Image, ImageDraw

    w, vlm, browser, _ = make_worker(state_seq=["comments"])
    w._dm_expected = False
    w._pending_user = ""
    w._after_send = False

    img = Image.new("RGB", (1920, 1182), (28, 28, 40))
    draw = ImageDraw.Draw(img)
    for cy in (181, 367, 553):
        draw.ellipse((1392, cy - 24, 1440, cy + 24), fill=(150, 150, 150))
    # 底部评论输入框（与私信输入条相似）
    draw.rounded_rectangle((1380, 1130, 1900, 1175), radius=20, fill=(70, 71, 80))
    path = Path(tempfile.gettempdir()) / "dy_comments_with_input_test.png"
    img.save(path)
    browser.take_douyin_screenshot.return_value = str(path)

    assert w._classify_pixel_state(str(path)) != "dm"
    assert w._looks_like_comments_panel(str(path)) is True

    picked, sent = [], []
    monkeypatch.setattr(w, "_action_pick_commenter", lambda shot: picked.append(shot))
    monkeypatch.setattr(w, "_action_send_dm", lambda shot, username: sent.append(username))
    w._run_real_iteration(1)
    assert len(picked) == 1 and sent == []
    assert w._last_state == "comments"


def test_wait_for_comments_loaded_before_scrolling():
    """评论区「加载中」时等待头像渲染，不直接滚动跳过前几条评论"""
    import numpy as np
    from PIL import Image, ImageDraw

    w, vlm, browser, _ = make_worker()
    w.wait["after_open_comments"] = 1.0
    loading = Image.new("RGB", (1920, 1182), (28, 28, 40))
    loading_path = Path(tempfile.gettempdir()) / "dy_comments_loading_test.png"
    loading.save(loading_path)

    ready = Image.new("RGB", (1920, 1182), (28, 28, 40))
    draw = ImageDraw.Draw(ready)
    for cy in (181, 367):
        draw.ellipse((1392, cy - 24, 1440, cy + 24), fill=(150, 150, 150))
    ready_path = Path(tempfile.gettempdir()) / "dy_comments_ready_test.png"
    ready.save(ready_path)
    browser.take_douyin_screenshot.side_effect = [str(ready_path)]

    assert w._wait_for_comments_loaded(str(loading_path)) == str(ready_path)
    assert browser.take_douyin_screenshot.call_count == 1


def test_profile_dm_fallback_never_clicks_search_box(monkeypatch):
    """主页私信按钮 VLM 兜底误指向顶部搜索框时，忽略且不点击"""
    from PIL import Image

    w, vlm, browser, _ = make_worker()
    w._dm_expected = False
    w._pending_user = "目标用户"
    w._after_send = False
    profile = Image.new("RGB", (1920, 1182), (28, 28, 40))
    path = Path(tempfile.gettempdir()) / "dy_profile_with_search_test.png"
    profile.save(path)
    browser.take_douyin_screenshot.return_value = str(path)
    w._detect_profile_dm_button = lambda shot: None
    vlm.find_douyin_element.return_value = {"found": True, "center": [900, 60]}

    clicks_before = w.action.click.call_count
    w._action_on_profile(str(path), "目标用户")
    assert w.action.click.call_count == clicks_before
    assert w._dm_expected is False


def test_video_back_thin_chevron_and_no_comment_click_on_failure(monkeypatch):
    """细线返回箭头可检出；日期页返回失败时绝不点右侧评论按钮"""
    import numpy as np
    from PIL import Image, ImageDraw

    w, vlm, browser, _ = make_worker()
    img = Image.new("RGB", (1920, 1154), (28, 28, 40))
    draw = ImageDraw.Draw(img)
    draw.line((82, 68, 72, 80), fill=(190, 190, 190), width=3)
    draw.line((72, 80, 82, 92), fill=(190, 190, 190), width=3)
    arr = np.asarray(img)
    pos = w._detect_video_back_arr(arr)
    assert pos is not None and abs(pos[0] - 77) <= 8 and abs(pos[1] - 80) <= 8

    path = Path(tempfile.gettempdir()) / "dy_video_back_test.png"
    img.save(path)
    w.wait["after_click"] = 0.5
    monkeypatch.setattr(w, "_wait_for", lambda *a, **k: False)
    browser.take_douyin_screenshot.return_value = str(path)

    assert w._return_to_profile_from_video(str(path)) is False
    assert w._feed_back_to_profile is True

    # 下一个 feed 轮次只允许返回主页，不打开评论区
    opened = []
    monkeypatch.setattr(w, "_action_open_comments", lambda shot: opened.append(shot))
    vlm.detect_douyin_state.return_value = {"state": "feed", "username": ""}
    w._run_real_iteration(1)
    assert opened == []
    assert w._feed_back_to_profile is False


# ----------------- 周期节奏控制 -----------------

class _FakeClock:
    def __init__(self, t: float = 1000.0):
        self.t = t
        self.slept: list[float] = []

    def monotonic(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.t += seconds


def test_cycle_config_defaults_and_clamp(monkeypatch):
    """默认开启 30~40s，后端配置可覆盖；误填 0 或下限大于上限时做兜底"""
    assert dw._DEFAULT_DOUYIN_CONFIG["cycle_enabled"] is True
    assert dw._DEFAULT_DOUYIN_CONFIG["cycle_min_seconds"] == 30
    assert dw._DEFAULT_DOUYIN_CONFIG["cycle_max_seconds"] == 40
    monkeypatch.setattr(dw, "get_douyin_params", lambda: {
        "cycle_enabled": True, "cycle_min_seconds": 12, "cycle_max_seconds": 18,
    })
    w, _, _, _ = make_worker()
    assert w.config["cycle_enabled"] is True
    assert w.config["cycle_min_seconds"] == 12
    assert w.config["cycle_max_seconds"] == 18

    w2 = DouyinWorker(vlm=MagicMock(), browser=MagicMock(), dry_run=True)
    assert w2.cycle_enabled is True
    assert w2.cycle_min_seconds == 12
    assert w2.cycle_max_seconds == 18

    monkeypatch.setattr(dw, "get_douyin_params", lambda: {
        "cycle_enabled": True, "cycle_min_seconds": 0, "cycle_max_seconds": 0,
    })
    w3 = DouyinWorker(vlm=MagicMock(), browser=MagicMock(), dry_run=True)
    assert w3.cycle_enabled is True
    assert w3.cycle_min_seconds == 1
    assert w3.cycle_max_seconds == 1

    monkeypatch.setattr(dw, "get_douyin_params", lambda: {
        "cycle_enabled": True, "cycle_min_seconds": 50, "cycle_max_seconds": 20,
    })
    w4 = DouyinWorker(vlm=MagicMock(), browser=MagicMock(), dry_run=True)
    assert w4.cycle_min_seconds == 50
    assert w4.cycle_max_seconds == 50

    monkeypatch.setattr(dw, "get_douyin_params", lambda: {"cycle_enabled": False})
    w5 = DouyinWorker(vlm=MagicMock(), browser=MagicMock(), dry_run=True)
    assert w5.cycle_enabled is False


def test_cycle_begin_random_target_and_budget_top_up(monkeypatch):
    """点头像时随机取目标时长，回到评论区补齐剩余；超时不补等；停止立即退出"""
    w, _, _, _ = make_worker()
    w.cycle_enabled = True
    w.cycle_min_seconds = 30
    w.cycle_max_seconds = 40
    clock = _FakeClock()
    monkeypatch.setattr(dw, "time", clock)
    monkeypatch.setattr(dw.random, "uniform", lambda a, b: 35.0)

    w._begin_cycle()
    assert w._cycle_target == 35.0
    assert w._cycle_started_at == clock.t

    # 前面动作已经耗时 12s，只补 23s
    clock.t += 12.0
    w._wait_cycle_budget()
    assert sum(clock.slept) == pytest.approx(23.0, abs=0.3)
    assert w._cycle_started_at is None and w._cycle_target == 0.0

    # 实际动作已超过目标：不再补等
    clock.slept.clear()
    w._begin_cycle()
    clock.t += 41.0
    w._wait_cycle_budget()
    assert clock.slept == []

    # 停止请求时不等待
    clock.slept.clear()
    w._begin_cycle()
    w._stop_requested = True
    w._wait_cycle_budget()
    assert clock.slept == []

    # 开关关闭：不控节奏
    w._stop_requested = False
    w.cycle_enabled = False
    w._begin_cycle()
    assert w._cycle_started_at is None


def test_cycle_pacing_applied_before_next_avatar_click(monkeypatch):
    """_action_pick_commenter 在第二个头像点击前补齐周期，并在点击后开启新周期"""
    w, vlm, browser, _ = make_worker()
    w.cycle_enabled = True
    w.cycle_min_seconds = 30
    w.cycle_max_seconds = 40
    w._detect_comment_avatars = lambda path: []
    vlm.recognize_douyin_comments.side_effect = [
        {"comments": [{"username": "koi", "avatar_center": [880, 150], "comment_text": "想学"}]},
        {"comments": [{"username": "alice", "avatar_center": [880, 300], "comment_text": "想学"}]},
    ]
    clock = _FakeClock()
    monkeypatch.setattr(dw, "time", clock)
    monkeypatch.setattr(dw.random, "uniform", lambda a, b: 35.0)
    events: list[str] = []
    orig_click = w._click
    monkeypatch.setattr(w, "_click", lambda *a, **k: events.append("click") or orig_click(*a, **k))
    orig_wait = w._wait_cycle_budget
    monkeypatch.setattr(w, "_wait_cycle_budget",
                        lambda: events.append("budget") or orig_wait())

    # 第一个头像：无待补齐周期，点击后开启周期
    w._action_pick_commenter("/tmp/dy.png")
    assert events == ["budget", "click"]
    assert w._cycle_target == 35.0
    assert w._pending_user == "koi"

    # 模拟主页/私信/关闭/返回耗时 10s，画面变化后下一个头像点击前补齐 25s
    w._mark_processed("koi")
    w._comments_cache = None
    clock.t += 10.0
    w._action_pick_commenter("/tmp/dy.png")
    assert events == ["budget", "click", "budget", "click"]
    assert sum(clock.slept) == pytest.approx(25.0, abs=0.3)
    assert w._cycle_started_at == clock.t


# ----------------- 兜底边界：截图失败 / 页面契约 / 误点纠正 -----------------

def _make_dm_panel_image(path: Path) -> str:
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (3024, 1898), (37, 38, 49))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle((2345, 1760, 2960, 1848), radius=40, fill=(70, 71, 80))
    draw.ellipse((2883, 1775, 2936, 1828), fill=(119, 70, 83))
    draw.line((2940, 156, 2960, 176), fill=(150, 150, 150), width=4)
    draw.line((2940, 176, 2960, 156), fill=(150, 150, 150), width=4)
    # 左上角返回箭头（私信面板组合特征）
    draw.line((222, 42, 206, 56), fill=(150, 150, 150), width=4)
    draw.line((206, 56, 222, 70), fill=(150, 150, 150), width=4)
    img.save(path)
    return str(path)


def test_screenshot_failure_retries_and_breaker(monkeypatch):
    """截图失败先重前置窗口重试；连续 3 轮失败则明确报错停止"""
    w, _, browser, _ = make_worker()
    monkeypatch.setattr(dw.time, "sleep", lambda s: None)
    browser.take_douyin_screenshot.side_effect = [None, "/tmp/dy_ok.png"]
    assert w._take_shot("dy_1.png") == "/tmp/dy_ok.png"
    assert browser.bring_douyin_to_front.call_count == 1
    assert w._shot_fail_streak == 0

    browser.take_douyin_screenshot.side_effect = None
    browser.take_douyin_screenshot.return_value = None
    for _ in range(3):
        assert w._take_shot("dy_fail.png") is None
    assert w._shot_fail_streak == 3
    assert w._stop_requested is True
    assert "连续 3 轮截图失败" in (w._error or "")


def test_page_action_contract_covers_all_states():
    """页面-动作契约覆盖全部业务状态"""
    assert set(dw.PAGE_ACTION_CONTRACT) == {
        dw.S_FEED, dw.S_COMMENTS, dw.S_PROFILE,
        dw.S_DM, dw.S_DM_INBOX, dw.S_OTHER,
    }


def test_unexpected_dm_panel_without_target_never_sends(monkeypatch):
    """未点私信按钮且无目标上下文时误入私信面板：禁止发送，触发纠正"""
    dm_path = _make_dm_panel_image(Path(tempfile.gettempdir()) / "dy_unexpected_dm.png")
    w, vlm, browser, _ = make_worker(state_seq=["dm"])
    browser.take_douyin_screenshot.return_value = dm_path
    w._dm_expected = False
    w._pending_user = ""
    w._after_send = False
    monkeypatch.setattr(dw, "record_douyin_message", lambda *a, **k: 1)

    w._run_real_iteration(1)

    w.action.type_chinese.assert_not_called()
    assert w._stats["recovered_count"] == 1
    assert w._dm_expected is False
    assert w._stats["sent_count"] == 0


def test_recover_to_safe_state_closes_dm_and_clears_context(monkeypatch):
    """统一纠正：关私信面板回到评论区，并清理 pending 上下文与悬空点击事件"""
    from PIL import Image, ImageDraw
    dm_path = _make_dm_panel_image(Path(tempfile.gettempdir()) / "dy_recover_dm.png")
    comments = Image.new("RGB", (3024, 1898), (28, 28, 40))
    cdraw = ImageDraw.Draw(comments)
    cdraw.rectangle((2186, 206, 2243, 208), fill=(254, 44, 85))
    for cy in (396, 691, 983):
        cdraw.ellipse((2195, cy - 43, 2281, cy + 43), fill=(120, 120, 120))
    comments_path = Path(tempfile.gettempdir()) / "dy_recover_comments.png"
    comments.save(comments_path)

    w, _, browser, _ = make_worker()
    images = [dm_path, str(comments_path)]
    browser.take_douyin_screenshot.side_effect = lambda *a, **k: images.pop(0) if images else str(comments_path)
    w._dm_expected = True
    w._after_send = True
    w._from_inbox = True
    w._pending_user = "koi"
    w._comments_cache = ([100], [])
    w._current_click_event_id = 42
    updates = []
    monkeypatch.setattr(dw, "update_douyin_click_result", lambda *a, **k: updates.append((a, k)))

    assert w._recover_to_safe_state(dm_path, "测试误点") is True
    assert w._stats["recovered_count"] == 1
    assert w._dm_expected is False and w._after_send is False
    assert w._from_inbox is False and w._pending_user == ""
    assert w._comments_cache is None and w._current_click_event_id is None
    assert updates and updates[0][0][1] == "failed"
    assert any(c.args[0] > 2800 and c.args[1] < 300 for c in w.action.click.call_args_list)


def test_verify_state_triggers_recovery_only_when_wait_enabled(monkeypatch):
    """动作后未进入预期页面时触发纠正；零等待/测试环境直接放行"""
    dm_path = _make_dm_panel_image(Path(tempfile.gettempdir()) / "dy_verify_fail.png")
    w, _, browser, _ = make_worker()
    browser.take_douyin_screenshot.return_value = dm_path
    monkeypatch.setattr(w, "_wait_for", lambda *a, **k: False)

    assert w._verify_state({dw.S_PROFILE}, "after_avatar", "进入主页") is True
    assert w._stats["recovered_count"] == 0

    w.wait["after_avatar"] = 1.0
    assert w._verify_state({dw.S_PROFILE}, "after_avatar", "进入主页") is False
    assert w._stats["recovered_count"] == 1


def test_no_blind_coordinate_clicks_when_detection_fails(monkeypatch):
    """识别不到评论图标/关闭按钮/返回箭头时，不盲点任何固定比例坐标"""
    from PIL import Image
    blank = Image.new("RGB", (3024, 1898), (28, 28, 40))
    blank_path = Path(tempfile.gettempdir()) / "dy_blank_no_icon.png"
    blank.save(blank_path)
    path = str(blank_path)

    w, vlm, browser, _ = make_worker()
    browser.take_douyin_screenshot.return_value = path
    vlm.find_douyin_element.side_effect = None
    vlm.find_douyin_element.return_value = {"found": False}
    w._detect_feed_comment_icon = lambda shot: None
    w._action_open_comments(path)
    w.action.click.assert_not_called()
    assert w._no_progress == 1

    w._reset_progress()
    w._detect_dm_close_x = lambda shot: None
    w._action_close_dm(path)
    w.action.click.assert_not_called()
    assert any(c.args[0] == "esc" for c in w.action.press_key.call_args_list)

    w.action.press_key.reset_mock()
    w._detect_video_back = lambda shot: None
    w._wait_for = lambda *a, **k: True
    assert w._return_to_profile_from_video(path) is True
    w.action.click.assert_not_called()
    assert any(c.args[0] == "esc" for c in w.action.press_key.call_args_list)


def test_default_search_keyword_and_override(monkeypatch):
    """默认搜索关键词「单身奶爸」；显式传自定义词或空串时分别覆盖/关闭检索"""
    monkeypatch.setattr(dw, "get_douyin_params", lambda: {"search_keyword": "单身奶爸"})
    w = DouyinWorker(vlm=MagicMock(), browser=MagicMock(), dry_run=True)
    assert w.search_keyword == "单身奶爸"

    w2 = DouyinWorker(
        vlm=MagicMock(), browser=MagicMock(), dry_run=True,
        search_keyword="宝妈副业",
    )
    assert w2.search_keyword == "宝妈副业"

    w3 = DouyinWorker(
        vlm=MagicMock(), browser=MagicMock(), dry_run=True,
        search_keyword="",
    )
    assert w3.search_keyword == ""


def test_worker_account_passed_to_dedup_and_records(monkeypatch):
    """Worker 将账号标识透传到去重、今日计数和事件/私信落库"""
    seen: dict = {}

    def fake_dedup(name, days, account=None):
        seen["dedup"] = account
        return False

    def fake_click(*a, **k):
        seen["click"] = k.get("account")
        return 1

    def fake_today(account=None):
        seen["today"] = account
        return 0

    monkeypatch.setattr(dw, "is_douyin_user_messaged_recently", fake_dedup)
    monkeypatch.setattr(dw, "record_douyin_click", fake_click)
    monkeypatch.setattr(dw, "get_douyin_today_count", fake_today)

    w, vlm, _, _ = make_worker(state_seq=["comments"])
    w.account = "account_a"
    w._detect_comment_avatars = lambda path: []
    vlm.recognize_douyin_comments.return_value = {
        "comments": [{"username": "koi", "avatar_center": [880, 150]}],
    }
    w.max_iterations = 1
    w._run()

    assert seen["dedup"] == "account_a"
    assert seen["click"] == "account_a"
    assert seen["today"] == "account_a"


def test_find_douyin_window_ignores_document_titles(monkeypatch):
    """「抖音截流文档.md」等文档窗不能抢先命中，必须选中真正的抖音窗口"""
    from app.core import platform as plat
    from app.core.browser import BrowserController

    windows = [
        (1972, "抖音截流文档.md", "Typora"),
        (2058, "抖音评论私信控制台", "Google Chrome"),
        (2137, "抖音", "抖音"),
    ]
    monkeypatch.setattr(plat, "list_all_windows", lambda: windows)
    monkeypatch.setattr(plat, "is_window", lambda wid: True)

    assert BrowserController().find_douyin_window() == 2137

    # 只有网页版标题时，选中 Chrome 中的抖音页面，不误选文档窗
    monkeypatch.setattr(
        plat, "list_all_windows",
        lambda: [windows[0], (2058, "抖音 - 记录美好生活", "Google Chrome")],
    )
    assert BrowserController().find_douyin_window() == 2058

    # 没有任何抖音窗口时拒绝返回文档窗
    monkeypatch.setattr(plat, "list_all_windows", lambda: [windows[0]])
    assert BrowserController().find_douyin_window() is None


def test_open_comments_does_not_pause_video(monkeypatch):
    """打开评论区不再点击左下角暂停按钮"""
    from PIL import Image

    td = tempfile.TemporaryDirectory()
    shot = str(Path(td.name) / "dy_feed.png")
    Image.new("RGB", (600, 400), (24, 24, 24)).save(shot)
    w, vlm, browser, _ = make_worker()
    clicks = []
    w._click = lambda x, y, desc: clicks.append(desc)
    w._detect_feed_comment_icon = lambda shot: (2933, 1314)
    w._verify_state = lambda *a, **k: True
    w._action_open_comments(shot)
    assert clicks == ["打开评论区"]
    td.cleanup()


def test_detect_comment_expand_links_arr():
    """像素识别「—— 展开1条回复 ∨」：按灰横线+右侧灰字定位，忽略普通评论文字"""
    import numpy as np

    crop = np.full((1200, 908, 3), 24, dtype=np.uint8)
    # 第一条展开链接：横线 x=176..227 y=492..493，文字 x=247..382 y=483..504
    crop[492:494, 176:228] = 120
    crop[483:505, 247:383] = 150
    # 普通评论正文：没有左侧细横线
    crop[200:225, 250:700] = 180
    links = DouyinWorker._detect_comment_expand_links_arr(None, crop)
    assert len(links) == 1
    assert 290 <= links[0][0] <= 350 and 485 <= links[0][1] <= 505

    # 外接屏新版面板右移：横线 x=308..364(0.37w)、文字 x=385..560
    wide = np.full((1674, 908, 3), 24, dtype=np.uint8)
    wide[542:545, 308:365] = 120
    wide[530:555, 385:560] = 150
    wide[1590:1605, 300:600] = 70  # 底部输入框，不应命中
    wide_links = DouyinWorker._detect_comment_expand_links_arr(None, wide, [(243, 640)])
    assert len(wide_links) == 1
    assert 440 <= wide_links[0][0] <= 510 and 535 <= wide_links[0][1] <= 550


def test_expand_uses_pixel_link_not_vlm_avatar(monkeypatch):
    """像素识别到展开链接时不采信 VLM 漂到头像上的坐标"""
    import numpy as np
    from PIL import Image

    td = tempfile.TemporaryDirectory()
    crop = np.full((1200, 908, 3), 24, dtype=np.uint8)
    crop[492:494, 176:228] = 120
    crop[483:505, 247:383] = 150
    crop_path = str(Path(td.name) / "crop.png")
    Image.fromarray(crop).save(crop_path)
    shot = str(Path(td.name) / "shot.png")
    Image.new("RGB", (3024, 1898), (24, 24, 24)).save(shot)

    w, vlm, browser, _ = make_worker()
    clicks = []
    w._click = lambda x, y, desc: clicks.append((x, y, desc))
    # VLM 错把头像坐标当成展开链接（历史日志里的真实误判）
    vlm.find_douyin_element.side_effect = lambda *a, **k: {"found": True, "center": [2451, 255]}
    ok = w._try_expand_replies(shot, [100, 200], crop_path, 2116, 0)
    assert ok is True
    assert len(clicks) == 1
    assert clicks[0][2] == "展开评论回复"
    assert 2400 <= clicks[0][0] <= 2500 and 480 <= clicks[0][1] <= 505, clicks
    td.cleanup()


def test_expand_reply_after_returning_from_profile(monkeypatch):
    """点完头像返回评论区后，下一轮先展开一条折叠回复，再挑下一个头像"""
    import numpy as np
    from PIL import Image

    td = tempfile.TemporaryDirectory()
    shot = str(Path(td.name) / "dy_comments.png")
    full = np.full((1898, 3024, 3), 24, dtype=np.uint8)
    Image.fromarray(full).save(shot)
    crop = np.full((1898, 908, 3), 24, dtype=np.uint8)
    crop[492:494, 176:228] = 120
    crop[483:505, 247:383] = 150
    crop_path = str(Path(td.name) / "crop.png")
    Image.fromarray(crop).save(crop_path)

    w, vlm, browser, _ = make_worker()
    clicks = []
    w._click = lambda x, y, desc: clicks.append(desc)
    w._crop = lambda s, ratio: (crop_path, 2116, 0)
    w._detect_comment_avatars = lambda path: []
    vlm.recognize_douyin_comments.return_value = {
        "comments": [{"username": "target", "avatar_center": [880, 300]}]
    }
    w._expand_before_next_avatar = True

    w._action_pick_commenter(shot)
    assert clicks == ["展开评论回复"], clicks
    assert w._expand_before_next_avatar is True  # 保持展开阶段，继续找下一条展开链接
    assert w._pending_user == ""

    # 同一链接点击后画面未变化 → 退出展开阶段，正常挑头像（点完头像重新置展开标志）
    w._action_pick_commenter(shot)
    assert w._pending_user == "target"
    assert "点击头像-target" in clicks
    assert w._expand_before_next_avatar is True
    td.cleanup()


def test_expand_all_replies_before_next_avatar(monkeypatch):
    """连续展开阶段：逐条点开不同用户下面的展开链接，直到无链接才去点头像"""
    import numpy as np
    from PIL import Image

    td = tempfile.TemporaryDirectory()
    shot = str(Path(td.name) / "dy_comments.png")
    Image.fromarray(np.full((1898, 3024, 3), 24, dtype=np.uint8)).save(shot)

    def make_crop(y: int) -> str:
        crop = np.full((1898, 908, 3), 24, dtype=np.uint8)
        if y:
            crop[y:y + 2, 176:228] = 120
            crop[y - 9:y + 13, 247:383] = 150
        path = str(Path(td.name) / f"crop_{y}.png")
        Image.fromarray(crop).save(path)
        return path

    crops = [make_crop(492), make_crop(900), make_crop(0)]
    w, vlm, browser, _ = make_worker()
    clicks = []
    w._click = lambda x, y, desc: clicks.append(desc)
    w._crop = lambda s, ratio: (crops.pop(0), 2116, 0)
    w._detect_comment_avatars = lambda path: []
    vlm.recognize_douyin_comments.return_value = {
        "comments": [{"username": "target", "avatar_center": [880, 300]}]
    }
    w._expand_before_next_avatar = True

    w._action_pick_commenter(shot)
    assert clicks == ["展开评论回复"] and w._expand_before_next_avatar is True
    w._action_pick_commenter(shot)
    assert clicks == ["展开评论回复", "展开评论回复"] and w._expand_before_next_avatar is True
    w._action_pick_commenter(shot)
    assert w._pending_user == "target"
    assert "点击头像-target" in clicks
    assert w._expand_before_next_avatar is True
    td.cleanup()


def test_inbox_rejects_vlm_coord_above_first_row(monkeypatch):
    """VLM 把搜索栏坐标当成会话行时拒绝点击"""
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (3024, 1898), (37, 38, 49))
    ImageDraw.Draw(img).rounded_rectangle((2346, 244, 2884, 306), radius=30, fill=(70, 71, 80))
    td = tempfile.TemporaryDirectory()
    path = Path(td.name) / "inbox.png"
    img.save(path)

    w, vlm, browser, _ = make_worker(state_seq=["dm"])
    browser.take_douyin_screenshot.return_value = str(path)
    w._pending_user = "target"
    w.wait["inbox_settle"] = 0.8
    vlm.find_douyin_conversation.return_value = {"found": True, "center": [2712, 300]}
    monkeypatch.setattr(dw.time, "sleep", lambda s: None)

    w._action_send_dm(str(path), "target")
    assert not any(
        "会话" in (c.kwargs.get("description") or "")
        for c in w.action.click.call_args_list
    ), "首行(y=400)之上的坐标应拒绝"
    td.cleanup()


def test_wait_for_search_results_waits_in_place(monkeypatch):
    """弱网时搜索结果未加载出来，原地轮询等待，不直接交回主流程"""
    w, vlm, browser, _ = make_worker()
    w.wait["after_open_comments"] = 2.0
    shots = ["/tmp/loading1.png", "/tmp/loading2.png", "/tmp/loaded.png"]
    browser.take_douyin_screenshot.side_effect = shots
    monkeypatch.setattr(dw.time, "sleep", lambda s: None)
    monkeypatch.setattr(
        w, "_detect_search_first_video",
        MagicMock(side_effect=[None, None, (331, 687)]),
    )

    got = w._wait_for_search_results()
    assert got == "/tmp/loaded.png"
    assert w._detect_search_first_video.call_count == 3


def test_inbox_locate_twice_fails_moves_on(monkeypatch):
    """消息列表连续两次定位不到目标会话时放弃该用户，不再卡到 15 步熔断"""
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (3024, 1898), (37, 38, 49))
    ImageDraw.Draw(img).rounded_rectangle((2346, 244, 2884, 306), radius=30, fill=(70, 71, 80))
    td = tempfile.TemporaryDirectory()
    path = Path(td.name) / "inbox.png"
    img.save(path)

    w, vlm, browser, _ = make_worker(state_seq=["dm"])
    browser.take_douyin_screenshot.return_value = str(path)
    w._pending_user = "target"
    w.wait["inbox_settle"] = 0.8
    vlm.find_douyin_conversation.return_value = {"found": False, "center": None}
    monkeypatch.setattr(dw.time, "sleep", lambda s: None)

    for _ in range(2):
        w._action_send_dm(str(path), "target")
    assert not any(
        "会话" in (c.kwargs.get("description") or "")
        for c in w.action.click.call_args_list
    )
    assert w._after_send is True
    assert w._pending_user == ""
    assert w._inbox_locate_failures == 0
    assert w._stats["failed_skipped"] == 1
    td.cleanup()


def test_detect_comment_avatars_shifted_and_indented_columns():
    """头像列随评论面板右移、展开回复出现缩进列时仍能检出，且不把底部输入框当头像"""
    import numpy as np
    from PIL import Image, ImageDraw

    crop = Image.new("RGB", (908, 1898), (28, 30, 40))
    draw = ImageDraw.Draw(crop)
    # 主评论头像列（实测 x≈118，面板右移时整列可漂到 x≈210）
    for cy in (382, 618, 853, 1088):
        draw.ellipse((86, cy - 31, 149, cy + 31), fill=(120, 140, 160))
    # 展开回复后的缩进头像列（约右移 90px）
    for cy in (740, 975):
        draw.ellipse((178, cy - 31, 241, cy + 31), fill=(160, 110, 90))
    # 底部输入框误检块：单块、偏左、不成列
    draw.rectangle((90, 1780, 185, 1824), fill=(70, 71, 80))

    got = DouyinWorker._detect_comment_avatars_arr(None, np.asarray(crop))
    ys = [y for _x, y in got]
    assert len(got) == 6
    assert all(y < 1700 for y in ys)
    assert sum(abs(x - 118) <= 8 for x, _ in got) == 4
    assert sum(abs(x - 210) <= 8 for x, _ in got) == 2


def test_detect_comment_avatars_excludes_ai_action_column():
    """新版侧栏的 AI 图标位于评论面板左侧浅色操作栏，不能被当成评论头像点击"""
    import numpy as np
    from PIL import Image, ImageDraw

    crop = Image.new("RGB", (908, 1674), (30, 32, 40))
    draw = ImageDraw.Draw(crop)
    # 操作栏与视频底色为浅棕色，评论面板从 x≈180 开始
    draw.rectangle((0, 0, 180, 1674), fill=(150, 110, 85))
    draw.rounded_rectangle((52, 524, 106, 574), radius=12, fill=(210, 205, 195))
    # 真实评论头像列：约 91x91，与 AI 图标同高度也有一个
    for cy, color in ((235, (210, 180, 60)), (558, (170, 190, 210)),
                      (880, (90, 100, 130)), (1195, (160, 120, 90))):
        draw.ellipse((198, cy - 45, 289, cy + 45), fill=color)

    got = DouyinWorker._detect_comment_avatars_arr(None, np.asarray(crop))
    assert len(got) == 4
    assert all(230 <= x <= 256 for x, _ in got), got
    assert [y for _x, y in got] == [235, 558, 880, 1195]

    # 左侧亮度边界不明显时，仍要靠最小尺寸排除 54x50 的 AI 图标
    dark = Image.new("RGB", (908, 1674), (30, 32, 40))
    ddark = ImageDraw.Draw(dark)
    ddark.rounded_rectangle((52, 524, 106, 574), radius=12, fill=(210, 205, 195))
    for cy, color in ((235, (210, 180, 60)), (558, (170, 190, 210)),
                      (880, (90, 100, 130)), (1195, (160, 120, 90))):
        ddark.ellipse((198, cy - 45, 289, cy + 45), fill=color)
    got_dark = DouyinWorker._detect_comment_avatars_arr(None, np.asarray(dark))
    assert len(got_dark) == 4
    assert all(230 <= x <= 256 for x, _ in got_dark), got_dark


def test_expand_link_vlm_fallback_rejects_ai_panel_coordinate(monkeypatch):
    """VLM 把 AI 回答区误报成展开链接时，必须拒绝点击而不是打开 AI 面板"""
    from PIL import Image

    crop = tempfile.TemporaryDirectory()
    crop_path = Path(crop.name) / "crop.png"
    Image.new("RGB", (908, 1674), (30, 32, 40)).save(crop_path)

    w, vlm, _, _ = make_worker()
    monkeypatch.setattr(w, "_detect_comment_avatars_arr", lambda arr: [])
    monkeypatch.setattr(w, "_detect_comment_expand_links_arr", lambda arr, avatars: [])
    vlm.find_douyin_element.return_value = {"found": True, "center": [2640, 320]}
    clicks = []
    w._click = lambda x, y, desc: clicks.append((x, y, desc))

    assert w._try_expand_replies("/tmp/dy.png", [549], str(crop_path), 2116, 0) is False
    assert clicks == []
    crop.cleanup()


def test_dm_panel_classification_needs_combined_signature():
    """私信面板必须同时有返回箭头 + 标题栏 X，单独输入条或顶部 X 都不判 dm"""
    import numpy as np
    from PIL import Image, ImageDraw

    def base():
        img = Image.new("RGB", (3024, 1898), (37, 38, 49))
        draw = ImageDraw.Draw(img)
        draw.rounded_rectangle((2345, 1760, 2960, 1848), radius=40, fill=(70, 71, 80))
        draw.ellipse((2883, 1775, 2936, 1828), fill=(119, 70, 83))
        return img, draw

    w, *_ = make_worker()
    img, _d = base()
    assert w._classify_pixel_state_arr(np.asarray(img)) != "dm"

    # 评论区/主页右上角 X（y≈47，0.025h）不算私信标题栏 X
    img, d = base()
    d.line((2955, 38, 2975, 58), fill=(150, 150, 150), width=4)
    d.line((2955, 58, 2975, 38), fill=(150, 150, 150), width=4)
    assert w._classify_pixel_state_arr(np.asarray(img)) != "dm"

    # 组合特征齐全才判 dm
    img, d = base()
    _draw_dm_panel_signature(d)
    assert w._classify_pixel_state_arr(np.asarray(img)) == "dm"


def test_profile_action_pair_not_misclassified_as_dm_inbox():
    """主页右上「关注+私信」按钮即使落入消息搜索条 RGB/尺寸，也必须判 profile"""
    import numpy as np

    arr = np.full((1674, 3024, 3), (28, 33, 46), dtype=np.uint8)
    arr[156:256, 2100:2290] = (234, 68, 90)   # 红色关注按钮
    arr[156:256, 2298:2678] = (70, 71, 80)    # 灰色私信按钮

    w, *_ = make_worker()
    assert w._detect_dm_inbox_arr(arr) is not None  # 旧逻辑确实会命中搜索条条件
    assert w._classify_pixel_state_arr(arr) == "profile"


def test_dm_close_x_excludes_top_pin():
    """顶部置顶图钉不能当成私信面板关闭 X，必须命中标题栏高度区间"""
    import numpy as np

    arr = np.full((1674, 3024, 3), (30, 32, 40), dtype=np.uint8)
    arr[47:67, 2935:2955] = (220, 220, 220)   # 顶部置顶图钉
    arr[128:148, 2970:2990] = (220, 220, 220)  # 标题栏关闭 X

    w, *_ = make_worker()
    pos = w._detect_dm_close_x_arr(arr)
    assert pos is not None
    assert abs(pos[0] - 2980) <= 10 and 120 <= pos[1] <= 155


def test_close_dm_vlm_fallback_rejects_top_pin(monkeypatch):
    """关闭私信时 VLM 若返回顶部图钉坐标，降级 Esc，不点击图钉"""
    from PIL import Image

    td = tempfile.TemporaryDirectory()
    shot = str(Path(td.name) / "dm.png")
    Image.new("RGB", (3024, 1674), (30, 32, 40)).save(shot)

    w, vlm, _, _ = make_worker()
    monkeypatch.setattr(w, "_detect_dm_close_x", lambda s: None)
    monkeypatch.setattr(w, "_verify_state", lambda *a, **k: True)
    vlm.find_douyin_element.return_value = {"found": True, "center": [2945, 57]}
    clicks = []
    keys = []
    w._click = lambda x, y, desc: clicks.append((x, y, desc))
    monkeypatch.setattr(w.action, "press_key", lambda desc, **kw: keys.append(desc))

    w._action_close_dm(shot)
    assert clicks == []
    assert any("esc" in k for k in keys)
    td.cleanup()


def test_verify_dm_recipient_allows_truncated_but_blocks_different(monkeypatch):
    """面板昵称截断/未读到时依靠已定位的会话行放行；明确不同昵称才拦截"""
    w, vlm, _, _ = make_worker()
    w._crop = lambda shot, ratio: (shot, 0, 0)
    vlm.detect_douyin_state.side_effect = None

    vlm.detect_douyin_state.return_value = {"state": "dm", "username": ""}
    assert w._verify_dm_recipient("/tmp/dy.png", "目标", allow_unknown=False) == (True, "")

    vlm.detect_douyin_state.return_value = {"state": "dm", "username": "1234567890"}
    assert w._verify_dm_recipient("/tmp/dy.png", "目标", allow_unknown=False) == (True, "1234567890")

    vlm.detect_douyin_state.return_value = {"state": "dm", "username": "广深➕格泰..."}
    assert w._verify_dm_recipient(
        "/tmp/dy.png", "广深➕格泰主理人50➕", allow_unknown=False
    ) == (True, "广深➕格泰...")

    vlm.detect_douyin_state.return_value = {"state": "dm", "username": "别人"}
    assert w._verify_dm_recipient("/tmp/dy.png", "目标", allow_unknown=False) == (False, "别人")

    vlm.detect_douyin_state.return_value = {"state": "dm", "username": "目标"}
    assert w._verify_dm_recipient("/tmp/dy.png", "目标", allow_unknown=False) == (True, "目标")


def test_action_send_dm_scrolls_inbox_to_find_older_conversation(monkeypatch):
    """目标历史会话在列表下方时，向下滚动消息列表找到后再点，不盲点第一行"""
    from PIL import Image

    class _Clock:
        t = 0.0

        def monotonic(self):
            self.t += 0.5
            return self.t

        def sleep(self, _seconds):
            pass

    td = tempfile.TemporaryDirectory()
    shot = str(Path(td.name) / "inbox.png")
    Image.new("RGB", (3024, 1674), (30, 32, 40)).save(shot)

    w, vlm, browser, _ = make_worker(state_seq=["dm"])
    w.wait["inbox_settle"] = 0.1
    w._detect_dm_input_send = lambda s: (None, None)
    w._detect_dm_inbox = lambda s: (2500, 600)
    w._verify_state = lambda *a, **k: True
    browser.take_douyin_screenshot.return_value = shot
    monkeypatch.setattr(dw, "time", _Clock())
    monkeypatch.setattr(
        vlm, "find_douyin_conversation",
        lambda s, target, crop_ratio=None: (
            {"found": True, "center": [2500, 900]}
            if w.action.scroll.call_count > 0 else {"found": False}
        ),
    )
    clicks = []
    w._click = lambda x, y, desc: clicks.append((x, y, desc))

    w._action_send_dm(shot, "历史用户")

    assert w.action.scroll.call_count == 1
    assert w.action.scroll.call_args.args[0] < 0
    assert clicks == [(2500, 900, "点击目标用户会话")]
    assert w._from_inbox is True
    td.cleanup()


def test_action_send_dm_searches_inbox_before_scrolling(monkeypatch):
    """目标不在可见列表时，先用消息搜索框按昵称查找，命中则直接打开会话"""
    from PIL import Image, ImageDraw

    class _Clock:
        t = 0.0

        def monotonic(self):
            self.t += 0.5
            return self.t

        def sleep(self, _seconds):
            pass

    td = tempfile.TemporaryDirectory()
    shot = str(Path(td.name) / "inbox.png")
    img = Image.new("RGB", (3024, 1674), (30, 32, 40))
    ImageDraw.Draw(img).rectangle((2300, 160, 2700, 220), fill=(70, 71, 80))
    img.save(shot)

    w, vlm, browser, _ = make_worker(state_seq=["dm"])
    w.wait["inbox_settle"] = 0.1
    w._detect_dm_input_send = lambda s: (None, None)
    w._verify_state = lambda *a, **k: True
    browser.take_douyin_screenshot.return_value = shot
    monkeypatch.setattr(dw, "time", _Clock())
    monkeypatch.setattr(
        vlm, "find_douyin_conversation",
        lambda s, target, crop_ratio=None: (
            {"found": True, "center": [2500, 420]}
            if w.action.type_chinese.call_count > 0 else {"found": False}
        ),
    )
    clicks = []
    w._click = lambda x, y, desc: clicks.append((x, y, desc))

    w._action_send_dm(shot, "历史用户")

    assert w.action.type_chinese.call_args.args[0] == "历史用户"
    assert w.action.scroll.call_count == 0
    assert w.action.hotkey.call_count == 0
    assert (2500, 420, "点击目标用户会话") in clicks
    td.cleanup()


def test_action_send_dm_clears_inbox_search_when_no_result(monkeypatch):
    """搜索无结果时清空搜索词，再回退滚动查找，避免污染下一轮列表"""
    from PIL import Image, ImageDraw

    class _Clock:
        t = 0.0

        def monotonic(self):
            self.t += 0.5
            return self.t

        def sleep(self, _seconds):
            pass

    td = tempfile.TemporaryDirectory()
    shot = str(Path(td.name) / "inbox.png")
    img = Image.new("RGB", (3024, 1674), (30, 32, 40))
    ImageDraw.Draw(img).rectangle((2300, 160, 2700, 220), fill=(70, 71, 80))
    img.save(shot)

    w, vlm, browser, _ = make_worker(state_seq=["dm"])
    w.wait["inbox_settle"] = 0.1
    w._detect_dm_input_send = lambda s: (None, None)
    w._verify_state = lambda *a, **k: True
    browser.take_douyin_screenshot.return_value = shot
    monkeypatch.setattr(dw, "time", _Clock())
    monkeypatch.setattr(
        vlm, "find_douyin_conversation",
        lambda s, target, crop_ratio=None: {"found": False},
    )

    w._action_send_dm(shot, "历史用户")

    assert w.action.type_chinese.call_count == 1
    assert w.action.hotkey.call_count == 1
    assert w.action.scroll.call_count == 3
    assert any(
        "清空消息搜索词" in (c.kwargs.get("description") or (c.args[0] if c.args else ""))
        for c in w.action.press_key.call_args_list
    )
    td.cleanup()


def test_verify_state_rechecks_before_recovery(monkeypatch):
    """切换超时后先重截复核（像素 + VLM），确认未到目标页才触发误点纠正"""
    from PIL import Image, ImageDraw

    comments = Image.new("RGB", (3024, 1898), (28, 28, 40))
    cd = ImageDraw.Draw(comments)
    cd.rectangle((2186, 206, 2243, 208), fill=(254, 44, 85))
    for cy in (396, 691, 983):
        cd.ellipse((2195, cy - 43, 2281, cy + 43), fill=(120, 120, 120))
    comments_path = Path(tempfile.gettempdir()) / "dy_verify_comments.png"
    comments.save(comments_path)
    feed = Image.new("RGB", (3024, 1898), (150, 170, 200))
    feed_path = Path(tempfile.gettempdir()) / "dy_verify_feed.png"
    feed.save(feed_path)

    w, vlm, browser, _ = make_worker(state_seq=["comments", "feed"])
    w.wait["after_open_comments"] = 0.2
    monkeypatch.setattr(dw.time, "sleep", lambda s: None)
    monkeypatch.setattr(w, "_wait_for", lambda *a, **k: False)
    recoveries = []
    monkeypatch.setattr(
        w, "_recover_to_safe_state",
        lambda shot, reason: recoveries.append(reason) or False,
    )

    # 1) 超时后重截已是评论区 → 像素复核命中，不纠正
    browser.take_douyin_screenshot.return_value = str(comments_path)
    assert w._verify_state({"comments"}, "after_open_comments", "打开评论区") is True
    assert recoveries == []

    # 2) 重截仍像 feed，但 VLM 确认已进评论区 → 不纠正
    browser.take_douyin_screenshot.return_value = str(feed_path)
    assert w._verify_state({"comments"}, "after_open_comments", "打开评论区") is True
    assert recoveries == []

    # 3) 像素 + VLM 都不是评论区 → 才触发纠正
    assert w._verify_state({"comments"}, "after_open_comments", "打开评论区") is False
    assert len(recoveries) == 1


def test_detect_dm_send_failure_exclamation():
    """蓝色气泡左侧红色感叹号圆 = 发送失败；普通气泡或关注按钮不误报"""
    import numpy as np
    from PIL import Image, ImageDraw

    w, *_ = make_worker()
    img = Image.new("RGB", (3024, 1898), (37, 38, 49))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((2300, 700, 2450, 790), radius=20, fill=(75, 151, 243))
    assert w._detect_dm_send_failure_arr(np.asarray(img)) is False
    d.ellipse((2266, 725, 2294, 753), fill=(237, 77, 101))
    d.ellipse((2276, 731, 2284, 747), fill=(37, 38, 49))  # 感叹号笔画
    assert w._detect_dm_send_failure_arr(np.asarray(img)) is True

    # 单独的红色关注按钮不算发送失败
    img2 = Image.new("RGB", (3024, 1898), (28, 33, 46))
    ImageDraw.Draw(img2).rounded_rectangle(
        (2522, 316, 2771, 381), radius=33, fill=(234, 68, 90),
    )
    assert w._detect_dm_send_failure_arr(np.asarray(img2)) is False


def test_dm_send_failure_not_counted_as_sent(monkeypatch):
    """发送后出现红色感叹号：记 failed_skipped，不记成功、不写消息库"""
    from PIL import Image, ImageDraw

    fail = Image.new("RGB", (3024, 1898), (37, 38, 49))
    fd = ImageDraw.Draw(fail)
    fd.rounded_rectangle((2345, 1760, 2960, 1848), radius=40, fill=(70, 71, 80))
    fd.ellipse((2883, 1775, 2936, 1828), fill=(119, 70, 83))
    _draw_dm_panel_signature(fd)
    fd.rounded_rectangle((2400, 700, 2550, 790), radius=20, fill=(75, 151, 243))
    fd.ellipse((2366, 725, 2394, 753), fill=(237, 77, 101))
    fail_path = Path(tempfile.gettempdir()) / "dy_send_failed.png"
    fail.save(fail_path)

    w, vlm, browser, _ = make_worker(state_seq=["dm"])
    browser.take_douyin_screenshot.return_value = str(fail_path)
    w._pending_user = "koi"
    w._from_inbox = False
    w._current_click_event_id = 42
    recorded = []
    monkeypatch.setattr(dw, "record_douyin_message", lambda *a, **k: recorded.append(a) or 1)
    updates = []
    monkeypatch.setattr(dw, "update_douyin_click_result", lambda *a, **k: updates.append((a, k)))

    w._run_real_iteration(1)
    assert recorded == []
    assert w._stats["total_applied"] == 0
    assert w._stats["failed_skipped"] == 1
    assert w._after_send is True
    assert any("发送失败" in d["reason"] for d in w._decisions)
    assert updates and updates[0][0][1] == "failed"


def test_detect_top_search_box_arr():
    """顶部搜索框用像素直接定位，避免远程 VLM 超时导致鼠标长时间不动"""
    import numpy as np
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (3024, 1898), (22, 24, 34))
    ImageDraw.Draw(img).rounded_rectangle(
        (1000, 16, 1990, 96), radius=40, fill=(57, 58, 67),
    )
    got = DouyinWorker._detect_top_search_box_arr(np.asarray(img))
    assert got is not None
    assert abs(got[0] - 1495) <= 20 and abs(got[1] - 56) <= 10


def test_feed_pixel_shortcut_skips_vlm_on_open_comments(monkeypatch):
    """搜索打开视频后靠右侧评论图标直判 feed，不回退远端 VLM 卡在详情页"""
    from PIL import Image

    td = tempfile.TemporaryDirectory()
    shot = str(Path(td.name) / "dy_feed.png")
    Image.new("RGB", (600, 400), (24, 24, 24)).save(shot)
    w, vlm, browser, _ = make_worker()
    browser.take_douyin_screenshot.return_value = shot
    w._detect_feed_comment_icon = lambda s: (2931, 1247)
    clicks = []
    w._click = lambda x, y, desc: clicks.append(desc)
    w._verify_state = lambda *a, **k: True

    w._run_real_iteration(1)
    assert w._last_state == "feed"
    assert vlm.detect_douyin_state.call_count == 0
    assert "打开评论区" in clicks
    td.cleanup()


def test_vlm_stop_check_aborts_retries(monkeypatch):
    """停止请求立即中止 VLM 超时重试链，不再空等单次 20s 的多轮超时"""
    from app.core.vlm import VLMEngine

    engine = VLMEngine({"mode": "remote", "timeout": 30, "max_retries": 5})
    calls = []

    def boom(*a, **k):
        calls.append(1)
        raise RuntimeError("Read timed out")

    monkeypatch.setattr(engine, "_call_vlm", boom)
    engine.stop_check = lambda: True
    assert "error" in engine._call_with_retry("/tmp/x.png", "p")
    assert calls == []  # 调用前就检查，已停止则不再发请求

    calls.clear()
    engine.stop_check = lambda: len(calls) >= 1
    assert "error" in engine._call_with_retry("/tmp/x.png", "p")
    assert len(calls) == 1  # 第一次超时后立即放弃后续重试


def test_recognize_comments_limits_image_width(monkeypatch):
    """评论识别限宽，降低 DeepSeek 多模态冷请求长尾"""
    from app.core.vlm import COMMENTS_MAX_WIDTH, VLMEngine

    engine = VLMEngine({"mode": "remote", "timeout": 20, "max_retries": 3})
    seen = {}

    def fake_call(path, prompt, max_width=None):
        seen["max_width"] = max_width
        return {"comments": []}

    monkeypatch.setattr(engine, "_call_with_retry", fake_call)
    engine.recognize_douyin_comments("/tmp/comments.png")
    assert seen["max_width"] == COMMENTS_MAX_WIDTH == 1200


def test_user_flow_log_contains_nickname_button_decision_message(caplog):
    """操作流水日志完整展示昵称、点击按钮、判断结果、私信内容与最终结果"""
    import logging

    w, _, _, _ = make_worker()
    with caplog.at_level(logging.INFO, logger="app.core.douyin_worker"):
        w._flow_start("峰爸", "评论头像(210,443)", "你好")
        w._flow_add(judgment="主页身份校验通过", button="私信按钮(2900,300)")
        w._flow_add(judgment="发送后无红色感叹号", result="已发送")
    flow_lines = [r.message for r in caplog.records if "[流水]" in r.message]
    assert len(flow_lines) == 3
    last = flow_lines[-1]
    assert "用户=「峰爸」" in last
    assert "评论头像(210,443) → 私信按钮(2900,300)" in last
    assert "主页身份校验通过；发送后无红色感叹号" in last
    assert "私信=你好" in last
    assert "结果=已发送" in last


def test_vlm_recognize_numbered_avatars_filters_invalid(monkeypatch):
    """编号头像识别只保留有效编号与非空昵称，失败时返回 error"""
    from app.core.vlm import VLMEngine

    engine = object.__new__(VLMEngine)
    engine.mode = "remote"
    monkeypatch.setattr(
        engine, "_call_with_retry",
        lambda *a, **k: {"avatars": [
            {"index": "1", "username": "He越越", "comment_text": "好评"},
            {"index": 2, "username": "   "},
            {"index": 9, "username": "越界"},
            {"index": 3, "username": "辰辰"},
        ]},
    )
    got = engine.recognize_numbered_avatars("/tmp/dy_avatar_labels.png", 3)
    assert got["avatars"] == [
        {"index": 1, "username": "He越越", "comment_text": "好评"},
        {"index": 3, "username": "辰辰", "comment_text": ""},
    ]


def test_annotate_comment_avatars_and_numbered_mapping(tmp_path: Path):
    """编号标记画在像素头像右上角，编号→昵称映射转换为确定性像素坐标"""
    import numpy as np
    from PIL import Image

    crop_path = tmp_path / "crop.png"
    Image.fromarray(np.full((1674, 908, 3), 30, dtype=np.uint8)).save(crop_path)
    avatars = [(100, 755), (100, 1128), (243, 1463)]
    out_path = DouyinWorker._annotate_comment_avatars(
        str(crop_path), avatars, str(tmp_path / "labeled.png")
    )
    with Image.open(out_path) as img:
        assert img.size == (908, 1674)
        # 编号 1 的红底圆应出现在第一个头像右上角
        assert img.getpixel((116, 737))[:2] == (220, 40)

    comments = DouyinWorker._numbered_avatar_comments(
        {"avatars": [
            {"index": 1, "username": "He越越"},
            {"index": 2, "username": "辰辰"},
            {"index": 3, "username": "奶罐"},
            {"index": 8, "username": "无效"},
        ]},
        avatars,
    )
    assert [c["username"] for c in comments] == ["He越越", "辰辰", "奶罐"]
    assert [c["avatar_center"] for c in comments] == [
        [100, 755], [100, 1128], [243, 1463]
    ]
    assert all(c["_pixel_avatar"] is True for c in comments)


def test_action_pick_commenter_uses_numbered_pixel_centers(monkeypatch, tmp_path: Path):
    """展开后 VLM 旧坐标漂移时，编号映射仍按像素圆心点击所有新露出的头像"""
    import numpy as np
    from PIL import Image

    crop_path = tmp_path / "crop.png"
    Image.fromarray(np.full((1674, 908, 3), 30, dtype=np.uint8)).save(crop_path)
    avatars = [(100, 755), (100, 1128), (100, 1463)]

    w, vlm, browser, _ = make_worker(dry_run=True)
    monkeypatch.setattr(w, "_wait_for_comments_loaded", lambda s: s)
    monkeypatch.setattr(w, "_crop", lambda s, ratio: (str(crop_path), 2116, 0))
    monkeypatch.setattr(w, "_detect_comment_avatars", lambda path: avatars)
    monkeypatch.setattr(w, "_verify_state", lambda *a, **k: True)
    vlm.recognize_numbered_avatars.side_effect = None
    vlm.recognize_numbered_avatars.return_value = {"avatars": [
        {"index": 1, "username": "He越越"},
        {"index": 2, "username": "辰辰"},
        {"index": 3, "username": "奶罐"},
    ]}
    vlm.recognize_douyin_comments.side_effect = AssertionError("不应回退旧坐标识别")
    clicks = []
    processed: set[str] = set()
    w._click = lambda x, y, desc: clicks.append((x, y, desc))
    monkeypatch.setattr(
        dw, "is_douyin_user_messaged_recently",
        lambda name, days, account=None: name in processed,
    )

    for _ in range(3):
        w._action_pick_commenter(str(crop_path))
        processed.add(w._pending_user)

    assert clicks == [
        (2216, 755, "点击头像-He越越"),
        (2216, 1128, "点击头像-辰辰"),
        (2216, 1463, "点击头像-奶罐"),
    ]
    assert vlm.recognize_douyin_comments.call_count == 0


def test_expand_links_drop_isolated_false_positive_column(monkeypatch):
    """同屏出现 2 个同列真实展开链接时，剔除偏离该列的孤立假链接"""
    import numpy as np

    crop = np.full((1674, 908, 3), 24, dtype=np.uint8)
    for y in (542, 864):
        crop[y:y + 3, 308:365] = 120
        crop[y - 12:y + 13, 385:560] = 150
    # 操作行假链接：x 偏离真实展开列 20px 以上
    crop[320:323, 355:412] = 120
    crop[308:333, 430:620] = 150

    links = DouyinWorker._detect_comment_expand_links_arr(None, crop)
    assert len(links) == 2
    assert [y for _x, y in links] == [542, 864]


def test_try_expand_replies_tries_next_candidate_after_no_change(monkeypatch, tmp_path: Path):
    """首个假链接点击无效后，继续尝试同屏下一个真实展开链接而非直接滚动"""
    import numpy as np
    from PIL import Image

    crop = np.full((1674, 908, 3), 24, dtype=np.uint8)
    for y in (500, 800):
        crop[y:y + 3, 308:365] = 120
        crop[y - 12:y + 13, 385:560] = 150
    crop_path = tmp_path / "crop.png"
    Image.fromarray(crop).save(crop_path)

    w, _vlm, browser, _ = make_worker()
    monkeypatch.setattr(w, "_wait", lambda _key: None)
    monkeypatch.setattr(
        browser, "douyin_screenshot_to_screen", lambda x, y: (x + 2116, y)
    )
    clicks = []
    w._click = lambda x, y, desc: clicks.append((x, y, desc))

    assert w._try_expand_replies("/tmp/dy.png", [100, 200], str(crop_path), 2116, 0,
                                 allow_vlm_fallback=False) is True
    assert w._try_expand_replies("/tmp/dy.png", [100, 200], str(crop_path), 2116, 0,
                                 allow_vlm_fallback=False) is True
    assert w._try_expand_replies("/tmp/dy.png", [100, 200], str(crop_path), 2116, 0,
                                 allow_vlm_fallback=False) is False
    assert [y for _x, y, _d in clicks] == [500, 800]


def test_profile_and_inbox_split_uses_dynamic_anchor(monkeypatch, tmp_path: Path):
    """主页与消息列表并排时按搜索条锚点收缩主页区域，并判为已进入私信列表"""
    import numpy as np
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (3024, 1674), (30, 32, 45))
    d = ImageDraw.Draw(img)
    # 右侧消息列表搜索条（锚点），主页按钮因面板并排而左移
    d.rectangle((2300, 160, 2700, 220), fill=(70, 71, 80))
    d.rounded_rectangle((1900, 200, 2090, 270), radius=30, fill=(234, 68, 90))
    d.rounded_rectangle((2100, 200, 2260, 270), radius=30, fill=(109, 111, 117))
    arr = np.asarray(img)
    path = tmp_path / "split.png"
    img.save(path)

    w, vlm, browser, _ = make_worker()
    assert w._profile_area_right(arr) == 2300
    bx0, by0, bx1, by1 = w._profile_top_action_bounds(arr)
    assert bx1 == 2300 and bx0 < 1900 and by0 <= 200 <= by1
    assert w._has_profile_action_pair_arr(arr) is True
    assert w._detect_profile_dm_button_arr(arr) == (2180, 235)
    assert w._classify_pixel_state_arr(arr) == "dm_inbox"

    w._pending_user = "目标"
    w._verify_state = lambda *a, **k: True
    monkeypatch.setattr(browser, "douyin_screenshot_to_screen", lambda x, y: (x, y))
    clicks = []
    w._click = lambda x, y, desc: clicks.append((x, y, desc))
    w._action_on_profile(str(path), "目标")
    assert clicks == [(2180, 235, "点击私信按钮")]


def test_duplicate_avatar_indices_groups_self_replies():
    """同屏相同头像（自评/自己回复自己）按缩略图像素比对归组"""
    import numpy as np
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (908, 1674), (30, 32, 40))
    d = ImageDraw.Draw(img)
    for cx, cy in ((100, 260), (190, 600), (100, 940)):
        d.ellipse((cx - 40, cy - 40, cx + 40, cy + 40), fill=(200, 120, 40))
        d.rectangle((cx - 15, cy - 15, cx + 15, cy + 15), fill=(70, 40, 20))
    arr = np.asarray(img)
    avatars = [(100, 260), (190, 600), (100, 940)]
    assert DouyinWorker._duplicate_avatar_indices(arr, avatars) == {0, 1, 2}


def test_action_pick_commenter_skips_self_reply_chain(monkeypatch, tmp_path: Path):
    """主评论与多名回复头像/昵称相同时，全部跳过不点击"""
    import numpy as np
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (908, 1674), (30, 32, 40))
    d = ImageDraw.Draw(img)
    avatars = [(100, 260), (190, 600), (190, 940)]
    for ax, ay in avatars:
        d.ellipse((ax - 40, ay - 40, ax + 40, ay + 40), fill=(200, 120, 40))
    crop_path = tmp_path / "crop.png"
    img.save(crop_path)

    w, vlm, browser, _ = make_worker(dry_run=True)
    monkeypatch.setattr(w, "_wait_for_comments_loaded", lambda s: s)
    monkeypatch.setattr(w, "_crop", lambda s, ratio: (str(crop_path), 2116, 0))
    monkeypatch.setattr(w, "_detect_comment_avatars", lambda path: avatars)
    monkeypatch.setattr(w, "_verify_state", lambda *a, **k: True)
    vlm.recognize_numbered_avatars.side_effect = None
    vlm.recognize_numbered_avatars.return_value = {"avatars": [
        {"index": 1, "username": "泡泡计划"},
        {"index": 2, "username": "泡泡计划"},
        {"index": 3, "username": "泡泡计划"},
    ]}
    vlm.recognize_douyin_comments.side_effect = AssertionError("不应回退旧坐标识别")
    clicks = []
    w._click = lambda x, y, desc: clicks.append((x, y, desc))

    w._action_pick_commenter(str(crop_path))

    assert clicks == []
    assert w._stats["duplicate_skipped"] == 3
    assert all(d["reason"] == "同屏自评/重复用户" for d in w._decisions)


def test_config_api_roundtrip_for_intent_and_profile_filters(monkeypatch):
    """后台保存意向/排除关键词与主页筛选开关后，GET 与 Worker 读取一致"""
    from fastapi.testclient import TestClient

    from app.main import app

    cfg = {
        "douyin": {
            "intent_keywords": ["想学", "怎么"],
            "exclude_intent_keywords": ["广告"],
            "intent_match_mode": "any",
            "profile_filter": {
                "works_enabled": True, "works_min": 20,
                "followers_enabled": True, "followers_min": 100,
                "video_date_enabled": True, "video_date_min": "2026-01-01",
            },
        }
    }
    store: dict = {}

    def fake_save(data: dict) -> Path:
        store.clear()
        store.update(data)
        return Path("/tmp/default.yaml")

    monkeypatch.setattr("app.api.config.load_default_config", lambda: dict(store))
    monkeypatch.setattr("app.api.config.save_default_config", fake_save)
    monkeypatch.setattr("app.services.config_service.load_default_config", lambda: dict(store))

    client = TestClient(app)
    assert client.put("/api/config", json={"app": {}}).status_code == 422
    assert client.put("/api/config", json=cfg).status_code == 200
    assert client.get("/api/config").json() == cfg

    w = DouyinWorker(vlm=MagicMock(), browser=MagicMock(), dry_run=True)
    assert w.intent_keywords == ["想学", "怎么"]
    assert w.exclude_intent_keywords == ["广告"]
    assert w.profile_filter["works_enabled"] is True
    assert w.profile_filter["followers_min"] == 100
    assert w.profile_filter["video_date_enabled"] is True


def test_action_send_dm_pre_send_dedup_blocks_repeat(monkeypatch):
    """发送前数据库去重命中时直接跳过，防止 pending_user 重复进入同一会话"""
    w, _vlm, _browser, _ = make_worker()
    monkeypatch.setattr(w, "_detect_dm_input_send", lambda s: ((2480, 1800), (2900, 1800)))
    monkeypatch.setattr(dw, "is_douyin_user_messaged_recently", lambda *a, **k: True)
    w._pending_user = "重复用户"

    w._action_send_dm("/tmp/dy.png", "重复用户")

    assert w.action.type_chinese.call_count == 0
    assert w._stats["duplicate_skipped"] == 1
    assert w._pending_user == ""


def test_detect_search_first_video_wide_multicolumn_with_black_corner():
    """大屏多列搜索页左上角是黑角时，仍按左侧背景锚点选第一张封面而非第三张"""
    import numpy as np

    arr = np.full((1674, 3024, 3), (22, 24, 31), dtype=np.uint8)
    arr[:5, :5] = 0  # 窗口圆角黑边
    arr[370:900, 60:600] = (160, 140, 120)     # 第一张卡片
    arr[370:900, 650:1100] = (140, 120, 100)   # 第二张卡片
    arr[370:900, 1250:1780] = (32, 34, 44)     # 未加载的深色占位卡

    w, *_ = make_worker()
    pos = w._detect_search_first_video_arr(arr)
    assert pos is not None
    assert 250 <= pos[0] <= 400 and 500 <= pos[1] <= 800


def test_vlm_find_search_first_video_accepts_tall_first_card(monkeypatch, tmp_path: Path):
    """VLM 左侧裁剪区覆盖高卡片时，接受第一张封面中心而不是判越界"""
    from PIL import Image

    shot = tmp_path / "grid.png"
    Image.new("RGB", (3024, 1674), (22, 24, 31)).save(shot)
    w, vlm, _browser, _ = make_worker()
    monkeypatch.setattr(
        vlm, "find_douyin_element",
        lambda s, desc, crop_ratio=None: {"found": True, "center": [539, 916]},
    )
    assert w._vlm_find_search_first_video(str(shot)) == (539, 916)


def _make_wide_search_arr():
    import numpy as np

    arr = np.full((1674, 3024, 3), (22, 24, 31), dtype=np.uint8)
    arr[:5, :5] = 0
    arr[370:1078, 68:572] = (160, 140, 120)     # 第一张
    arr[370:1078, 656:1192] = (140, 120, 100)   # 第二张
    arr[370:1078, 1250:1780] = (32, 34, 44)     # 深色占位（不应成为候选）
    arr[370:1078, 2424:2933] = (150, 130, 110)  # 右侧第五张（超过旧 35% 限制）
    return arr


def test_detect_search_cards_arr_and_annotate(tmp_path: Path):
    """动态检测全部候选卡片，不受列数或前 35% 限制，并可画红色编号"""
    from PIL import Image

    arr = _make_wide_search_arr()
    w, *_ = make_worker()
    cards = w._detect_search_cards_arr(arr)
    centers = [(l + r) // 2 for l, r, _t, _b in cards]
    assert len(cards) >= 3
    assert any(abs(cx - 320) <= 30 for cx in centers)
    assert any(cx > arr.shape[1] * 0.35 for cx in centers)

    shot = tmp_path / "search.png"
    Image.fromarray(arr).save(shot)
    labeled = w._annotate_search_cards(str(shot), cards, str(tmp_path / "labeled.png"))
    with Image.open(labeled) as img:
        lx, _rx, top, _bottom = cards[0]
        assert img.getpixel((lx + 26, top + 26))[:2] == (220, 40)


def test_vlm_recognize_numbered_search_card_parses(monkeypatch):
    """编号卡片 VLM 只接受有效编号，越界视为未选中"""
    from app.core.vlm import VLMEngine

    engine = object.__new__(VLMEngine)
    engine.mode = "remote"
    monkeypatch.setattr(engine, "_call_with_retry", lambda *a, **k: {"index": "2"})
    assert engine.recognize_numbered_search_card("/tmp/labeled.png", 3)["index"] == 2
    monkeypatch.setattr(engine, "_call_with_retry", lambda *a, **k: {"index": 9})
    assert engine.recognize_numbered_search_card("/tmp/labeled.png", 3)["index"] == 0


def test_locate_first_search_video_uses_numbered_vlm(tmp_path: Path, monkeypatch):
    """VLM 指定第 2 张卡片时点击其像素中心；重试排除失效候选"""
    from PIL import Image

    arr = _make_wide_search_arr()
    w, vlm, _browser, _ = make_worker()
    cards = w._detect_search_cards_arr(arr)
    shot = tmp_path / "search.png"
    Image.fromarray(arr).save(shot)
    monkeypatch.setattr(
        vlm, "recognize_numbered_search_card",
        lambda path, count: {"index": 2},
    )

    pos = w._locate_first_search_video(str(shot))
    assert pos == ((cards[1][0] + cards[1][1]) // 2, (cards[1][2] + cards[1][3]) // 2)

    pos2 = w._locate_first_search_video(str(shot), exclude=pos)
    remaining = [
        ((l + r) // 2, (t + b) // 2)
        for l, r, t, b in cards
        if ((l + r) // 2, (t + b) // 2) != pos
    ]
    assert pos2 != pos and pos2 in remaining


def test_effective_common_run_requires_meaningful_content():
    """有效连续片段要含汉字/字母/数字，避免仅靠一串符号撞名"""
    run = DouyinWorker._effective_common_run
    assert run("✨✨广、深话事人", "✨✨广、深话...") is True
    assert run("⭐⭐助手5", "⭐⭐助手50...") is True
    assert run("✨✨✨✨", "✨✨✨✨") is False
    assert run("小明哥", "小明弟") is False


def test_pending_avatar_fallback_for_symbol_nickname(monkeypatch, tmp_path: Path):
    """文本不明确但会话头像与评论头像一致时放行；头像不同则拦截"""
    import numpy as np
    from PIL import Image, ImageDraw

    def draw_avatar(draw, cx, cy, color):
        draw.ellipse((cx - 30, cy - 30, cx + 30, cy + 30), fill=color)
        draw.rectangle((cx - 10, cy - 10, cx + 10, cy + 10), fill=(70, 40, 20))

    crop = Image.new("RGB", (908, 1674), (30, 32, 40))
    draw_avatar(ImageDraw.Draw(crop), 100, 100, (200, 120, 40))
    arr = np.asarray(crop)

    w, vlm, _browser, _ = make_worker()
    w._crop = lambda shot, ratio: (shot, 0, 0)
    w._pending_avatar_sig = w._avatar_signature(arr, 100, 100)
    vlm.detect_douyin_state.side_effect = None
    vlm.detect_douyin_state.return_value = {"state": "dm", "username": "✨✨✨✨"}

    dm = Image.new("RGB", (3024, 1674), (30, 32, 40))
    d = ImageDraw.Draw(dm)
    d.rectangle((2300, 160, 2700, 220), fill=(70, 71, 80))
    draw_avatar(d, 2336, 304, (200, 120, 40))
    same_path = tmp_path / "same.png"
    dm.save(same_path)
    assert w._verify_dm_recipient(str(same_path), "✨✨广、深话事人") == (True, "✨✨✨✨")

    dm2 = Image.new("RGB", (3024, 1674), (30, 32, 40))
    d2 = ImageDraw.Draw(dm2)
    d2.rectangle((2300, 160, 2700, 220), fill=(70, 71, 80))
    draw_avatar(d2, 2336, 304, (40, 90, 210))
    diff_path = tmp_path / "diff.png"
    dm2.save(diff_path)
    assert w._verify_dm_recipient(str(diff_path), "✨✨广、深话事人") == (False, "✨✨✨✨")


def test_dynamic_panel_left_boundary():
    """右侧面板左移时，动态裁剪比例跟随暗面板边界而非固定 0.70w"""
    import numpy as np

    arr = np.full((1674, 3024, 3), (120, 110, 100), dtype=np.uint8)
    arr[:, 1875:] = (30, 32, 40)  # 暗面板从 0.62w 开始
    w, *_ = make_worker()
    ratio = w._panel_crop_ratio(arr, "comment_panel")
    assert 0.60 <= ratio[0] <= 0.64
    assert w._panel_arr(arr, "comment_panel").shape[1] == 3024 - int(3024 * ratio[0])

    bar = np.full((1674, 3024, 3), (120, 110, 100), dtype=np.uint8)
    bar[:, 1650:] = (30, 32, 40)            # 右侧暗面板从 0.55w 开始
    bar[160:220, 1650:2100] = (70, 71, 80)  # 消息搜索条贴着面板左界
    assert 0.52 <= w._right_panel_left_x(bar) / 3024 <= 0.55


def test_dynamic_feed_action_column_shifted_left():
    """操作栏随面板并排左移时，按图标列动态定位并识别评论气泡"""
    import numpy as np
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (3024, 1674), (30, 32, 40))
    d = ImageDraw.Draw(img)
    for cy in (500, 700, 900, 1100, 1300):
        d.rectangle((2170, cy - 30, 2230, cy + 30), fill=(240, 240, 240))
    # 评论气泡内 3 个圆点
    for cx in (2185, 2200, 2215):
        d.ellipse((cx - 5, 895, cx + 5, 905), fill=(30, 32, 40))
    arr = np.asarray(img)
    w, *_ = make_worker()
    col = w._detect_feed_action_column(arr)
    assert col is not None and abs(col - 2200) <= 20
    assert w._detect_feed_comment_icon_arr(arr) == (2200, 900)


def test_video_caption_keyword_match_and_skip(monkeypatch):
    """视频标题+#话题不符合关键词时，不打开评论区，直接滑到下一条视频"""
    w, vlm, browser, _ = make_worker()
    w.video_keywords = ["本地生活"]
    w.video_exclude_keywords = ["广告"]
    w.video_match_mode = "any"
    assert w._video_caption_match("美国退休高知夫妇 #旅游出行 #富游中国")[0] is False
    assert w._video_caption_match("周末探店 #本地生活")[0] is True
    assert w._video_caption_match("探店 #本地生活 #广告")[0] is False

    w.video_match_mode = "all"
    w.video_keywords = ["旅游", "中国"]
    assert w._video_caption_match("美国夫妇 #旅游出行 #富游中国")[0] is True
    assert w._video_caption_match("美国夫妇 #旅游出行")[0] is False

    w.video_keywords = ["本地生活"]
    w.video_match_mode = "any"
    monkeypatch.setattr(w, "_classify_pixel_state", lambda s: "feed")
    vlm.recognize_video_caption.return_value = {
        "title": "第1集：美国退休高知夫妇初到中国",
        "topics": ["旅游出行", "富游中国"],
        "text": "第1集：美国退休高知夫妇初到中国 #旅游出行 #富游中国",
    }
    open_calls, scroll_calls = [], []
    w._action_open_comments = lambda s: open_calls.append(s)
    w._scroll_feed_to_next_video = lambda: scroll_calls.append(1)

    w._run_real_iteration(1)
    assert open_calls == []
    assert scroll_calls == [1]
    assert w._stats["intent_skipped"] == 1


def test_vlm_recognize_video_caption_parses(monkeypatch):
    """VLM 视频标题识别归一化 #话题并生成可检索文本"""
    from app.core.vlm import VLMEngine

    engine = object.__new__(VLMEngine)
    engine.mode = "remote"
    monkeypatch.setattr(
        engine, "_call_with_retry",
        lambda *a, **k: {"title": "美国退休高知夫妇", "topics": ["#旅游出行", "富游中国"]},
    )
    data = engine.recognize_video_caption("/tmp/dy.png")
    assert data["title"] == "美国退休高知夫妇"
    assert data["topics"] == ["旅游出行", "富游中国"]
    assert data["text"] == "美国退休高知夫妇 #旅游出行 #富游中国"


def test_video_without_comment_button_skips_directly(monkeypatch):
    """直播/特殊视频没有右侧评论按钮时，不点评论区，直接滑到下一条"""
    w, vlm, _browser, _ = make_worker()
    monkeypatch.setattr(w, "_classify_pixel_state", lambda s: None)
    monkeypatch.setattr(w, "_detect_feed_comment_icon", lambda s: None)
    vlm.detect_douyin_state.side_effect = None
    vlm.detect_douyin_state.return_value = {"state": "feed", "username": ""}
    open_calls, scroll_calls = [], []
    w._action_open_comments = lambda s: open_calls.append(s)
    w._scroll_feed_to_next_video = lambda: scroll_calls.append(1)

    w._run_real_iteration(1)

    assert open_calls == []
    assert scroll_calls == [1]
    assert w._stats["intent_skipped"] == 1


def test_ad_video_skips_before_opening_comments(monkeypatch):
    """左下角有「广告」标识/推广卡片时，即使有评论按钮也不打开评论区"""
    w, vlm, _browser, _ = make_worker()
    monkeypatch.setattr(w, "_classify_pixel_state", lambda s: None)
    monkeypatch.setattr(w, "_detect_feed_comment_icon", lambda s: (1780, 640))
    vlm.recognize_video_caption.return_value = {
        "title": "国际标准智商测试，测试你的智商有多高？",
        "author": "芯愿科技",
        "is_ad": True,
        "ad_reason": "左下角作者昵称旁有「广告」标识，且左下角出现橙色「测一测」推广卡片",
    }
    open_calls, scroll_calls = [], []
    w._action_open_comments = lambda s: open_calls.append(s)
    w._scroll_feed_to_next_video = lambda: scroll_calls.append(1)

    w._run_real_iteration(1)

    assert open_calls == []
    assert scroll_calls == [1]
    assert w._stats["intent_skipped"] == 1
    assert any(d["reason"].startswith("广告:") for d in w._decisions)


def test_vlm_recognize_video_caption_parses_ad_flag(monkeypatch):
    """VLM 视频标题识别保留广告标记与依据"""
    from app.core.vlm import VLMEngine

    engine = object.__new__(VLMEngine)
    engine.mode = "remote"
    monkeypatch.setattr(
        engine, "_call_with_retry",
        lambda *a, **k: {
            "title": "国际标准智商测试", "author": "芯愿科技",
            "is_ad": True, "ad_reason": "作者旁有「广告」标识",
        },
    )
    data = engine.recognize_video_caption("/tmp/ad.png")
    assert data["is_ad"] is True
    assert "广告" in data["ad_reason"]


def test_comment_intent_semantic_fallback_and_cache(monkeypatch):
    """字面未命中时由 VLM 判语义相近，并按评论文本缓存"""
    w, vlm, _browser, _ = make_worker()
    w.intent_keywords = ["怎么买", "价格"]
    w.exclude_intent_keywords = []
    w.intent_semantic_match = True
    calls = []
    monkeypatch.setattr(
        vlm, "match_comment_intent",
        lambda image, text, intents, excludes, mode: calls.append(text) or {
            "matched": True, "keyword": "怎么买", "exclude_keyword": "",
        },
    )
    first = w._comment_intent_match("哪儿能入手呀", "/tmp/crop.png")
    second = w._comment_intent_match("哪儿能入手呀", "/tmp/crop.png")
    assert first == (True, "语义命中:怎么买")
    assert second == first
    assert calls == ["哪儿能入手呀"]

    monkeypatch.setattr(
        vlm, "match_comment_intent",
        lambda *a, **k: {"matched": False, "exclude_keyword": "同行"},
    )
    assert w._comment_intent_match("同行来打听一下", "/tmp/crop.png") == (False, "语义排除:同行")


def test_vlm_match_comment_intent_parses(monkeypatch):
    """VLM 语义匹配返回命中词/排除词"""
    from app.core.vlm import VLMEngine

    engine = object.__new__(VLMEngine)
    engine.mode = "remote"
    monkeypatch.setattr(
        engine, "_call_with_retry",
        lambda *a, **k: {"matched": True, "keyword": "怎么买", "exclude_keyword": ""},
    )
    data = engine.match_comment_intent("/tmp/crop.png", "有链接吗", ["怎么买"], [], "any")
    assert data["matched"] is True and data["keyword"] == "怎么买"


def test_vlm_numbered_feed_icon_parses(monkeypatch):
    """VLM 编号图标识别只返回有效编号，不输出坐标"""
    from app.core.vlm import VLMEngine

    engine = object.__new__(VLMEngine)
    engine.mode = "remote"
    monkeypatch.setattr(engine, "_call_with_retry", lambda *a, **k: {"index": 3})
    assert engine.recognize_numbered_feed_icon("/tmp/crop.png", 5) == {"index": 3}
    monkeypatch.setattr(engine, "_call_with_retry", lambda *a, **k: {"index": 9})
    assert engine.recognize_numbered_feed_icon("/tmp/crop.png", 5) == {"index": 0}
    monkeypatch.setattr(engine, "_call_with_retry", lambda *a, **k: {"index": 2})
    assert engine.recognize_numbered_expand_link("/tmp/crop.png", 4) == {"index": 2}


def test_action_send_dm_reopens_profile_to_reach_direct_chat(monkeypatch):
    """目标不在消息列表时，关列表再点一次主页私信，直达个人聊天并发送"""
    from PIL import Image, ImageDraw

    td = tempfile.TemporaryDirectory()
    inbox_shot = str(Path(td.name) / "inbox.png")
    img = Image.new("RGB", (3024, 1674), (30, 32, 40))
    ImageDraw.Draw(img).rectangle((2300, 160, 2700, 220), fill=(70, 71, 80))
    img.save(inbox_shot)

    w, vlm, browser, _ = make_worker(state_seq=["dm"])
    w.wait["inbox_settle"] = 0.1
    w._pending_user = "乐悠悠✔"
    w._pending_message = "你好"
    w._detect_dm_input_send = lambda s: (
        ((2500, 1500), (2900, 1500))
        if any("再次点击主页私信按钮" in c[2] for c in clicks)
        else (None, None)
    )
    w._locate_profile_dm_button = lambda s: (2100, 250)
    w._detect_dm_close_x_arr = lambda arr: (2960, 165)
    w._verify_state = lambda *a, **k: True
    vlm.find_douyin_element.side_effect = None
    vlm.find_douyin_element.return_value = {"found": False}
    reopen_shots = iter([inbox_shot, inbox_shot])
    browser.take_douyin_screenshot.side_effect = lambda **k: next(reopen_shots, inbox_shot)
    clicks = []
    w._click = lambda x, y, desc: clicks.append((x, y, desc))
    monkeypatch.setattr(
        vlm, "find_douyin_conversation",
        lambda *a, **k: pytest.fail("直达个人聊天，不应再搜索消息列表"),
    )

    w._action_send_dm(inbox_shot, "乐悠悠✔")

    assert [c[2] for c in clicks[:2]] == ["关闭消息列表", "再次点击主页私信按钮"]
    assert w._from_inbox is False
    assert w.action.type_chinese.call_args.args[0] == "你好"
    td.cleanup()


def test_action_send_dm_reopen_still_inbox_falls_back_to_search(monkeypatch):
    """二次点击仍打开消息列表时，回退原有的会话定位/搜索流程"""
    from PIL import Image, ImageDraw

    td = tempfile.TemporaryDirectory()
    inbox_shot = str(Path(td.name) / "inbox.png")
    img = Image.new("RGB", (3024, 1674), (30, 32, 40))
    ImageDraw.Draw(img).rectangle((2300, 160, 2700, 220), fill=(70, 71, 80))
    img.save(inbox_shot)

    w, vlm, browser, _ = make_worker(state_seq=["dm"])
    w.wait["inbox_settle"] = 0.1
    w._pending_user = "乐悠悠✔"
    w._detect_dm_input_send = lambda s: (None, None)
    w._locate_profile_dm_button = lambda s: (2100, 250)
    w._detect_dm_close_x_arr = lambda arr: (2960, 165)
    w._verify_state = lambda *a, **k: True
    vlm.find_douyin_element.side_effect = None
    vlm.find_douyin_element.return_value = {"found": False}
    browser.take_douyin_screenshot.return_value = inbox_shot
    monkeypatch.setattr(
        vlm, "find_douyin_conversation",
        lambda s, target, crop_ratio=None: (
            {"found": True, "center": [2500, 420]}
            if w.action.type_chinese.call_count > 0 else {"found": False}
        ),
    )
    clicks = []
    w._click = lambda x, y, desc: clicks.append((x, y, desc))

    w._action_send_dm(inbox_shot, "乐悠悠✔")

    assert [c[2] for c in clicks[:2]] == ["关闭消息列表", "再次点击主页私信按钮"]
    assert w.action.type_chinese.call_args.args[0] == "乐悠悠✔"
    assert (2500, 420, "点击目标用户会话") in clicks
    assert w._from_inbox is True
    td.cleanup()


def test_action_send_dm_reopen_dismisses_profile_popup_menu(monkeypatch):
    """关闭列表后弹出「举报账号/拉黑」菜单挡住私信按钮时，先点空白处关闭再点私信"""
    from PIL import Image, ImageDraw

    td = tempfile.TemporaryDirectory()
    inbox_shot = str(Path(td.name) / "inbox.png")
    img = Image.new("RGB", (3024, 1674), (30, 32, 40))
    ImageDraw.Draw(img).rectangle((2300, 160, 2700, 220), fill=(70, 71, 80))
    img.save(inbox_shot)

    w, vlm, browser, _ = make_worker(state_seq=["dm"])
    w.wait["inbox_settle"] = 0.1
    w._pending_user = "乐悠悠✔"
    w._pending_message = "你好"
    w._detect_profile_dm_button = lambda s: None  # 菜单遮住了私信按钮
    w._locate_profile_dm_button = lambda s: (2100, 250)
    w._detect_dm_close_x_arr = lambda arr: (2960, 165)
    w._verify_state = lambda *a, **k: True
    vlm.find_douyin_element.side_effect = None
    vlm.find_douyin_element.return_value = {"found": True}  # 检出弹出菜单
    browser.take_douyin_screenshot.return_value = inbox_shot
    clicks = []
    w._click = lambda x, y, desc: clicks.append((x, y, desc))
    w._detect_dm_input_send = lambda s: (
        ((2500, 1500), (2900, 1500))
        if any("再次点击主页私信按钮" in c[2] for c in clicks)
        else (None, None)
    )
    monkeypatch.setattr(
        vlm, "find_douyin_conversation",
        lambda *a, **k: pytest.fail("关掉菜单后直达个人聊天，不应搜索消息列表"),
    )

    w._action_send_dm(inbox_shot, "乐悠悠✔")

    descs = [c[2] for c in clicks]
    assert "点击主页空白处关闭弹出菜单" in descs
    assert "再次点击主页私信按钮" in descs
    assert descs.index("点击主页空白处关闭弹出菜单") < descs.index("再次点击主页私信按钮")
    assert w.action.move_to.call_count >= 2  # 关列表后和关菜单后都把光标移开
    assert w.action.type_chinese.call_args.args[0] == "你好"
    td.cleanup()


def test_panel_left_rejects_false_gray_bar_above_bright_video():
    """视频顶部同色灰横条不能冒充消息搜索条，须采信贯穿全高的亮度跃降边界"""
    import numpy as np

    arr = np.full((1674, 3024, 3), (170, 160, 140), dtype=np.uint8)  # 亮视频
    arr[:, 2118:] = (24, 26, 36)  # 暗评论面板，左边界在 0.70w
    arr[126:168, 1512:2008] = (67, 70, 78)  # 与消息搜索条同色的顶部灰横条
    w, *_ = make_worker()
    left = w._right_panel_left_x(arr)
    assert left is not None and 2050 <= left <= 2150, left


def test_avatars_in_mixed_sizes_and_single_column_are_kept():
    """主评论大头像单独一列 + 展开回复小头像右缩进混排时，不能按列成员数误杀单列头像"""
    import numpy as np
    from PIL import Image, ImageDraw

    rng = np.random.default_rng(7)
    crop = Image.new("RGB", (900, 1600), (26, 28, 38))
    draw = ImageDraw.Draw(crop)
    # 圆角方块 AI 图标：实心度接近 1，须被圆度证据排除
    draw.rounded_rectangle((40, 300, 100, 360), radius=10, fill=(210, 205, 195))
    # 右侧缩进的小头像列（76px，2 个）
    for cy in (520, 1100):
        yy, xx = np.ogrid[:1600, :900]
        disk = ((xx - 180) ** 2 + (yy - cy) ** 2) <= 38 ** 2
        tex = rng.normal(140, 40, (1600, 900)).clip(35, 230).astype(np.uint8)
        a = np.asarray(crop).copy()
        for c in range(3):
            a[:, :, c] = np.where(disk, tex, a[:, :, c])
        crop = Image.fromarray(a)
    # 左侧单独一列的大头像（94px，1 个）：此前因 len(col)<2 被丢弃
    yy, xx = np.ogrid[:1600, :900]
    disk = ((xx - 70) ** 2 + (yy - 810) ** 2) <= 47 ** 2
    tex = rng.normal(140, 40, (1600, 900)).clip(35, 230).astype(np.uint8)
    a = np.asarray(crop).copy()
    for c in range(3):
        a[:, :, c] = np.where(disk, tex, a[:, :, c])
    crop = Image.fromarray(a)

    got = sorted(DouyinWorker._detect_comment_avatars_arr(None, np.asarray(crop)),
                 key=lambda p: p[1])
    assert len(got) == 3, got
    assert abs(got[0][0] - 180) <= 6 and abs(got[0][1] - 520) <= 6
    assert abs(got[1][0] - 70) <= 6 and abs(got[1][1] - 810) <= 6
    assert abs(got[2][0] - 180) <= 6 and abs(got[2][1] - 1100) <= 6


def test_emoji_and_text_circles_do_not_become_avatars():
    """大量表情/笔画小圆不得压过每行左侧的大圆头像"""
    import numpy as np
    from PIL import Image, ImageDraw

    crop = Image.new("RGB", (900, 1600), (26, 28, 38))
    draw = ImageDraw.Draw(crop)
    for cy in (430, 738, 997, 1256):
        draw.ellipse((60, cy - 47, 154, cy + 47), fill=(120, 140, 160))
    # 正文里 40 个 20px 彩色表情/笔画小圆
    for row in range(10):
        for col in range(4):
            cx, cy = 220 + col * 60, 380 + row * 100
            draw.ellipse((cx - 10, cy - 10, cx + 10, cy + 10), fill=(200, 120, 80))
    got = DouyinWorker._detect_comment_avatars_arr(None, np.asarray(crop))
    assert [y for _x, y in got] == [430, 738, 997, 1256], got


def test_comment_tab_red_anchor_excludes_author_avatar():
    """评论 tab 红线锚定面板左界，不把视频作者头像当评论头像"""
    import numpy as np
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (3024, 1674), (28, 30, 40))
    d = ImageDraw.Draw(img)
    d.rectangle((2161, 227, 2223, 232), fill=(235, 50, 60))  # 评论 tab 红线
    d.ellipse((1996, 471, 2090, 565), fill=(120, 140, 160))  # 左侧作者头像
    for cy in (440, 761, 1289):
        d.ellipse((2161, cy - 47, 2255, cy + 47), fill=(140, 110, 90))  # 真评论头像
    arr = np.asarray(img)

    w, *_ = make_worker()
    assert w._right_panel_left_x(arr) is not None
    assert w._right_panel_left_x(arr) >= 2100
    got = w._detect_comment_avatars_arr(w._panel_arr(arr, "comment_panel"))
    assert len(got) == 3, got
    assert all(x + w._right_panel_left_x(arr) > 2100 for x, _y in got)


def test_false_top_gray_bar_not_detected_as_inbox_search():
    """视频顶部搜索框下方的同色灰横条不应被当成消息搜索条"""
    import numpy as np
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (3024, 1674), (28, 30, 40))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((1190, 16, 1930, 105), radius=30, fill=(57, 58, 67))
    d.rectangle((1512, 126, 2008, 168), fill=(67, 70, 78))  # 视频顶部假灰条
    d.rectangle((2161, 227, 2223, 232), fill=(235, 50, 60))  # 评论 tab 红线
    assert DouyinWorker._detect_dm_inbox_bar_arr(np.asarray(img)) is None


def test_giant_input_bar_blob_does_not_poison_avatar_scale():
    """底部粘连的巨大灰白块不能抬高尺寸下限、把真实彩色头像全部滤掉"""
    import numpy as np
    from PIL import Image, ImageDraw

    rng = np.random.default_rng(11)
    crop = Image.new("RGB", (900, 1600), (26, 28, 38))
    yy, xx = np.ogrid[:1600, :900]
    for cy in (440, 761, 1289):
        disk = ((xx - 70) ** 2 + (yy - cy) ** 2) <= 47 ** 2
        tex = np.stack([rng.normal(150, 35, (1600, 900)).clip(40, 230),
                        rng.normal(120, 35, (1600, 900)).clip(40, 230),
                        rng.normal(100, 35, (1600, 900)).clip(40, 230)], axis=2).astype(np.uint8)
        a = np.asarray(crop).copy()
        a[disk] = tex[disk]
        crop = Image.fromarray(a)
    # 底部输入条粘连成 351x267 的近圆灰块
    ImageDraw.Draw(crop).rounded_rectangle((20, 1360, 371, 1590), radius=80, fill=(70, 71, 80))

    raw = DouyinWorker._near_square_blobs_arr(np.asarray(crop), 18, 378, 128, 1552)
    d, cluster = DouyinWorker._avatar_scale_cluster(raw)
    assert 80 <= d <= 110, d
    assert max(cluster) <= 120
    got = DouyinWorker._detect_comment_avatars_arr(None, np.asarray(crop))
    assert [y for _x, y in got] == [440, 761, 1289], got


def test_uid_and_symbol_identity_dedup(monkeypatch, tmp_path: Path):
    """抖音号改昵称后仍能判重，纯表情昵称也不再因归一化为空而重复私信"""
    from app.models import database as db

    monkeypatch.setattr(db, "get_db_path", lambda: tmp_path / "dedup.db")
    db.init_db()

    db.record_douyin_message(
        "旧昵称", "你好", status="sent", account="acc1", douyin_uid="60658294",
    )
    assert db.is_douyin_user_messaged_recently(
        "完全不同的新昵称", 30, "acc1", uid="60658294",
    )
    assert not db.is_douyin_user_messaged_recently(
        "完全不同的新昵称", 30, "acc1", uid="99999999",
    )
    assert db.is_douyin_user_messaged_recently("旧昵称", 30, "acc1")

    db.record_douyin_message("👈👉", "你好", status="sent", account="acc1")
    assert db.normalize_douyin_username("👈👉") == "👈👉"
    assert db.is_douyin_user_messaged_recently("👈👉", 30, "acc1")
    assert not db.douyin_usernames_match("👈👉", "👉👈")


def test_profile_uid_dedup_skips_before_dm(monkeypatch):
    """主页读到抖音号且已私信过时，不点击私信按钮"""
    w, vlm, _browser, _ = make_worker()
    w._pending_user = "新昵称"
    monkeypatch.setattr(w, "_read_profile_uid", lambda shot: "60658294")
    monkeypatch.setattr(dw, "is_douyin_user_messaged_recently", lambda *a, **k: True)
    clicks = []
    w._click = lambda x, y, desc: clicks.append(desc)

    w._action_on_profile("/tmp/dy.png", "新昵称")

    assert clicks == []
    assert w._stats["duplicate_skipped"] == 1
    assert w._pending_user == ""


def test_profile_uid_rejects_misread_counts(monkeypatch):
    """VLM 把粉丝/获赞等统计数误当抖音号时不采信，回退头像/昵称去重"""
    w, vlm, _browser, _ = make_worker()
    sample = {
        "username": "测试", "works_count": "0", "following_count": "360",
        "followers_count": "53", "likes_count": "39",
    }
    assert DouyinWorker._sanitize_profile_uid("53", sample) == ""
    assert DouyinWorker._sanitize_profile_uid("1.2万", sample) == ""
    assert DouyinWorker._sanitize_profile_uid("60658294", sample) == "60658294"

    vlm.recognize_douyin_profile_info.return_value = {**sample, "douyin_id": "53"}
    assert w._read_profile_uid("/tmp/dy.png") == ""
    assert w._pending_uid == ""


def test_uid_cache_not_shared_between_users(monkeypatch):
    """切换目标用户后不复用上一位的抖音号，避免串号导致后续用户全被误判重复"""
    w, vlm, _browser, _ = make_worker()
    w._pending_user = "用户A"
    vlm.recognize_douyin_profile_info.return_value = {"douyin_id": "60658294"}
    assert w._read_profile_uid("/tmp/dy.png") == "60658294"

    w._pending_user = "用户B"
    vlm.recognize_douyin_profile_info.return_value = {"douyin_id": "88887777"}
    assert w._read_profile_uid("/tmp/dy.png") == "88887777"


def test_hough_avatar_fallback_when_components_merge_with_text():
    """头像与昵称粘连导致连通域漏检时，Hough 圆列兜底检出真实头像列"""
    import numpy as np
    from PIL import Image, ImageDraw

    rng = np.random.default_rng(0)
    arr = np.full((1600, 900, 3), (28, 28, 40), dtype=np.uint8)
    yy, xx = np.ogrid[:1600, :900]
    texture = rng.normal(150, 35, (1600, 900)).clip(40, 230).astype(np.uint8)
    for cy in (400, 700, 1000):
        # 带纹理的彩色头像圆 + 紧连右侧昵称灰条（会让连通域变成竖长块）
        disk = ((xx - 120) ** 2 + (yy - cy) ** 2) <= 40 ** 2
        for c in range(3):
            arr[:, :, c] = np.where(disk, texture, arr[:, :, c])
        arr[cy - 30:cy - 12, 155:300] = (150, 150, 150)
    # 另一列文字噪点小圆，不应成为主头像列
    img = Image.fromarray(arr)
    draw = ImageDraw.Draw(img)
    for cy in (450, 750, 1050):
        draw.ellipse((500, cy - 25, 550, cy + 25), fill=(120, 120, 120))
    got = DouyinWorker._detect_comment_avatars_hough_arr(np.asarray(img))
    ys = sorted(y for _x, y in got)
    assert len(ys) >= 3
    assert all(any(abs(y - expect) <= 25 for y in ys) for expect in (400, 700, 1000))


def test_expand_link_guard_rejects_video_click():
    """展开链接候选落在评论面板左边界外（视频区）时拒绝点击"""
    from PIL import Image, ImageDraw

    td = tempfile.TemporaryDirectory()
    shot = str(Path(td.name) / "comments.png")
    img = Image.new("RGB", (3024, 1674), (140, 120, 100))  # 视频画面较亮
    draw = ImageDraw.Draw(img)
    draw.rectangle((2125, 0, 3024, 1674), fill=(22, 24, 34))  # 暗色评论面板
    for cy in (440, 760, 1130):
        draw.ellipse((2180, cy - 40, 2260, cy + 40), fill=(130, 100, 90))
    draw.text((2400, 650), "展开5条回复", fill=(150, 150, 150))
    img.save(shot)

    w, _vlm, _browser, _ = make_worker()
    avatars = [(83, 440), (83, 760), (83, 1130)]  # 裁剪坐标，ox=2125
    assert w._inside_comments_panel(shot, 2442, 663, avatars, 2125) is True
    assert w._inside_comments_panel(shot, 2094, 530, avatars, 2125) is False
    td.cleanup()


