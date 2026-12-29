"""新机屏幕自适应测试：截图等比归一化、坐标映射与自检接口。"""
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

from app.core.browser import BrowserController, _CANONICAL_WIDTH
from app.main import app

client = TestClient(app)


def test_screenshot_normalized_to_canonical_width_and_coords_map_back(
    monkeypatch, tmp_path: Path
):
    monkeypatch.setattr("app.core.browser.get_data_dir", lambda: tmp_path)
    browser = BrowserController()

    def fake_grab(hwnd, path=None):
        img = Image.new("RGB", (1920, 1080), (20, 20, 20))
        if path:
            img.save(path)
        return img

    monkeypatch.setattr("app.core.platform.grab_window_direct", fake_grab)
    monkeypatch.setattr(browser, "find_douyin_window", lambda: 123)
    monkeypatch.setattr(browser, "get_douyin_window_rect", lambda: (0, 0, 1920, 1080))

    shot = browser.take_douyin_screenshot(filename="small.png")
    assert shot is not None
    with Image.open(shot) as img:
        assert img.size == (_CANONICAL_WIDTH, 1701)
    assert abs(browser._calibrated_scale - _CANONICAL_WIDTH / 1920) < 0.01
    assert browser.douyin_screenshot_to_screen(_CANONICAL_WIDTH, 1701) == (1920, 1080)


def test_calibration_check_endpoint(monkeypatch, tmp_path: Path):
    shot = tmp_path / "dy_calibration.png"
    Image.new("RGB", (3024, 1898), (18, 18, 18)).save(shot)

    class FakeBrowser:
        _calibrated_scale = 1.0
        def bring_douyin_to_front(self):
            return True
        def take_douyin_screenshot(self, filename=None):
            return str(shot)
        def get_douyin_window_rect(self):
            return (0, 0, 3024, 1898)
        def _crop(self, path, ratio):
            return str(shot), 0, 0

    class FakeWorker:
        crop = {"comment_panel": (0.7, 0, 1, 1)}
        def __init__(self, **kwargs):
            pass
        def _crop(self, path, ratio):
            return str(shot), 0, 0
        def _detect_comment_avatars_arr(self, arr):
            return [(100, 100)]
        def _detect_comment_expand_links_arr(self, arr, avatars):
            return [(200, 200)]
        def _classify_pixel_state_arr(self, arr):
            return "comments"
        def _detect_feed_comment_icon(self, path):
            return None
        def _detect_dm_input_send(self, path):
            return None
        def _detect_dm_send_failure_arr(self, arr):
            return False

    monkeypatch.setattr("app.api.calibration.BrowserController", FakeBrowser)
    monkeypatch.setattr("app.api.calibration.DouyinWorker", FakeWorker)
    monkeypatch.setattr("app.api.calibration.VLMEngine", lambda cfg: None)
    monkeypatch.setattr("app.api.calibration.load_model_config", lambda: {})

    resp = client.post("/api/calibration/check")
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert data["screenshot_size"] == [3024, 1898]
    assert data["detections"]["comment_avatars"] == 1
    assert data["detections"]["expand_links"] == 1
    assert data["detections"]["pixel_state"] == "comments"


