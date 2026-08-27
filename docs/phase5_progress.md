# Phase 5 进度文档 — 核心引擎

> 阶段：Phase 5（分批推进，本文件随各子阶段完成而更新）
> 起始日期：2026-08-04
> 对应方案章节：第十节 评分系统 / 第十二节 投递流程 / 第十三节 黑名单
> 当前状态：✅ Phase 5.1 / 5.2 / 5.3 全部完成（dry_run 端到端测试通过）

---

## 子阶段划分

| 子阶段 | 内容 | 状态 |
|--------|------|------|
| Phase 5.1 | 配置服务 + 评分引擎 + 筛选引擎 + 配置/评分 API | ✅ 已完成 |
| Phase 5.2 | 状态检测 detector + 操作执行 action | ✅ 已完成 |
| Phase 5.3 | 投递主循环 worker + 任务控制 API | ✅ 已完成 |

---

# Phase 5.1 — 评分与筛选

## 一、本阶段目标

实现投递决策的核心算法层，让「评分预览」功能可端到端调用。要求：

- 统一配置加载服务（default.yaml / blacklist.yaml / model_config.yaml）
- 职位评分引擎（正向加分 / 负向减分 / 排除一票否决）
- 黑名单匹配 + 三天去重
- 暴露 HTTP 接口供前端「投递配置页」实时预览评分结果

## 二、交付物

### 1. 配置服务 `backend/app/services/config_service.py`

| 方法 | 职责 |
|------|------|
| `load_default_config()` | 读取 `config/default.yaml` 全部内容 |
| `save_default_config(config)` | 保存配置（保留中文，sort_keys=False） |
| `load_blacklist()` / `get_blacklist_companies()` / `get_blacklist_keywords()` | 黑名单便捷访问 |
| `load_model_config()` / `save_model_config(vlm_config)` | VLM 配置读写 |
| `load_presets()` / `get_preset(name)` | 预设方向模板 |
| `get_delivery_params()` / `get_scoring_config()` | 投递参数与评分规则便捷访问 |

写入时使用 `yaml.safe_dump(allow_unicode=True, sort_keys=False, default_flow_style=False)`，保持人类可读。

### 2. 评分引擎 `backend/app/core/scorer.py`

`JobScorer.score(job_title, job_desc, tags)` 评分流程：

```
1. 拼接 title + desc + tags → 全小写 text
2. 遍历 negative_keywords:
   - mode == "exclude" 且命中 → excluded=True, excluded_by=kw, 不立即 return（继续审计）
3. 若未 excluded:
   - 遍历 positive_keywords, 命中则 score += weight
   - 遍历 negative_keywords, mode=="penalty" 命中则 score += weight（已为负）
4. should_apply = (not excluded) and (score >= threshold)
```

返回字段：`score / should_apply / reasons / excluded / excluded_by / base_score / threshold`

### 3. 筛选引擎 `backend/app/core/filter.py`

`JobFilter.check(job)` 综合检查：

```
1. is_blacklisted(company)
   - 公司名子串匹配黑名单公司列表（小写）
   - 关键词模糊匹配（外包/驻场/人力/派遣/顾问有限公司）
   - 命中 → should_skip=True, skip_reason="blacklist"
2. is_duplicate(company)
   - 查询 applications 表，status='applied' 且 apply_time >= now - dedup_days
   - 命中 → should_skip=True, skip_reason="duplicate"
3. 否则 → should_skip=False
```

### 4. API 接口 `backend/app/api/config.py`

拆分为两个 router 避免 FastAPI "prefix and path cannot be both empty" 错误：

| Router | Prefix | 路径 | 方法 | 说明 |
|--------|--------|------|------|------|
| `config_router` | `/config` | `/api/config` | GET | 获取当前配置 |
| `config_router` | `/config` | `/api/config` | PUT | 保存配置（重置 scorer/filter 单例） |
| `config_router` | `/config` | `/api/config/presets` | GET | 获取预设方向 |
| `score_router` | `/score` | `/api/score/preview` | POST | 评分预览（综合 scorer + filter） |

`/api/score/preview` 返回结构：

```json
{
  "input": {"job_title": "...", "job_desc": "...", "company": "...", "tags": [...]},
  "score": {"score": 88, "should_apply": true, "reasons": [...], "excluded": false, ...},
  "filter": {"should_skip": false, "skip_reason": null, "matched_keyword": null},
  "should_apply": true,
  "decision": "✅ 投递：总分 88 ≥ 阈值 40"
}
```

