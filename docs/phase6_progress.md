# Phase 6 进度文档 — 前端集成

> 阶段：Phase 6（分批推进，本文件随各子阶段完成而更新）
> 起始日期：2026-08-04
> 对应方案章节：第十四节 Web UI 设计 / 第十一节 配置管理 / 第十二节 投递流程
> 当前状态：✅ Phase 6.1 / 6.2 / 6.3 / 6.4 / 6.5 完成（核心三页 + 基础设施，端到端测试通过）

---

## 子阶段划分

| 子阶段 | 内容 | 状态 |
|--------|------|------|
| Phase 6.1 | API 层 + Store + MainLayout 骨架 + 路由 | ✅ 已完成 |
| Phase 6.2 | Config 投递配置页（含 KeywordEditor / ScorePreview 组件） | ✅ 已完成 |
| Phase 6.3 | Monitor 投递监控页（含 LogViewer 组件） | ✅ 已完成 |
| Phase 6.4 | Dashboard 控制台首页（含 StatCard / PreflightCheck 组件） | ✅ 已完成 |
| Phase 6.5 | 后端 stats 端点 + CORS + 端到端验证 | ✅ 已完成 |

剩余未实现（留下一批）：History 投递历史页 / Report BI 报表页 / Settings 系统设置页 + ModelConfig 组件 + 后端 VLM 配置端点。

---

# Phase 6.1 — 基础设施

## 一、本阶段目标

搭建前端工程基础，让三页能跑起来：
- API 层完整封装（types + 各模块 api + axios 实例）
- Pinia Store（config / task / model）
- MainLayout 侧边栏菜单 + 路由注册
- ElementPlus / Pinia / Router 在 main.ts 注册

## 二、交付物

### 1. 类型定义 `frontend/src/api/types.ts`

完整定义了所有 API 数据结构：`JobRecord / DailyStats / Keyword / ScoringConfig / DeliveryConfig / Preset / FullConfig / ScorePreviewRequest / ScorePreviewResponse / PreflightResult / TaskStartRequest / TaskStats / ActionStats / Decision / TaskState / TaskStatus / VlmConfig / ModelTestResult`。

### 2. API 模块

