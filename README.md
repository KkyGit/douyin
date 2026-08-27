# BossAuto — Boss直聘自动投递桌面助手

基于 **VLM 视觉识别 + 坐标自动化** 的 Boss直聘职位自动投递工具。Python FastAPI 后端 + Vue3 桌面前端（PyWebView 独立窗口），本地识别本地决策，简历数据不出本机。

当前版本：**v3.3.26**（见 [docs/changelog.md](docs/changelog.md)）

---

## 功能特性

| 模块 | 说明 |
|------|------|
| 职位识别 | VLM（qwen3-vl:4b 本地 Ollama）识别职位列表：公司/职位/薪资/城市/猎头标记/卡片坐标 |
| 智能评分 | 大方向关键词必选过滤 → 正/负向关键词加权评分 → 阈值投递，exclude 模式一票否决 |
| 投递过滤 | 黑名单公司、N 天内去重、最低薪资、猎头/代招开关、期望地区（省→市→区级联，最多 3 个） |
| 自动投递 | 三步基本法：点击卡片 → 点击「立即沟通」→ 点击「留在此页」，全程坐标缓存盲点 |
| 容错兜底 | 地址栏 URL 实时监听（非 jobs 页立即恢复）、点击后 chat 页检测、点击落点校验、像素级卡片网格自愈 |
| 悬浮窗 | 识别完成即列出本轮拟投名单，投递状态实时刷新（待投/投递中/已投/跳过/失败） |
| 数据统计 | SQLite 投递历史、每日统计、投递报告导出 |
| 埋点日志 | `action_trace.log` 记录每次鼠标点击的 target/actual/delta 与坐标计算链路，专查坐标 bug |

## 技术栈

**后端**：Python 3.10+ / FastAPI 0.115 / uvicorn / PyAutoGUI + win32 API / OpenCV / Pillow / SQLite
**前端**：Vue 3.5 / TypeScript / Element Plus 2.9 / Pinia / Vue Router / Chart.js / Vite 5
**模型**：Ollama 本地 `qwen3-vl:4b`（VLM 识别 + OCR 同模型，可切换 remote API）
**打包**：PyInstaller（EXE）+ Inno Setup（安装包）

## 环境要求

- Windows 10/11（多显示器已适配，DPI 感知）
- Python 3.10+，Node.js 18+
- [Ollama](https://ollama.com/) + `qwen3-vl:4b` 模型（或配置远程 VLM API）
- Edge 浏览器（已登录 Boss直聘）

## 快速开始（开发）

```powershell
# 1. 后端（端口 8088，被占用自动回落 8089）
cd backend
pip install -r requirements.txt
python run.py

# 2. 前端（端口 5173）
cd frontend
npm install
npm run dev
```

生产环境直接运行安装包产物 `BossAuto.exe`（PyWebView 独立窗口，无控制台黑框）。

## 目录结构

```
boss_auto/
├── backend/
│   ├── app/
│   │   ├── api/            # FastAPI 路由（task/config/calibrate/stats/preflight）
│   │   ├── core/           # 核心：worker(投递主流程) action(鼠标) browser(窗口截图)
│   │   │                   #       vlm/ocr(识别) filter(过滤) scorer(评分)
│   │   ├── models/          # SQLite database
│   │   ├── services/        # 配置服务（default.yaml / blacklist / model_config）
│   │   └── utils/           # paths / logger（含 action_trace 埋点）
│   ├── config/              # 运行配置（打包后首次复制到 %APPDATA%\BossAuto\config）
│   ├── tests/               # 单元/集成测试（无 GUI 依赖）
│   └── run.py / start.py    # 开发入口 / 打包入口
├── frontend/
│   └── src/
│       ├── views/           # Dashboard / Monitor / Config / History / Report / Settings
│       ├── components/      # 悬浮窗进度 / 关键词编辑 / 模型配置 / 引导
│       ├── stores/          # Pinia（config / task / model）
│       └── api/             # axios 直连后端（CORS 模式，非 proxy）
├── build/                   # boss_auto.spec / installer/boss_auto.iss / verify_pkg.py
├── docs/                    # basic_flow.md（基本法）/ changelog.md（改动档案）
└── .trae/skills/            # 见下「开发规范」
```

**运行时数据**：数据库/配置/日志/报告统一写入 `%APPDATA%\BossAuto\`，安装到系统保护目录也不受权限影响。

## 核心配置（backend/config/default.yaml）

```yaml
scoring:                 # 评分：base_score 50 分起步，threshold 40 分投递
  required_keywords: [...]   # 大方向必选（命中任一才进入评分）
  positive_keywords: [...]  # 加分项（NLP +10 / 大模型 +9 / RAG +8 ...）
  negative_keywords: [...]  # 减分项与 exclude 一票否决
delivery:
  daily_limit: 100       # 每日投递上限（Boss 平台限制 150）
  dedup_days: 3          # N 天内已投递的公司跳过
  salary_min: 0           # 最低薪资(K)，0 = 不限
  include_headhunter: true    # 猎头职位开关
  include_agent: true         # 代招职位开关
  preferred_locations: []     # 期望地区 [[省,市] 或 [省,市,区]]，空 = 不限
```

模型端点配置：`backend/config/model_config.yaml`（VLM/OCR 支持 ollama / remote / local / disabled 四模式）。

## 开发规范（重要）

本项目用 **skills + docs 固化设计决策**，改动前必读：

| 资产 | 何时读 |
|------|--------|
| [.trae/skills/boss-auto-design-philosophy](.trae/skills/boss-auto-design-philosophy/SKILL.md) | 改投递流程 / 加任何验证判断逻辑之前 |
| [docs/basic_flow.md](docs/basic_flow.md) | 动三步投递基本法、坐标逻辑之前 |
| [.trae/skills/changelog-first](.trae/skills/changelog-first/SKILL.md) + [docs/changelog.md](docs/changelog.md) | 改任何代码之前（查历史坑）；改完之后（立即归档） |
| [.trae/skills/boss-auto-packaging](.trae/skills/boss-auto-packaging/SKILL.md) | 打包发布时 |
| [.trae/skills/frontend-doc-first](.trae/skills/frontend-doc-first/SKILL.md) | 写前端 UI 之前（先查 Element Plus 官方文档） |

**设计哲学一句话**：坐标 = 免判断（缓存坐标闭眼点）；兜底 = 地址栏监听 + 点击后检测（事前能不判断就不判断）；功能加越多 bug 越多。

## 测试

```powershell
cd backend/tests
python -m pytest . -v        # 全量（卡片网格 / Y匹配 / 按钮盲点 / 点击守卫 / 埋点 / plan ...）
```

测试全部无 GUI 依赖（mock 截图与鼠标），打包前必须全过。

## 打包发布

```powershell
# 完整流程见 .trae/skills/boss-auto-packaging/SKILL.md（含改动检测与产物验证）
# 产物：build/installer/BossAuto_Setup_<ver>.exe（安装包，自带进程自动结束）
#       dist/BossAuto/BossAuto.exe（便携版）
```

## 免责声明

本工具仅用于个人求职效率提升，模拟人工操作频率受限速（批间隔 30~60 分钟），请合理使用，对账号风控后果自负。