`decision` 字段提供人类可读的决策说明，前端可直接展示。

## 三、端到端验证

### 1. 配置获取

```bash
$ curl -s http://localhost:8088/api/config/presets
{"presets":{"nlp_focus":{"name":"NLP/大模型方向",...},"algorithm_general":{...},"fullstack":{...}},"names":["nlp_focus","algorithm_general","fullstack"]}
```

### 2. 评分预览（4 种典型场景）

| 场景 | 输入 | 决策 |
|------|------|------|
| 黑名单命中 | 公司=法本信息技术 | ❌ 跳过：命中黑名单（法本） |
| 排除关键词 | 标题含 "CV" | ❌ 跳过：排除关键词命中（CV） |
| 排除关键词 | 标题含 "前端" | ❌ 跳过：排除关键词命中（前端） |
| 正常投递 | Agent智能体开发 | ✅ 投递：总分 71 ≥ 阈值 40（50 + Agent 8 + 智能体 7 + LangChain 6） |

四种场景全部通过：
- ✅ 黑名单匹配（公司名子串 + 关键词模糊）
- ✅ 排除关键词一票否决（CV / 前端）
- ✅ 正向加分正确累加
- ✅ 决策文本格式符合预期

## 四、与方案的差异

| 项 | 方案 | 实际实现 | 原因 |
|----|------|----------|------|
| 评分返回 | `{score, should_apply, reasons}` | 增加 `excluded / excluded_by / base_score / threshold` | 前端展示需要更多上下文 |
| 排除处理 | 命中即 return | 标记 `excluded=True` 后继续遍历记录所有 reasons，但仍只投递一次决策 | 便于审计所有命中 |
| API 拆分 | 单 router | config_router + score_router 两个 | FastAPI 不允许 prefix 和 path 同时为空 |
| 配置保存后 | 未明确 | 自动 `reset_default_scorer()` + `reset_default_filter()` | 让下次调用自动加载新配置，无需重启服务 |

## 五、遗留事项

- **Phase 6**：前端「投递配置页」调用 `/api/score/preview` 实时渲染评分预览框
- **Phase 6**：前端「投递配置页」调用 `/api/config/presets` 渲染预设下拉框
- **Phase 6**：前端「投递监控页」调用 `/api/task/*` 实时展示任务状态
- **Phase 6+**：真实模式下「立即沟通」按钮的精确定位（VLM 坐标返回 / 模板匹配）

---

# Phase 5.2 — 状态检测 + 操作执行

## 一、本阶段目标

- 封装 pyautogui 所有屏幕操作，支持 `dry_run` 标志（dry_run 时只记录日志 + sleep，不真实操作）
- 实现页面状态检测器（上限弹窗 / 验证码 / 异常），**只识别不点击**
- 复用 VLM 的 `recognize_jobs` 返回的 `page_state` 字段

## 二、交付物

### 1. 操作执行器 `backend/app/core/action.py`

`ActionExecutor(dry_run=False)` 封装以下操作：

| 方法 | 说明 | dry_run 行为 |
|------|------|-------------|
| `click(x, y, button, clicks, description)` | 单/多/双/右键点击 | 记录日志 + sleep 0.5s |
| `double_click(x, y)` | 双击 | 同上 |
| `right_click(x, y)` | 右键 | 同上 |
| `move_to(x, y, duration)` | 移动鼠标 | 记录日志 + sleep 0.5s |
| `scroll(clicks, x, y)` | 滚轮（正=上，负=下） | 记录日志 + sleep 0.5s |
| `scroll_down(clicks)` / `scroll_up(clicks)` | 便捷封装 | 同上 |
| `type_text(text, interval)` | 输入英文文本 | 记录日志 + 模拟耗时 |
| `type_chinese(text)` | 中文输入（剪贴板粘贴） | 记录日志 + 模拟耗时 |
| `press_key(key, presses)` | 按键 | 记录日志 + sleep 0.5s |
| `hotkey(*keys)` | 组合键 | 同上 |
| `wait(seconds)` | 等待 | 真实等待 1/3 时间 |
| `stats()` | 返回操作计数 | — |