def test_calibration_detects_minimized_window(monkeypatch, tmp_path: Path):
    """窗口最小化只截到 3024x69 窄条时，自检直接提示窗口异常而非只说回退 VLM"""
    shot = tmp_path / "dy_calibration.png"
    Image.new("RGB", (3024, 69), (18, 18, 18)).save(shot)

    class FakeBrowser:
        _calibrated_scale = 1.575
        def bring_douyin_to_front(self):
            return False
        def take_douyin_screenshot(self, filename=None):
            return str(shot)
        def get_douyin_window_rect(self):
            return (0, -44, 1920, 0)
        def _crop(self, path, ratio):
            return str(shot), 0, 0

    class FakeWorker:
        crop = {"comment_panel": (0.7, 0, 1, 1)}
        def __init__(self, **kwargs):
            pass
        def _crop(self, path, ratio):
            return str(shot), 0, 0
        def _detect_comment_avatars_arr(self, arr):
            return []
        def _detect_comment_expand_links_arr(self, arr, avatars):
            return []
        def _classify_pixel_state_arr(self, arr):
            return None
        def _detect_feed_comment_icon(self, path):
            return None
        def _detect_dm_input_send(self, path):
            return None
        def _detect_dm_send_failure_arr(self, arr):
            return False

    monkeypatch.setattr("app.api.calibration.BrowserController", FakeBrowser)
    monkeypatch.setattr("app.api.calibration.DouyinWorker", FakeWorker)
    monkeypatch.setattr("app.api.calibration.VLMEngine", lambda cfg: None)
    monkeypatch.setattr("app.api.calibration.load_model_config", lambda: {})

    resp = client.post("/api/calibration/check")
    assert resp.status_code == 200
    data = resp.json()
    assert data["window_health"] == "minimized_or_abnormal"
    assert "最小化" in data["hints"][0]


def test_diagnostics_reports_minimized_window(monkeypatch, tmp_path: Path):
    """一键排障接口直接给出窗口是否健康与最小化工单提示"""
    class DummyBrowser:
        def find_douyin_window(self):
            return 1
        def get_douyin_window_rect(self):
            return (0, -44, 1920, 0)

    monkeypatch.setattr("app.api.router.get_app_root", lambda: tmp_path)
    monkeypatch.delenv("ROLE", raising=False)
    monkeypatch.setattr("app.core.browser.BrowserController", lambda: DummyBrowser())
    monkeypatch.setattr("app.models.database.query_one", lambda sql, params=(): {"ok": 1})
    monkeypatch.setattr("app.utils.paths.get_log_dir", lambda: tmp_path)

    resp = client.get("/api/diagnostics")
    assert resp.status_code == 200
    data = resp.json()
    assert data["role"] == "slave"
    assert data["db"]["ok"] is True
    assert data["window"]["healthy"] is False
    assert "最小化" in data["window"]["hint"]


def test_click_probe_moves_cursor_to_mapped_window_center(monkeypatch, tmp_path: Path):
    """探针只移动光标，并确认换算后的屏幕坐标与实际光标位置一致。"""
    shot = tmp_path / "dy_click_probe.png"
    Image.new("RGB", (3024, 1000), (18, 18, 18)).save(shot)
    moves = []

    class FakeBrowser:
        _calibrated_scale = 1.575

        def find_douyin_window(self):
            return 123

        def bring_douyin_to_front(self):
            return True

        def take_douyin_screenshot(self, filename=None, quiet=False):
            assert quiet is True
            return str(shot)

        def get_douyin_window_rect(self):
            return (0, 0, 1920, 635)

        def douyin_screenshot_to_screen(self, x, y):
            assert (x, y) == (1512, 500)
            return 960, 317

    monkeypatch.setattr("app.api.calibration.BrowserController", FakeBrowser)
    monkeypatch.setattr("app.api.calibration.time.sleep", lambda _: None)
    monkeypatch.setattr("app.core.platform.cursor_pos", lambda: moves[-1] if moves else (10, 20))
    monkeypatch.setattr("app.core.platform.set_cursor_pos", lambda x, y: moves.append((x, y)))
    monkeypatch.setattr(
        "app.core.platform.click",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("探针不应发送点击")),
    )

    resp = client.post("/api/calibration/click-probe")
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert data["mouse_move_ok"] is True
    assert data["target_screen"] == [960, 317]
    assert data["cursor_before"] == [10, 20]
    assert data["cursor_after"] == [960, 317]
    assert data["delta"] == [0, 0]
    assert moves == [(960, 317)]


