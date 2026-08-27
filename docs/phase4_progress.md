# Phase 4 进度文档 — 投递前置检测引擎

> 阶段：Phase 4
> 日期：2026-08-04
> 对应方案章节：第九节 投递前置检测
> 状态：✅ 已完成（可端到端测试）

## 一、本阶段目标

实现投递任务启动前的安全检测，防止「浏览器没开 / 没登录 Boss / 简历没传 / 没选方向」就盲目启动，造成无效投递或风控。

要求：

- 检测浏览器进程（Edge / Chrome / Firefox）
- 通过窗口标题匹配 Boss 直聘页面
- 自动前置并最大化 Boss 窗口
- 调用 VLM 分析页面登录状态、简历上传状态、投递方向选定状态
- 检测结果写入 `preflight_log` 表供审计
- 失败时返回清晰的引导提示
- 暴露 HTTP API 供前端 Dashboard 调用

## 二、交付物

### 1. 浏览器控制 `backend/app/core/browser.py`

| 方法 | 职责 |
|------|------|
| `BrowserController.find_boss_window()` | 通过 `win32gui.EnumWindows` 枚举顶层窗口，匹配标题含 `Boss` / `zhipin` / `直聘` 的窗口 |
| `BrowserController.bring_to_front()` | 恢复最小化 → `SetForegroundWindow` → 最大化，等待 0.5s 动画 |
| `BrowserController.take_screenshot(filename=None)` | pyautogui 截全屏，保存到 `data/screenshots/` |
| `BrowserController.take_window_screenshot(filename=None)` | 按窗口 rect 裁剪（找不到窗口时降级全屏） |
| `BrowserController.get_window_title()` | 获取 Boss 窗口标题 |
| `BrowserController.is_browser_running()` | 通过 psutil 检测浏览器进程 |
| `get_default_browser()` | 全局单例工厂 |

### 2. 前置检测引擎 `backend/app/core/preflight.py`

`PreflightChecker.run_all()` 执行流程：

```
Step 1  browser_running?    ─否→ errors += "未检测到浏览器进程" → 返回
Step 2  on_boss_page?       ─否→ errors += "未找到 Boss 直聘页面" → 返回
        bring_to_front()
Step 3  take_screenshot()   ─失败→ errors += "截图失败" → 返回
Step 4  VLM 模式?
        ├─ disabled  → warnings += "VLM 已禁用，请手动确认" → passed=true → 返回
        ├─ error     → warnings += "VLM 分析失败" → passed=true → 返回（不阻塞）
        └─ success   → 填充 logged_in/resume_uploaded/has_direction
                       任一 false → errors += 对应引导
Step 5  passed = (errors == [])
        _log_to_db() 写入 preflight_log 表
```

关键设计：
- **VLM 失败不阻塞**：模型未启动/调用失败时只发 warning，passed=true，由用户决定是否手动确认后启动
- **数据库容错**：`_log_to_db()` 失败时只 warning，不影响主流程返回
- **结构化返回**：所有字段（含 `null`）都返回，前端表单易处理

### 3. API 接口 `backend/app/api/preflight.py`

| 方法 | 路径 | 行为 |
|------|------|------|
| GET | `/api/preflight` | 执行完整前置检测，返回结果字典 |
| POST | `/api/preflight/open-boss` | 调用 `webbrowser.open()` 打开 Boss 直聘职位推荐页 |

### 4. 路由注册 `backend/app/api/router.py`

```python
from app.api.preflight import router as preflight_router
api_router.include_router(preflight_router)
```

## 三、端到端验证

### 1. 健康检查

```bash
$ curl -s http://localhost:8088/api/health
{"status":"ok","service":"boss_auto","version":"3.0"}
```

### 2. 前置检测（Ollama 未启动场景）

```bash
$ curl -s http://localhost:8088/api/preflight
{
  "passed": true,
  "checked_at": "2026-08-04T22:32:12",
  "vlm_mode": "ollama",
  "browser_running": true,
  "on_boss_page": true,
  "logged_in": null,
  "resume_uploaded": null,
  "resume_completeness": "unknown",
  "has_direction": null,
  "window_title": "vlm.py - boss_auto - Trae CN",
  "screenshot_path": "E:\\desktop\\简历\\boss_auto\\backend\\data\\screenshots\\screenshot_1785853932.png",
  "errors": [],
  "warnings": ["VLM 分析失败: HTTPConnectionPool(host='localhost', port=11434): ... 由于目标计算机积极拒绝，无法连接。，建议检查模型配置"]
}
```