设计要点：
- `pyautogui.FAILSAFE=True` + `pyautogui.PAUSE=0.1` 保证安全
- 所有操作返回 `bool` 表示是否"执行"（dry_run 也算执行）
- `description` 参数贯穿所有方法，便于日志审计
- 全局单例工厂 `get_default_action()` / `set_default_action_dry_run()` / `reset_default_action()`

### 2. 状态检测器 `backend/app/core/detector.py`

`StateDetector(vlm, browser).detect(screenshot_path=None)` 返回：

```json
{
  "page_state": "normal|limit_popup|captcha|login_expired|unknown",
  "has_limit_popup": false,
  "has_captcha": false,
  "has_anomaly": false,
  "should_stop": false,
  "stop_reason": null,
  "screenshot_path": "...",
  "vlm_mode": "ollama",
  "error": null
}
```

停止条件：
- `has_limit_popup=true` → `stop_reason="daily_limit_reached"`
- `has_captcha=true` → `stop_reason="captcha_required"`
- `page_state="login_expired"` → `stop_reason="login_expired"`

VLM 禁用模式：返回 `page_state="unknown"`，不阻塞（由 worker 决定如何处理）。

便捷方法 `quick_check()` 返回 `(should_stop, stop_reason)` 元组供主循环快速判断。

---

# Phase 5.3 — 投递主循环 + 任务控制

## 一、本阶段目标

- 串联 preflight → detector → filter → scorer → action 完整投递流程
- 支持后台线程运行，提供 start / stop / status 控制
- `dry_run=True` 时在无浏览器/无 VLM 环境下也能空跑验证流程

## 二、交付物

### 1. 投递主循环 `backend/app/core/worker.py`

`DeliveryWorker(vlm, browser, detector, flt, scorer, dry_run, max_iterations)` 流程：

```
0. 前置检测
   - dry_run=True → 跳过浏览器/Boss 窗口检测
   - dry_run=False → 调用 run_preflight()，未通过则抛异常

1. 主循环（max_iterations 轮）
   for iteration in 1..max_iterations:
     a. 检查 stop_requested → 提前退出
     b. 检查 total_applied >= daily_limit → 提前退出
     c. 截图（失败则跳过本轮）
     d. detector.detect() → should_stop=True 则停止
     e. vlm.recognize_jobs() → 失败时返回空列表（不阻塞）
     f. jobs 为空 + dry_run → 注入模拟职位（覆盖 4 种场景）
     g. 遍历 jobs:
        - filter.check() → 黑名单/去重 → 记录 skipped
        - scorer.score_job() → 低分/排除 → 记录 skipped
        - action.click() 点击「立即沟通」→ 记录 applied
     h. action.scroll_down(3) 滚动加载下一批
     i. 轮间间隔（dry_run=1s, real=3s）

2. 结束
   - 更新 daily_stats.end_time
   - 生成简易报表（写日志）
```

**dry_run 模拟职位设计**（覆盖 4 种决策路径）：

| 公司 | 标题 | 期望决策 |
|------|------|---------|
| 模拟科技_N_1 | NLP算法工程师 | ✅ applied（score=77: 50+10 NLP+9 大模型+8 RAG） |
| 法本信息_test_N | Python开发工程师 | ⏭️ blacklist（命中"法本"） |
| 模拟AI_N_2 | 前端开发工程师 | ⏭️ excluded（命中"前端" exclude） |
| 模拟CV_N_3 | 计算机视觉工程师 | ⏭️ excluded（命中"CV" exclude） |

线程安全设计：
- `threading.Lock` 保护所有共享状态（_state / _stats / _last_jobs / _last_decisions）
- 后台 daemon 线程执行 `_run_safe()`，包裹异常确保状态最终更新
- `stop()` 仅设置标志，等当前轮结束自然退出（不强制中断）

状态枚举：`idle / running / stopping / completed / failed`

全局工厂：
- `create_worker(dry_run, max_iterations)` — 创建新 Worker（注入默认依赖）
- `get_active_worker()` / `set_active_worker()` — 全局活跃 Worker 管理
- `reset_active_worker()` — 清理

### 2. 任务控制 API `backend/app/api/task.py`

| 路由 | 方法 | 说明 |
|------|------|------|
| `/api/task/start` | POST | 启动任务（body: `{dry_run: bool, max_iterations: int}`） |
| `/api/task/stop` | POST | 请求停止（等当前轮结束） |
| `/api/task/status` | GET | 查询状态（state/stats/last_decisions/action_stats） |