| 文件 | 函数 | 对应后端 |
|------|------|----------|
| `api/index.ts` | axios 实例（baseURL=VITE_API_BASE，响应拦截器解包 resp.data） | — |
| `api/config.ts` | getConfig / saveConfig / getPresets | GET/PUT /api/config, GET /api/config/presets |
| `api/score.ts` | scorePreview | POST /api/score/preview |
| `api/preflight.ts` | openBoss / runPreflight | POST /api/preflight/open-boss, GET /api/preflight |
| `api/task.ts` | startTask / stopTask / getTaskStatus | POST/POST/GET /api/task/* |
| `api/stats.ts` | getTodayStats / getApplications / getDailyStats | GET /api/stats/* |
| `api/model.ts` | getVlmConfig / saveVlmConfig / testModel | （后端待实现，Settings 留下一批） |

**axios 类型修复**：响应拦截器返回 `resp.data` 但 TypeScript 默认仍把方法签名视为 `Promise<AxiosResponse<T>>`，导致 store 赋值报错。在 `api/index.ts` 中新增 `TypedApi` 接口重写 get/post/put/delete 签名为 `Promise<T>`，并通过 `instance as unknown as TypedApi` 导出，消除全部类型错误。

### 3. Pinia Store

| Store | 文件 | 职责 |
|-------|------|------|
| `useConfigStore` | `stores/config.ts` | config / presets / loading / saving + loadConfig / loadPresets / saveCurrentConfig（返回 bool）/ applyPreset / previewScore |
| `useTaskStore` | `stores/task.ts` | status / loading / starting / stopping / error + isRunning / isCompleted / progressPercent + refreshStatus / startTask（自动 startPolling）/ stopTask / startPolling（1500ms）/ stopPolling / autoPoll |
| `useModelStore` | `stores/model.ts` | 预留空壳，Settings 阶段实现 |

设计约定：store action 返回 `boolean` 表示成功失败；API interceptor 自动解包 `resp.data`；轮询间隔 1500ms。

### 4. 路由 + 布局

- `router/index.ts`：6 个路由（dashboard / config / monitor / report / history / settings），全部懒加载
- `layouts/MainLayout.vue`：el-aside 220px 侧边栏 + el-menu 6 项菜单 + el-header 顶部标题 + el-main 内容区（slot）
- `App.vue`：用 MainLayout 包裹 router-view
- `main.ts`：注册 createPinia / router / ElementPlus

图标来自 `@element-plus/icons-vue`（HomeFilled / Setting / Monitor / Histogram / Document / DataBoard）。

---

# Phase 6.2 — Config 投递配置页

## 一、本阶段目标

实现投递配置页：预设方向加载、关键词编辑、评分参数调整、评分实时预览、投递参数配置、保存与重置。

## 二、交付物

### 1. `components/KeywordEditor.vue` — 关键词表格编辑器

- `defineModel<Keyword[]>` 实现 v-model 双向绑定
- el-table 列：关键词（el-input）/ 权重（el-input-number 1-20）/ 模式（negative 时显示 penalty/exclude 下拉）/ 删除按钮
- 「+ 添加关键词」按钮，空表格显示 el-empty
- 改动通过 in-place mutation 立即同步到 store（共享响应式引用，无输入焦点丢失问题）
- Props: `modelValue / title / mode ('positive' | 'negative')`

### 2. `components/ScorePreview.vue` — 评分预览组件

- el-form 表单：职位标题（必填）/ 公司名 / 标签（el-input tag 回车添加）/ 职位描述（textarea）
- 调用 `store.previewScore`，v-loading 加载态
- 结果区：
  - decision 文本大字突出（el-alert），should_apply 时 success 色，否则 warning 色
  - el-descriptions 详情表格：总分 / 基础分 / 阈值 / 命中黑名单 / 是否排除
  - reasons 列表

### 3. `views/Config.vue` 主页面

6 个 el-card 分块布局：

1. **预设方向**：el-select 选预设 + 「加载预设」按钮（调用 applyPreset 后 ElMessage.success）
2. **正向关键词**：KeywordEditor mode=positive 绑定 config.scoring.positive_keywords
3. **负向关键词**：KeywordEditor mode=negative 绑定 config.scoring.negative_keywords
4. **评分参数**：base_score / threshold 用 el-slider(0-100) + show-input 显示数值
5. **评分预览**：嵌入 ScorePreview 组件
6. **投递参数**：daily_limit(1-200) / dedup_days(1-30) / batch_size(1-20) / batch_interval_min&max(1-60s)，min/max 交叉绑定确保 min ≤ max

底部 sticky 操作条：保存按钮（saveCurrentConfig，成功/失败 ElMessage）+ 重置按钮（重新 loadConfig）。

onMounted 时并行调用 `loadConfig()` 和 `loadPresets()`。

---

# Phase 6.3 — Monitor 投递监控页

## 一、本阶段目标

实现投递监控页：dry_run 启动/停止、任务状态展示、进度条、运行统计、决策日志。

## 二、交付物

### 1. `components/LogViewer.vue` — 决策日志表格

Props: `decisions: Decision[]`

el-table 7 列：轮次 / 序号 / 公司 / 职位 / 评分（空显示 `-`）/ 操作（applied 用 el-tag success「已投递」，skipped 用 el-tag info「已跳过」）/ 原因（reasons/skip_reason/matched 合并逗号分隔）。

- 空数据 el-empty
- max-height=500 滚动
- row-class-name + :deep() 给 applied 行淡绿底色、skipped 行淡灰底色

### 2. `views/Monitor.vue` 主页面

4 个卡片：

1. **控制条**：dry_run 开关 + 模拟模式标签 / 最大轮数 input-number / 启动按钮（VideoPlay icon，starting 时 loading）/ 停止按钮（VideoPause，仅 isRunning 启用）/ 刷新按钮（Refresh）
2. **任务状态**：el-descriptions 展示状态标签（5 色映射 idle=info / running=success / stopping=warning / completed=primary / failed=danger）/ VLM 模式 / 启停时间 / 停止请求 / 消息；failed 时显示 el-alert error
3. **投递进度**：el-progress :percentage=progressPercent + 「已投递 X / 上限 Y」（Y 取 config.delivery.daily_limit 默认 80）+ 7 个运行统计小卡片 + 5 个动作统计小卡片
4. **决策日志**：嵌入 LogViewer，标题显示「最近 N 条」

### 3. 行为逻辑

- onMounted：refreshStatus() + loadConfig()，运行中自动 startPolling
- onUnmounted：stopPolling()
- watch 监听 isRunning 由 true→false 时 ElMessage 提示任务完成并 stopPolling
- 启动/停止按钮调用 store action，成功 ElMessage.success，失败 ElMessage.error 显示 error

---

# Phase 6.4 — Dashboard 控制台首页

## 一、本阶段目标

实现控制台首页：前置检测、今日统计卡片、快捷操作、配置摘要、任务状态简报。

## 二、交付物

### 1. `components/StatCard.vue` — 统计小卡片

Props: `title / value / icon / color / suffix / loading`

- el-card shadow=hover
- 左侧大数值（28px 加粗，主题色），右侧图标圆形背景
- 顶部小标题（14px 灰色）
- 数值为 0 时显示淡灰
- loading 时显示 el-skeleton

### 2. `components/PreflightCheck.vue` — 前置检测卡片

- 标题旁「刷新 / 打开 Boss 直聘 / 立即检测」三按钮
- 检测中 v-loading
- 顶部状态条：passed=true 时 el-alert success「✅ 前置检测通过」；false 时 el-alert error「❌ 未通过」
- el-descriptions :column=2 展示 8 项检测：
  - browser_running / on_boss_page：布尔值 el-tag success/info
  - logged_in / resume_uploaded / has_direction：三态（null 显示「未检测 VLM 禁用」灰色）
  - resume_completeness / vlm_mode / checked_at
- errors 列表 el-alert error 循环
- warnings 列表 el-alert warning 循环
- screenshot_path 用 el-link 显示路径文本
- watch result.passed 触发 `passed-change` emit

### 3. `views/Dashboard.vue` 主页面

5 段 el-row/el-col 网格布局：

1. **顶部**：PreflightCheck 组件（占 24 列）
2. **今日统计行**：4 个 StatCard 横排（每个 6 列）— 扫描（蓝）/ 投递（绿）/ 跳过（灰）/ 黑名单（红）
3. **次级统计行**：3 个 StatCard（每个 8 列）— 去重 / 低分 / 上限达成
4. **快捷操作 + 配置摘要**：
   - 一键启动投递（success 按钮，跳转 /monitor）
   - 编辑投递配置（按钮，跳转 /config）
   - el-descriptions 显示阈值 / 每日上限 / 去重天数（从 useConfigStore.config 读取）
   - config 为 null 时显示「加载配置」按钮
5. **任务状态简报**（条件渲染，仅 task.status 非 idle 时显示）：
   - el-tag 状态 + 已投递数 + el-progress 进度条 + 「查看详情」按钮跳转 /monitor

onMounted 并行调用：getTodayStats / configStore.loadConfig / taskStore.refreshStatus。

---

# Phase 6.5 — 后端 stats 端点 + CORS + 端到端验证

## 一、本阶段目标

补全 Dashboard 需要的统计端点，解决开发期前后端跨域问题，端到端验证三页可用。

## 二、交付物

### 1. 后端 stats API `backend/app/api/stats.py`

| 路由 | 方法 | 说明 |
|------|------|------|
| `/api/stats/today` | GET | 今日 daily_stats 行（无则返回零值结构） |
| `/api/stats/applications` | GET | 分页查询投递记录（支持 status / date 过滤） |
| `/api/stats/daily` | GET | 最近 N 天统计（缺失日补零，保证图表连续） |

已在 `api/router.py` 注册 `stats_router`。

`limit_reached` 字段强制转 bool（SQLite 存的是 0/1）。

### 2. CORS 中间件 `backend/app/main.py`

```python
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://[::1]:5173",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
```

### 3. 前端环境配置

- `frontend/.env.development`：`VITE_API_BASE=http://127.0.0.1:8088/api`（直接走 CORS，绕开 Vite 代理）
- `frontend/vite.config.ts`：proxy target 改为 `http://127.0.0.1:8088`（保留作为 fallback，但当前不走代理）

## 三、Windows IPv6/IPv4 连接问题排查记录

开发期遇到 Vite 代理全部 `ECONNREFUSED` 的诡异问题：

- 现象：Vite dev server 监听在 `[::1]:5173`（IPv6 only），后端监听 `0.0.0.0:8088`（IPv4 only）
- Node.js 的 http-proxy 通过 `localhost:8088` 转发时，Node 18+ 的 `dns.lookup` 默认 `verbatim: true` 会优先尝试 IPv6 `::1`，连接失败后报 `AggregateError [ECONNREFUSED]`
- PowerShell 的 Invoke-RestMethod 可正常访问 `127.0.0.1:8088`，但 Node 代理仍失败（疑似 Windows 防火墙对 node.exe 的特殊限制）
- 方案：放弃 Vite 代理，后端开启 CORS，前端 axios 直接走 `http://127.0.0.1:8088/api/*`
- 验证：CORS preflight OPTIONS 返回 200 + `Access-Control-Allow-Origin: http://localhost:5173`，GET 请求带 Origin 头返回 200 + CORS 头

## 四、端到端验证

### 测试 1：后端 stats 端点

```bash
$ GET /api/stats/today
{"date":"2026-08-04","total_scanned":8,"total_applied":2,"total_skipped":6,
 "blacklist_skipped":2,"duplicate_skipped":0,"low_score_skipped":0,
 "limit_reached":false,"start_time":"2026-08-04T22:47:13","end_time":"2026-08-04T22:49:42"}

$ GET /api/stats/applications?limit=5
{"items":[{"id":8,"company_name":"模拟CV_2_3",...}], "total":8}

$ GET /api/stats/daily?days=3
[{"date":"2026-08-02","total_scanned":0,...},
 {"date":"2026-08-03","total_scanned":0,...},
 {"date":"2026-08-04","total_scanned":8,...}]
```

### 测试 2：TypeScript 类型检查

```bash
$ cd frontend && npx vue-tsc --noEmit
# exit code 0，零错误
```

### 测试 3：浏览器端到端

打开 `http://localhost:5173/?cb=<timestamp>` 强制绕过缓存：

- ✅ Dashboard 4 个 StatCard 显示正确数字：今日扫描 8 / 今日投递 2 / 今日跳过 6 / 黑名单 2
- ✅ Config 页 6 个卡片渲染：预设下拉、关键词表格（NLP/大模型/RAG 行）、滑块、投递参数
- ✅ Monitor 页 4 个卡片渲染：dry_run 开关、状态标签、进度条、决策日志
- ✅ console 无 error 级别报错
- ✅ network 中所有 `/api/*` 请求均 200（URL 为 `http://127.0.0.1:8088/api/*`）

### 测试 4：交互功能

- ✅ Dashboard「立即检测」按钮触发 preflight（浏览器未运行时返回 passed=false + errors 列表）
- ✅ Config「评分预览」按钮输入「Python 后端工程师」+ 公司名后返回决策结果
- ✅ Monitor「启动」按钮（dry_run）后状态变 running，进度条更新

## 五、与方案的差异

| 项 | 方案 | 实际实现 | 原因 |
|----|------|----------|------|
| 前后端通信 | Vite 代理 /api → 8088 | CORS 直连 127.0.0.1:8088/api | Windows 上 Vite 代理 IPv6/IPv4 不通 |
| API 路径前缀 | baseURL 为空 + 路径含 /api | baseURL=http://127.0.0.1:8088/api + 路径不含 /api | 让 store 代码无需关心前缀，统一在 .env 配置 |
| axios 类型 | 默认 AxiosResponse<T> | TypedApi 接口重写为 Promise<T> | 拦截器运行时已解包 resp.data，类型需对齐 |
| StatCard 数据源 | 方案未细化 | 直接调 getTodayStats + useConfigStore.loadConfig | Dashboard 独立获取数据，不依赖 task store |
| 任务完成提示 | 方案未明确 | watch isRunning true→false 时 ElMessage 提示 + stopPolling | 自动化反馈 + 资源清理 |

## 六、遗留事项

### 留下一批（Phase 6.6+）
- **History 投递历史页**：分页表格 + 状态/日期过滤 + 详情抽屉（数据源已就绪：/api/stats/applications）
- **Report BI 报表页**：Chart.js + vue-chartjs 趋势图（数据源已就绪：/api/stats/daily）
- **Settings 系统设置页** + ModelConfig 组件：VLM 配置管理（后端 /api/vlm/* 端点待实现）
- **后端 VLM 配置 API**：get_vlm_config / save_vlm_config / test_model（前端 api/model.ts 已封装）

### 优化项
- Monitor 轮询可改为 SSE（utils/sse.ts 已预留）减少请求数
- Dashboard 任务状态简报可订阅 task store 变化自动刷新
- PreflightCheck 截图预览：当前仅显示路径文本，可加后端 /api/screenshot 静态服务
- Config 关键词编辑器可加拖拽排序

## 七、下一步

进入 **Phase 6.6**（留下一批）：History / Report / Settings 三页实现，或视优先级直接进入 **Phase 7 打包部署**（build/ 目录已有 PyInstaller + Inno Setup 配置）。