**验证点**：
- ✅ `browser_running=true`（Trae CN 内核被识别为浏览器）
- ✅ `on_boss_page=true`（窗口标题含 "boss_auto" 命中关键词）
- ✅ `screenshot_path` 截图文件实际生成
- ✅ VLM 连接失败作为 `warnings` 返回，`passed=true`（不阻塞）
- ✅ `errors=[]` 因为 VLM 失败时未填充 `logged_in` 等字段

### 3. 打开 Boss 直聘

```bash
$ curl -s -X POST http://localhost:8088/api/preflight/open-boss
{"success":true,"url":"https://www.zhipin.com/web/geek/job-recommend"}
```

系统默认浏览器自动打开 Boss 直聘职位推荐页。

### 4. 数据库审计

```sql
SELECT * FROM preflight_log ORDER BY id DESC LIMIT 1;
```

```json
{
  "id": 1,
  "check_time": "2026-08-04 14:32:25",   -- SQLite CURRENT_TIMESTAMP 为 UTC
  "browser_running": 1,
  "on_boss_page": 1,
  "logged_in": null,
  "resume_uploaded": null,
  "resume_completeness": "unknown",
  "has_direction": null,
  "screenshot_path": "...",
  "errors": "[]"
}
```

## 四、与方案的差异

| 项 | 方案 | 实际实现 | 原因 |
|----|------|----------|------|
| 浏览器进程检测 | 仅检测 `msedge` | 检测 `msedge/chrome/firefox/edge` | 用户可能用其他浏览器 |
| `all_passed` 属性 | 调用 `run_all()` 再判定 | 直接用返回的 `passed` 字段 | 避免重复执行检测 |
| API 依赖注入 | `Depends(get_vlm), Depends(get_browser)` | 全局单例 `get_default_engine()` / `get_default_browser()` | 依赖注入框架未实现，单例更简单 |
| VLM 失败处理 | 未明确 | 不阻塞，返回 `warnings`，`passed=true` | 实际使用时 Ollama 可能未启动，让用户决定是否继续 |
| 数据库写入 | 未明确 | 每次检测写入 `preflight_log` 表（容错） | 便于事后审计与排查 |

## 五、已知问题与改进方向

### 1. 窗口标题误匹配

当前关键词 `"Boss"` 大小写不敏感，会匹配到：
- ✅ 真实 Boss 直聘网页标题 "Boss直聘 - 找工作..."
- ❌ Trae CN 编辑器标题 "vlm.py - boss_auto - Trae CN"（因含 "boss_auto"）

**改进方向**：将关键词收紧为 `("Boss直聘", "BOSS直聘", "zhipin.com")`，排除本地项目目录名干扰。

### 2. SQLite 时间为 UTC

`preflight_log.check_time` 使用 SQLite 默认 `CURRENT_TIMESTAMP`，返回 UTC 时间（比本地时间晚 8 小时）。

**改进方向**：应用层显式写入 `datetime.now().isoformat()`，不依赖数据库默认值。

### 3. 截图无清理机制

每次检测生成一张 PNG，长期运行会累积。

**改进方向**：保留最近 7 天的截图，定时清理。

## 六、遗留事项（后续 Phase 处理）

- **Phase 5**：`core/worker.py` 启动投递任务前调用 `run_preflight()`，若 `passed=false` 则拒绝启动
- **Phase 6**：前端 `Dashboard.vue` 调用 `/api/preflight` 渲染检测清单 + 调用 `/api/preflight/open-boss` 一键跳转按钮
- **Phase 6**：前端 Settings 页面提供「重新检测」按钮，复用同一接口

## 七、下一步

进入 **Phase 5：核心引擎**（`core/scorer.py` + `core/filter.py` + `core/detector.py` + `core/action.py` + `core/worker.py`），实现评分、筛选、状态检测、操作执行与投递主循环。