冲突保护：已有任务运行中再 start 返回 409。

已在 `api/router.py` 注册 `task_router`。

## 三、端到端验证

### 测试 1：dry_run 完整跑通（max_iterations=2）

```bash
$ curl -X POST http://localhost:8088/api/task/start \
  -H "Content-Type: application/json" \
  -d '{"dry_run": true, "max_iterations": 2}'
{"success":true,"message":"任务已启动","dry_run":true,"started_at":"2026-08-04T22:46:48"}
```

等待约 56 秒后任务完成，最终 status：

```json
{
  "state": "completed",
  "dry_run": true,
  "stats": {
    "iterations": 2,
    "total_scanned": 8,
    "total_applied": 2,
    "total_skipped": 6,
    "blacklist_skipped": 2,
    "excluded_skipped": 4
  },
  "action_stats": {"dry_run":true, "click_count":2, "scroll_count":6},
  "vlm_mode": "ollama"
}
```

### 测试 2：数据库记录验证

```
Recent applications (last 10):
  skipped  | 模拟CV_2_3    | 计算机视觉工程师    | reason=excluded   | score=50
  skipped  | 模拟AI_2_2    | 前端开发工程师     | reason=excluded   | score=50
  skipped  | 法本信息_test_2 | Python开发工程师  | reason=blacklist  | score=None
  applied  | 模拟科技_2_1   | NLP算法工程师     | reason=None       | score=77
  skipped  | 模拟CV_1_3    | 计算机视觉工程师    | reason=excluded   | score=50
  skipped  | 模拟AI_1_2    | 前端开发工程师     | reason=excluded   | score=50
  skipped  | 法本信息_test_1 | Python开发工程师  | reason=blacklist  | score=None
  applied  | 模拟科技_1_1   | NLP算法工程师     | reason=None       | score=77

Today stats: {total_scanned:8, total_applied:2, total_skipped:6, blacklist_skipped:2, end_time:"22:47:44"}
```

### 测试 3：stop 优雅停止

```bash
$ curl -X POST .../task/start -d '{"dry_run": true, "max_iterations": 50}'
# 2 秒后
$ curl -X POST .../task/stop
{"success":true,"message":"停止请求已提交"}
# 状态变为 stopping → 完成本轮 → completed
```

验证点：
- ✅ stop 后 state 立即变 `stopping`，`stop_requested=true`
- ✅ 当前轮跑完后自然退出，state 变 `completed`
- ✅ 不会强制中断正在处理的职位

## 四、与方案的差异

| 项 | 方案 | 实际实现 | 原因 |
|----|------|----------|------|
| 「立即沟通」按钮定位 | 未明确 | 占位坐标 `(800, 600)` | 真实定位需 VLM 返回坐标或模板匹配，留给 Phase 6+ |
| VLM 失败处理 | 未明确 | 返回空 jobs 列表 + dry_run 注入模拟职位 | 保证 dry_run 在无 VLM 环境也能跑通 |
| 报表生成 | HTML 报表 | 简易日志报表 | 详细 HTML 报表留给 Phase 6 |
| 任务并发 | 未明确 | 全局单一活跃 Worker，重复 start 返回 409 | 避免多任务同时操作屏幕 |
| detector 调用 | 每轮独立调用 | 复用 vlm.recognize_jobs 结果中的 page_state | 减少一次 VLM 调用（实际仍调用两次：detect + recognize，后续可优化为一次） |

## 五、遗留事项

- **Phase 6**：前端「投递配置页」调用 `/api/score/preview` 实时渲染评分预览框
- **Phase 6**：前端「投递配置页」调用 `/api/config/presets` 渲染预设下拉框
- **Phase 6**：前端「投递监控页」调用 `/api/task/*` 实时展示任务状态（轮询或 SSE）
- **Phase 6+**：真实模式下「立即沟通」按钮的精确定位（VLM 坐标返回 / 模板匹配）
- **优化**：detector.detect() 与 worker._recognize_jobs() 合并为一次 VLM 调用
- **优化**：报表生成 HTML 版本（方案第十二节第 3 步）

## 六、下一步

进入 **Phase 6：前端集成**（投递配置页 + 投递监控页 + 实时状态展示）。
