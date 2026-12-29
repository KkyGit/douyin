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