def test_click_probe_reports_cursor_injection_failure(monkeypatch, tmp_path: Path):
    """实际光标与目标不一致时明确返回偏差，不能误报自检通过。"""
    shot = tmp_path / "dy_click_probe.png"
    Image.new("RGB", (3024, 1000), (18, 18, 18)).save(shot)

    class FakeBrowser:
        _calibrated_scale = 1.575

        def find_douyin_window(self):
            return 123

        def bring_douyin_to_front(self):
            return True

        def take_douyin_screenshot(self, filename=None, quiet=False):
            return str(shot)

        def get_douyin_window_rect(self):
            return (0, 0, 1920, 635)

        def douyin_screenshot_to_screen(self, x, y):
            return 960, 317

    monkeypatch.setattr("app.api.calibration.BrowserController", FakeBrowser)
    monkeypatch.setattr("app.api.calibration.time.sleep", lambda _: None)
    monkeypatch.setattr("app.core.platform.cursor_pos", lambda: (900, 300))
    monkeypatch.setattr("app.core.platform.set_cursor_pos", lambda x, y: None)

    resp = client.post("/api/calibration/click-probe")
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is False
    assert data["mouse_move_ok"] is False
    assert data["delta"] == [60, 17]
    assert "权限" in data["hints"][0]


def test_mac_window_capture_omits_shadow_for_coordinate_alignment(monkeypatch, tmp_path: Path):
    """macOS 窗口抓图必须去掉阴影，否则含阴影截图与窗口矩形比例不同导致点击偏移。"""
    from app.core import platform as plat

    commands = []

    def fake_run(cmd, **kwargs):
        commands.append(cmd)
        return None

    monkeypatch.setattr(plat.subprocess, "run", fake_run)
    monkeypatch.setattr(Image, "open", lambda _: Image.new("RGB", (1360, 753), (20, 20, 20)))

    backend = object.__new__(plat._MacBackend)
    direct = backend.grab_window_direct(123, str(tmp_path / "window.png"))
    cli = backend._grab_window_cli(123)

    assert direct is not None
    assert cli is not None
    assert len(commands) == 2
    for cmd in commands:
        assert cmd[:4] == ["screencapture", "-o", "-l", "123"]


def test_mac_bring_to_front_uses_bundle_id_when_background_activation_fails(monkeypatch):
    """后台终端直接 activate 被拒时，改用 open -b Bundle ID 激活抖音客户端。"""
    import sys
    import types
    from app.core import platform as plat

    target_pid, other_pid, wid = 680, 670, 2724
    opened = False
    commands = []

    class FakeApp:
        def bundleIdentifier(self):
            return "com.bytedance.douyin.desktop"

        def unhide(self):
            return True

        def activateWithOptions_(self, _opts):
            return True

    class FakeFront:
        def __init__(self, pid):
            self.pid = pid

        def processIdentifier(self):
            return self.pid

        def localizedName(self):
            return "抖音" if self.pid == target_pid else "WorkBuddy Code CN"

    class FakeWorkspace:
        def frontmostApplication(self):
            return FakeFront(target_pid if opened else other_pid)

    fake_appkit = types.SimpleNamespace(
        NSApplicationActivateAllWindows=1,
        NSApplicationActivateIgnoringOtherApps=2,
        NSRunningApplication=types.SimpleNamespace(
            runningApplicationWithProcessIdentifier_=lambda _pid: FakeApp()
        ),
        NSWorkspace=types.SimpleNamespace(
            sharedWorkspace=lambda: FakeWorkspace()
        ),
    )

    def fake_run(cmd, **kwargs):
        nonlocal opened
        commands.append(cmd)
        opened = True
        return None

    monkeypatch.setitem(sys.modules, "AppKit", fake_appkit)
    monkeypatch.setattr(plat.subprocess, "run", fake_run)
    monkeypatch.setattr(plat.time, "sleep", lambda _: None)

    backend = object.__new__(plat._MacBackend)
    backend._wid_pid_cache = {}
    backend._all_windows = lambda include_all=False: [{
        "kCGWindowNumber": wid,
        "kCGWindowOwnerName": "抖音",
        "kCGWindowOwnerPID": target_pid,
    }]

    assert backend.bring_to_front(wid) is True
    assert commands == [["open", "-b", "com.bytedance.douyin.desktop"]]
