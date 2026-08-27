# Boss 直聘自动投递方案 v3

> 版本：v3.0 | 日期：2026-08-04 | 作者：陈蔚锴
>
> v3.0 变更：VLM 替代 OCR、前后端分离、Git 规范、EXE 打包准备、模型配置 UI、投递前置检测

## 一、方案概述

通过本地 Web 服务 + VLM 视觉理解 + Python 自动化，在用户已登录的浏览器中模拟人工操作 Boss 直聘网页版，实现精准定向投递与批量自动化，并生成每日投递数据报表。

系统采用前后端分离架构，前端 Vue 3 + 后端 FastAPI，开发阶段独立运行，打包阶段前端构建产物嵌入后端，最终封装为单个 EXE 实现傻瓜式部署。视觉识别使用 VLM（Qwen2.5-VL）替代传统 OCR，通过 Ollama 本地部署或远程 API 接入，模型来源由用户在 UI 中自行配置，不强制安装。

### 核心需求

| 编号 | 需求 | 说明 |
|------|------|------|
| 1 | 排除外包公司 | 法本、润建、武汉佰钧成等外包公司自动跳过 |
| 2 | 三天去重 | 同一公司 3 天内不重复投递 |
| 3 | 每日投满 | 投到出现上限提示后自动停止 |
| 4 | 投递 BI | 统计每日投递数据，生成可视化报表 |
| 5 | 定时运行 | TRAE 定时任务每天自动执行 |
| 6 | Web 控制台 | 本地起服务，前端界面配置投递策略 |
| 7 | 定向投递 | 大方向 + 小方向关键词权重配置 |
| 8 | 关键词权重 | 正向加权、负向降权或直接排除 |
| 9 | **VLM 视觉识别** | Qwen2.5-VL 替代 OCR，结构化输出职位信息 |
| 10 | **前后端分离** | Vue 3 前端 + FastAPI 后端，目录清晰 |
| 11 | **模型配置 UI** | 用户自行配置模型来源，不强制下载安装 |
| 12 | **投递前置检测** | 启动前检测简历上传状态 + 方向选定状态 |
| 13 | **一键跳转 Boss** | 页面按钮自动打开浏览器到 Boss 直聘 |
| 14 | **EXE 打包准备** | 规划 PyInstaller 打包，傻瓜式部署 |

## 二、系统架构

```
┌─────────────────────────────────────────────────────────────────┐
│                    用户浏览器（localhost:8088）                     │
│                                                                 │
│  Vue 3 SPA（前端独立构建，打包时嵌入后端）                           │
│                                                                 │
│  ┌──────────┐ ┌──────────┐ ┌──────────┐ ┌──────────┐ ┌───────┐ │
│  │ 控制台    │ │ 投递配置  │ │ 实时监控  │ │ BI 报表  │ │ 设置   │ │
│  │(前置检测) │ │(关键词)  │ │(SSE日志) │ │(图表)    │ │(模型)  │ │
│  └─────┬────┘ └─────┬────┘ └─────┬────┘ └─────┬────┘ └───┬───┘ │
└────────┼────────────┼────────────┼───────────┼──────────┼──────┘
         │  HTTP REST API + SSE                                    │
         ▼            ▼            ▼           ▼          ▼
┌─────────────────────────────────────────────────────────────────┐
│                    FastAPI 后端（localhost:8088）                  │
│                                                                 │
│  ┌──────────┐ ┌──────────┐ ┌──────────┐ ┌──────────┐ ┌───────┐ │
│  │Config API│ │Task API  │ │Stats API │ │Model API │ │Log API│ │
│  └────┬─────┘ └────┬─────┘ └────┬─────┘ └────┬─────┘ └───┬───┘ │
│       └─────────────┴────────────┴────────────┴───────────┘     │
│                          Service Layer                           │
│  ┌───────────┐  ┌───────────┐  ┌───────────┐  ┌─────────────┐  │
│  │ 投递引擎   │  │ 评分引擎   │  │ VLM 引擎   │  │ 前置检测引擎  │  │
│  │ (Worker)  │  │ (Scorer)  │  │ (Vision)  │  │ (Preflight) │  │
│  └─────┬─────┘  └───────────┘  └─────┬─────┘  └─────────────┘  │
│        │                             │                           │
│        ▼                             ▼                           │
│  ┌──────────────┐          ┌──────────────────────┐             │
│  │ pyautogui    │          │  Ollama / Remote API  │             │
│  │ 操作执行层    │          │  Qwen2.5-VL / GPT-4o  │             │
│  └──────────────┘          └──────────────────────┘             │
│                                                                 │
│  ┌──────────────────────────────────────────────────────┐       │
│  │  数据层：SQLite + YAML 配置 + 日志文件                  │       │
│  └──────────────────────────────────────────────────────┘       │
└─────────────────────────────────────────────────────────────────┘
                         │
                         ▼
┌─────────────────────────────────────────────────────────────────┐
│              浏览器（Boss 直聘页面）                               │
│              用户手动登录，脚本操作页面                              │
└─────────────────────────────────────────────────────────────────┘
```

## 三、目录结构

### 3.1 顶层结构

```
boss_auto/
├── frontend/                    # 前端项目（Vue 3 + Vite + TypeScript）
├── backend/                     # 后端项目（FastAPI + Python）
├── build/                       # 打包构建相关
├── docs/                        # 文档
│   └── api.md                   # API 文档
├── .gitignore
├── README.md
└── LICENSE
```

### 3.2 前端目录结构

```
frontend/
├── public/
│   └── favicon.ico
├── src/
│   ├── api/                     # API 请求层
│   │   ├── index.ts             # Axios 实例 + 拦截器
│   │   ├── config.ts            # 配置管理 API
│   │   ├── task.ts              # 任务控制 API
│   │   ├── stats.ts             # 数据统计 API
│   │   ├── model.ts             # 模型配置 API
│   │   ├── preflight.ts         # 前置检测 API
│   │   └── types.ts             # API 响应类型定义
│   ├── assets/                  # 静态资源
│   │   ├── images/
│   │   └── icons/
│   ├── components/              # 通用组件
│   │   ├── KeywordEditor.vue    # 关键词编辑器（增删改权重）
│   │   ├── ScorePreview.vue     # 评分预览面板
│   │   ├── LogViewer.vue        # 实时日志查看器（SSE）
│   │   ├── ModelConfig.vue      # 模型配置面板
│   │   ├── PreflightCheck.vue   # 前置检测清单
│   │   └── StatCard.vue         # 统计卡片
│   ├── layouts/
│   │   └── MainLayout.vue       # 主布局（侧边栏 + 顶栏）
│   ├── views/                   # 页面视图
│   │   ├── Dashboard.vue        # 控制台首页（前置检测 + 启动按钮）
│   │   ├── Config.vue           # 投递配置页
│   │   ├── Monitor.vue          # 实时监控页
│   │   ├── Report.vue           # BI 报表页
│   │   ├── History.vue          # 投递历史页
│   │   └── Settings.vue         # 系统设置页（模型配置）
│   ├── stores/                  # Pinia 状态管理
│   │   ├── config.ts            # 配置状态
│   │   ├── task.ts              # 任务状态
│   │   └── model.ts             # 模型状态
│   ├── router/
│   │   └── index.ts             # 路由配置
│   ├── styles/
│   │   ├── variables.css        # CSS 变量（主题色）
│   │   └── global.css           # 全局样式
│   ├── utils/
│   │   ├── sse.ts               # SSE 事件源工具
│   │   └── format.ts            # 格式化工具
│   ├── App.vue
│   ├── main.ts
│   └── env.d.ts
├── index.html
├── package.json
├── tsconfig.json
├── vite.config.ts
└── .env.development             # 开发环境变量（VITE_API_BASE=http://localhost:8088）
```

### 3.3 后端目录结构

```
backend/
├── app/
│   ├── __init__.py
│   ├── main.py                  # FastAPI 应用入口
│   ├── api/                     # API 路由层
│   │   ├── __init__.py
│   │   ├── router.py            # 路由聚合
│   │   ├── config.py            # 配置管理接口
│   │   ├── task.py              # 任务控制接口
│   │   ├── stats.py             # 数据统计接口
│   │   ├── model.py             # 模型配置接口
│   │   ├── preflight.py         # 前置检测接口
│   │   └── log.py               # 日志查询接口
│   ├── core/                    # 核心业务逻辑
│   │   ├── __init__.py
│   │   ├── browser.py           # 浏览器控制（查找窗口、前置、截图）
│   │   ├── vlm.py               # VLM 视觉识别引擎
│   │   ├── action.py            # 操作执行（点击、输入、滚动）
│   │   ├── detector.py          # 状态检测（上限提示、验证码、异常）
│   │   ├── scorer.py            # 职位评分引擎
│   │   ├── filter.py            # 职位筛选引擎
│   │   ├── preflight.py         # 投递前置检测引擎
│   │   └── worker.py            # 投递任务执行器
│   ├── models/                  # 数据模型
│   │   ├── __init__.py
│   │   ├── schemas.py           # Pydantic 请求/响应模型
│   │   └── database.py          # SQLite 数据库操作
│   ├── services/                # 服务层
│   │   ├── __init__.py
│   │   ├── config_service.py    # 配置读写服务
│   │   ├── task_service.py      # 任务生命周期管理
│   │   └── report_service.py    # BI 报表生成服务
│   └── utils/                   # 工具函数
│       ├── __init__.py
│       ├── logger.py            # 日志配置
│       └── paths.py             # 路径管理（兼容开发/打包环境）
├── config/
│   ├── default.yaml             # 默认配置（关键词、黑名单、评分规则）
│   └── model_config.yaml        # 模型配置（来源、端点、模型名）
├── data/                        # 运行时数据（gitignore）
│   ├── boss_auto.db             # SQLite 数据库
│   └── templates/               # 按钮模板图片
│       ├── btn_chat.png         # "立即沟通"按钮模板
│       ├── btn_next_page.png    # 下一页按钮模板
│       └── popup_limit.png      # 上限提示弹窗模板
├── logs/                        # 日志文件（gitignore）
├── report/
│   └── output/                  # 生成的 HTML 报表（gitignore）
├── tests/                       # 测试
│   ├── test_scorer.py
│   ├── test_vlm.py
│   └── test_preflight.py
├── requirements.txt
├── requirements-dev.txt         # 开发依赖（pytest, pyinstaller等）
└── run.py                       # 开发启动脚本
```

### 3.4 打包构建目录

```
build/
├── boss_auto.spec               # PyInstaller 打包配置
├── hooks/                       # PyInstaller hooks
│   └── hook-uvicorn.py
├── build_frontend.bat           # 前端构建脚本
├── build_exe.bat                # 后端打包脚本
├── build_all.bat                # 一键全量构建
└── installer/                   # Inno Setup 安装包（可选）
    └── boss_auto.iss
```

## 四、环境搭建

### 4.1 开发环境

```powershell
# === 后端 ===
# 创建 conda 环境（E 盘）
E:\Miniconda3\Scripts\conda.exe create --prefix E:\envs\boss_auto python=3.10 -y
conda activate E:\envs\boss_auto

# 安装后端依赖
cd E:\desktop\简历\boss_auto\backend
pip install -r requirements.txt

# === 前端 ===
# 安装 Node.js 18+（如未安装）
# https://nodejs.org/

# 安装前端依赖
cd E:\desktop\简历\boss_auto\frontend
npm install

# === VLM 模型（可选，非必须） ===
# 安装 Ollama
# https://ollama.com/download
# 拉取视觉模型（用户自行决定）
# ollama pull qwen2.5vl:3b
```

### 4.2 开发启动

```powershell
# 终端 1：启动后端（端口 8088）
conda activate E:\envs\boss_auto
cd E:\desktop\简历\boss_auto\backend
python run.py

# 终端 2：启动前端（端口 5173，自动代理到后端）
cd E:\desktop\简历\boss_auto\frontend
npm run dev

# 浏览器访问 http://localhost:5173
```

### 4.3 生产启动（打包后）

```powershell
# 双击 BossAuto.exe 即可
# 自动启动后端服务 → 自动打开浏览器 → localhost:8088
```

## 五、前端设计

### 5.1 技术选型

| 层面 | 技术 | 说明 |
|------|------|------|
| 框架 | Vue 3 (Composition API) | 响应式、组合式 API |
| 构建 | Vite 5 | 极速 HMR、构建产物小 |
| 语言 | TypeScript | 类型安全 |
| UI 库 | Element Plus | 企业级组件库 |
| 状态 | Pinia | Vue 3 官方推荐 |
| 路由 | Vue Router 4 | SPA 路由 |
| HTTP | Axios | 请求拦截、错误处理 |
| 图表 | Chart.js + vue-chartjs | 折线/饼图/柱状图 |
| 实时 | EventSource (SSE) | 投递日志实时推送 |

### 5.2 页面路由

| 页面 | 路由 | 功能 |
|------|------|------|
| 控制台首页 | `/` | 前置检测 + 快捷操作 + 配置摘要 |
| 投递配置 | `/config` | 方向/关键词/权重/黑名单 |
| 实时监控 | `/monitor` | 投递过程实时日志 |
| BI 报表 | `/report` | 每日投递数据可视化 |
| 投递历史 | `/history` | 历史投递记录 |
| 系统设置 | `/settings` | 模型配置 + 应用设置 |

### 5.3 控制台首页（核心页面）

```
┌──────────────────────────────────────────────────────────────┐
│  Boss直聘自动投递控制台          [前往Boss直聘] [系统设置]      │
├──────────────────────────────────────────────────────────────┤
│                                                              │
│  ── 投递前置检测 ──────────────────────────────────────────  │
│                                                              │
│  ✅ Edge 浏览器已运行                                         │
│  ✅ Boss 直聘已登录                                           │
│  ❌ 简历未上传（完整度: 0%）                                   │
│     → 请前往 Boss 直聘「我的简历」页面完善简历                  │
│  ❌ 未检测到投递方向                                           │
│     → 请在 Boss 直聘搜索目标职位（如「NLP算法工程师」）          │
│                                                              │
│  [重新检测]                                                   │
│                                                              │
│  ── 快捷操作 ─────────────────────────────────────────────  │
│                                                              │
│  今日已投递: 0 / 80       上次运行: 2026-08-03 09:15 (87个)   │
│                                                              │
│  [启动投递]  ← 前置检测未通过时禁用，hover 提示原因             │
│                                                              │
│  ── 当前配置摘要 ─────────────────────────────────────────  │
│  方向: NLP/大模型 | 城市: 杭州,深圳 | 薪资: 25-40K            │
│  正向: NLP(10) 大模型(9) RAG(8) Agent(8)                      │
│  负向: CV(-8) 计算机视觉(-8) 目标检测(-6)                      │
│  [修改配置]                                                   │
└──────────────────────────────────────────────────────────────┘
```

### 5.4 投递配置页

```
┌──────────────────────────────────────────────────────────────┐
│  投递配置                                          [保存配置]  │
├──────────────────────────────────────────────────────────────┤
│                                                              │
│  ── 投递方向 ──────────────────────────────────────────────  │
│  预设模板: [NLP/大模型方向 ▼] [加载]                          │
│  大方向: [算法工程师 ▼]   城市: [杭州 ▼] [深圳 ▼] [+]        │
│  薪资范围: [25K] ─── [40K]                                   │
│                                                              │
│  ── 正向关键词（加分） ────────────────────────── [+添加] ──  │
│  ┌──────────────────────────────────────────────────────┐   │
│  │  关键词          权重                              操作│   │
│  │  NLP            ██████████ 10              [排除][删除]│   │
│  │  大模型          █████████  9               [排除][删除]│   │
│  │  RAG            ████████    8               [排除][删除]│   │
│  │  Agent          ████████    8               [排除][删除]│   │
│  └──────────────────────────────────────────────────────┘   │
│                                                              │
│  ── 负向关键词（减分/排除） ───────────────────── [+添加] ──  │
│  ┌──────────────────────────────────────────────────────┐   │
│  │  关键词          权重      模式                      操作│   │
│  │  计算机视觉      -████████ 8  ○减分 ○排除          [删除]│   │
│  │  CV             -████████ 8  ○减分 ●排除          [删除]│   │
│  │  目标检测        -██████   6  ●减分 ○排除          [删除]│   │
│  └──────────────────────────────────────────────────────┘   │
│                                                              │
│  ── 评分规则 ─────────────────────────────────────────────  │
│  基础分: [50]    投递阈值: [40]                               │
│                                                              │
│  ── 评分预览 ─────────────────────────────────────────────  │
│  职位标题: [NLP算法工程师-RAG方向______________] [评分]       │
│  结果: 50 + NLP(10) + 大模型(9) + RAG(8) = 77 ✅ 投递        │
│                                                              │
│  ── 外包黑名单 ───────────────────────────────────────────  │
│  [法本] [润建] [佰钧成] [软通动力] [中软国际]...  [+添加]     │
│                                                              │
│  ── 投递参数 ─────────────────────────────────────────────  │
│  每日上限: [80]   去重天数: [3]   间隔: [20个/30-60秒]       │
└──────────────────────────────────────────────────────────────┘
```

### 5.5 系统设置页（模型配置）

```
┌──────────────────────────────────────────────────────────────┐
│  系统设置                                                     │
├──────────────────────────────────────────────────────────────┤
│                                                              │
│  ── 视觉识别模型配置 ─────────────────────────────────────  │
│                                                              │
│  模型来源：                                                   │
│  ● 本地 Ollama（推荐，完全离线）                               │
│  ○ 远程 API（OpenAI 兼容格式）                                │
│  ○ 禁用视觉识别（仅模板匹配，精度降低）                         │
│                                                              │
│  ┌── 本地 Ollama 配置 ──────────────────────────────────┐   │
│  │                                                      │   │
│  │  Ollama 状态：🟢 运行中 (localhost:11434)             │   │
│  │  API 地址：[http://localhost:11434            ]       │   │
│  │                                                      │   │
│  │  可用视觉模型：                                       │   │
│  │  ┌────────────────────────┐                          │   │
│  │  │ qwen2.5vl:3b      ▼   │  ← 自动检测已安装模型      │   │
│  │  └────────────────────────┘                          │   │
│  │  [刷新模型列表]                                       │   │
│  │                                                      │   │
│  │  ℹ 未检测到视觉模型？在终端运行：                      │   │
│  │     ollama pull qwen2.5vl:3b                        │   │
│  │  [查看安装教程]                                       │   │
│  │                                                      │   │
│  │  [测试连接]  → ✅ 连接成功，模型响应耗时 1.2s          │   │
│  └──────────────────────────────────────────────────────┘   │
│                                                              │
│  ┌── 远程 API 配置（选择远程时显示）──────────────────────┐   │
│  │                                                      │   │
│  │  API Endpoint: [https://api.openai.com/v1     ]     │   │
│  │  API Key:      [sk-****************************    ] │   │
│  │  模型名称:     [gpt-4o                        ]     │   │
│  │                                                      │   │
│  │  [测试连接]  → ✅ 连接成功                            │   │
│  └──────────────────────────────────────────────────────┘   │
│                                                              │
│  ┌── 禁用模式说明 ───────────────────────────────────────┐   │
│  │  视觉识别将被禁用，系统仅使用 OpenCV 模板匹配。         │   │
│  │  ⚠ 精度显著降低，无法识别职位详情，仅能定位按钮。       │   │
│  └──────────────────────────────────────────────────────┘   │
│                                                              │
│  [保存配置]                                                   │
│                                                              │
│  ── 应用信息 ─────────────────────────────────────────────  │
│  版本: v3.0    数据目录: E:\desktop\简历\boss_auto\data      │
│  日志目录: E:\desktop\简历\boss_auto\logs                    │
└──────────────────────────────────────────────────────────────┘
```

### 5.6 实时监控页

```
┌──────────────────────────────────────────────────────────────┐
│  实时投递监控                              [暂停] [继续] [停止]│
├──────────────────────────────────────────────────────────────┤
│                                                              │
│  状态: 运行中 | 已投: 32 | 跳过: 18 | 运行: 15min            │
│  ████████████████░░░░░░░░  40% (32/80)                      │
│                                                              │
│  ┌──────────────────────────────────────────────────────┐   │
│  │  实时日志（SSE 推送）                        [清空]   │   │
│  │                                                      │   │
│  │  09:15:03 [投递] 杭州XX科技 - NLP算法工程师 - 30K    │   │
│  │  09:14:58 [跳过] 法本信息 - 外包公司黑名单命中        │   │
│  │  09:14:45 [投递] 杭州YY科技 - 大模型工程师 - 35K     │   │
│  │  09:14:30 [跳过] 视觉算法 - CV关键词排除             │   │
│  │  09:14:12 [投递] 深圳ZZ科技 - RAG工程师 - 28K        │   │
│  │  09:13:55 [休息] 已投20个，休息45秒...               │   │
│  └──────────────────────────────────────────────────────┘   │
│                                                              │
│  当前操作: 正在扫描第3页职位列表...                          │
└──────────────────────────────────────────────────────────────┘
```

### 5.7 BI 报表页

```
┌──────────────────────────────────────────────────────────────┐
│  投递BI报表                       日期: [2026-08-04 ▼]       │
├──────────────────────────────────────────────────────────────┤
│                                                              │
│  ┌────────┐ ┌────────┐ ┌────────┐ ┌────────┐ ┌────────┐    │
│  │ 投递数  │ │ 扫描数  │ │ 命中率  │ │外包跳过│ │重复跳过│    │
│  │   87   │ │  156   │ │ 55.8%  │ │   42   │ │   27   │    │
│  └────────┘ └────────┘ └────────┘ └────────┘ └────────┘    │
│                                                              │
│  ┌─────────────────────────┐  ┌─────────────────────────┐  │
│  │   7日投递趋势 (折线图)   │  │   投递方向分布 (饼图)    │  │
│  └─────────────────────────┘  └─────────────────────────┘  │
│                                                              │
│  ┌─────────────────────────┐  ┌─────────────────────────┐  │
│  │   薪资分布 (柱状图)      │  │   城市分布 (柱状图)      │  │
│  └─────────────────────────┘  └─────────────────────────┘  │
│                                                              │
│  ── 当日投递明细 ──────────────────────────────────────────  │
│  时间    | 公司         | 职位           | 薪资  | 评分      │
│  09:15   | 杭州XX科技   | NLP算法工程师  | 30K   | 77        │
│  09:14   | 杭州YY科技   | 大模型工程师   | 35K   | 72        │
└──────────────────────────────────────────────────────────────┘
```

## 六、后端设计

### 6.1 模块职责

| 模块 | 职责 |
|------|------|
| `api/` | HTTP 路由，请求校验，响应序列化 |
| `core/vlm.py` | VLM 调用封装（Ollama / Remote API 双通道） |
| `core/browser.py` | 浏览器窗口查找、前置、截图 |
| `core/action.py` | pyautogui 鼠标/键盘操作执行 |
| `core/detector.py` | 页面状态检测（上限/验证码/异常） |
| `core/scorer.py` | 职位评分引擎 |
| `core/filter.py` | 黑名单匹配 + 去重检查 |
| `core/preflight.py` | 投递前置检测（简历/方向/登录） |
| `core/worker.py` | 投递任务主循环 |
| `models/` | Pydantic 模型 + SQLite 操作 |
| `services/` | 业务逻辑编排 |
| `utils/` | 日志、路径管理 |

### 6.2 路径管理（兼容开发/打包环境）

```python
# backend/app/utils/paths.py
import sys
import os
from pathlib import Path

def get_app_root() -> Path:
    """获取应用根目录，兼容开发环境和 PyInstaller 打包环境"""
    if getattr(sys, 'frozen', False):
        # PyInstaller 打包后，exe 所在目录
        return Path(sys.executable).parent
    else:
        # 开发环境，backend/ 的上级目录
        return Path(__file__).parent.parent.parent.parent

def get_data_dir() -> Path:
    """数据目录"""
    d = get_app_root() / "data"
    d.mkdir(parents=True, exist_ok=True)
    return d

def get_config_dir() -> Path:
    """配置目录"""
    if getattr(sys, 'frozen', False):
        return get_app_root() / "config"
    else:
        return Path(__file__).parent.parent.parent / "config"

def get_db_path() -> Path:
    return get_data_dir() / "boss_auto.db"

def get_template_dir() -> Path:
    return get_data_dir() / "templates"

def get_log_dir() -> Path:
    d = get_app_root() / "logs"
    d.mkdir(parents=True, exist_ok=True)
    return d

def get_frontend_dir() -> Path:
    """前端静态文件目录（打包后嵌入）"""
    if getattr(sys, 'frozen', False):
        return get_app_root() / "frontend_dist"
    else:
        return Path(__file__).parent.parent.parent.parent / "frontend" / "dist"
```

### 6.3 FastAPI 入口

```python
# backend/app/main.py
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from app.api.router import api_router
from app.utils.paths import get_frontend_dir
from app.models.database import init_db
import uvicorn

app = FastAPI(title="Boss直聘自动投递", version="3.0")

# 注册 API 路由
app.include_router(api_router, prefix="/api")

# 挂载前端静态资源（打包后）
frontend_dir = get_frontend_dir()
if frontend_dir.exists():
    app.mount("/assets", StaticFiles(directory=frontend_dir / "assets"), name="assets")

    @app.get("/{full_path:path}")
    async def serve_spa(full_path: str):
        """SPA fallback：所有非 API 路由返回 index.html"""
        return FileResponse(frontend_dir / "index.html")

init_db()  # 初始化数据库

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8088)
```

## 七、VLM 视觉识别方案

### 7.1 VLM vs OCR 选型结论

| 维度 | Tesseract OCR | VLM (Qwen2.5-VL) |
|------|--------------|-------------------|
| 中文识别准确率 | 中等，小字/彩色背景易出错 | 优秀，接近 GPT-4o |
| 结构化输出 | 只返回原始文本，需自行切分 | 直接输出 JSON，一次解析整页 |
| UI 状态检测 | 需每种状态单独模板匹配 | 一句话描述即可 |
| 页面改版容忍度 | 低 | 高，理解语义而非像素 |
| 单次推理速度 | ~0.5s/截图 | ~1-4s/截图（本地 GPU） |
| 部署复杂度 | 低 | 中（需 Ollama） |

**结论：采用 VLM，本地 Ollama 部署优先，远程 API 备选，禁用模式兜底。**

### 7.2 VLM 引擎封装

```python
# backend/app/core/vlm.py
import base64
import requests
import json
import logging
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

class VLMEngine:
    """视觉语言模型引擎，支持 Ollama 本地 / 远程 API / 禁用三种模式"""

    def __init__(self, config: dict):
        self.mode = config.get("mode", "ollama")  # ollama / remote / disabled
        self.config = config

    def _encode_image(self, image_path: str) -> str:
        with open(image_path, "rb") as f:
            return base64.b64encode(f.read()).decode()

    def recognize_jobs(self, screenshot_path: str) -> dict:
        """识别职位列表截图，返回结构化数据"""
        if self.mode == "disabled":
            return {"jobs": [], "page_state": "unknown", "error": "VLM disabled"}

        prompt = """分析这张Boss直聘职位列表截图，返回JSON格式：
{
  "jobs": [
    {"company": "公司名", "title": "职位名", "salary": "薪资范围", "city": "城市", "tags": ["标签1","标签2"]}
  ],
  "page_state": "normal | limit_popup | captcha | login_expired",
  "has_limit_popup": false,
  "has_captcha": false
}
只返回JSON，不要其他文字。"""

        return self._call_vlm(screenshot_path, prompt)

    def check_preflight(self, screenshot_path: str) -> dict:
        """前置检测：分析页面状态"""
        if self.mode == "disabled":
            return {"logged_in": None, "resume_uploaded": None, "has_direction": None}

        prompt = """分析这张Boss直聘页面截图，返回JSON格式：
{
  "logged_in": true/false,
  "resume_uploaded": true/false,
  "resume_completeness": "high/medium/low/none",
  "has_search_direction": true/false,
  "current_page": "home/jobs/resume/chat/other"
}
只返回JSON，不要其他文字。"""

        return self._call_vlm(screenshot_path, prompt)

    def _call_vlm(self, image_path: str, prompt: str) -> dict:
        """统一调用接口"""
        img_b64 = self._encode_image(image_path)

        if self.mode == "ollama":
            return self._call_ollama(img_b64, prompt)
        elif self.mode == "remote":
            return self._call_remote(img_b64, prompt)
        else:
            return {"error": "VLM disabled"}

    def _call_ollama(self, img_b64: str, prompt: str) -> dict:
        """调用本地 Ollama"""
        url = self.config.get("ollama_url", "http://localhost:11434")
        model = self.config.get("ollama_model", "qwen2.5vl:3b")

        try:
            resp = requests.post(f"{url}/api/chat", json={
                "model": model,
                "messages": [{"role": "user", "content": prompt, "images": [img_b64]}],
                "format": "json",
                "stream": False
            }, timeout=30)
            resp.raise_for_status()
            content = resp.json()["message"]["content"]
            return json.loads(content)
        except Exception as e:
            logger.error(f"Ollama VLM 调用失败: {e}")
            return {"error": str(e)}

    def _call_remote(self, img_b64: str, prompt: str) -> dict:
        """调用远程 OpenAI 兼容 API"""
        url = self.config.get("remote_url", "")
        api_key = self.config.get("remote_api_key", "")
        model = self.config.get("remote_model", "gpt-4o")

        try:
            resp = requests.post(f"{url}/chat/completions", json={
                "model": model,
                "messages": [{
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{img_b64}"}}
                    ]
                }],
                "response_format": {"type": "json_object"}
            }, headers={"Authorization": f"Bearer {api_key}"}, timeout=30)
            resp.raise_for_status()
            content = resp.json()["choices"][0]["message"]["content"]
            return json.loads(content)
        except Exception as e:
            logger.error(f"Remote VLM 调用失败: {e}")
            return {"error": str(e)}

    def test_connection(self) -> dict:
        """测试模型连接"""
        if self.mode == "ollama":
            try:
                url = self.config.get("ollama_url", "http://localhost:11434")
                resp = requests.get(f"{url}/api/tags", timeout=5)
                models = [m["name"] for m in resp.json().get("models", [])]
                return {"success": True, "models": models}
            except Exception as e:
                return {"success": False, "error": str(e)}
        elif self.mode == "remote":
            try:
                # 发送一个简单文本请求测试
                url = self.config.get("remote_url", "")
                api_key = self.config.get("remote_api_key", "")
                model = self.config.get("remote_model", "")
                resp = requests.post(f"{url}/chat/completions", json={
                    "model": model,
                    "messages": [{"role": "user", "content": "ping"}],
                    "max_tokens": 5
                }, headers={"Authorization": f"Bearer {api_key}"}, timeout=10)
                resp.raise_for_status()
                return {"success": True}
            except Exception as e:
                return {"success": False, "error": str(e)}
        else:
            return {"success": True, "message": "禁用模式，无需连接"}
```

### 7.3 视觉识别 + 模板匹配混合架构

```
截图
  ├─ VLM (Qwen2.5-VL)     → 结构化数据（公司名/职位/薪资/页面状态）
  ├─ OpenCV 模板匹配       → 按钮坐标定位（"立即沟通"按钮位置）
  └─ 评分引擎              → 基于 VLM 返回的结构化数据计算得分
```

VLM 负责"读"（理解页面内容），模板匹配负责"定位"（找到按钮坐标点击）。

## 八、模型配置系统

### 8.1 配置数据结构

```yaml
# config/model_config.yaml
vlm:
  mode: "ollama"              # ollama / remote / disabled

  # 本地 Ollama 配置
  ollama_url: "http://localhost:11434"
  ollama_model: "qwen2.5vl:3b"   # 用户从下拉列表选择

  # 远程 API 配置（OpenAI 兼容格式）
  remote_url: ""               # 如 https://api.openai.com/v1
  remote_api_key: ""
  remote_model: ""             # 如 gpt-4o

  # 通用参数
  timeout: 30                  # 请求超时秒数
  max_retries: 2               # 失败重试次数
```

### 8.2 模型配置 API

| 方法 | 路径 | 功能 |
|------|------|------|
| GET | `/api/model/config` | 获取当前模型配置 |
| POST | `/api/model/config` | 保存模型配置 |
| GET | `/api/model/status` | 检测 Ollama 运行状态 + 已安装模型列表 |
| POST | `/api/model/test` | 测试当前配置的连接 |
| GET | `/api/model/suggest` | 获取推荐模型列表及安装命令 |

### 8.3 推荐模型列表

| 模型 | 显存需求 | 精度 | 速度 | 安装命令 |
|------|---------|------|------|---------|
| qwen2.5vl:3b | ~3GB | 良好 | 快 | `ollama pull qwen2.5vl:3b` |
| qwen2.5vl:7b | ~5GB | 优秀 | 中 | `ollama pull qwen2.5vl:7b` |
| minicpm-v:8b | ~6GB | 优秀 | 中 | `ollama pull minicpm-v:8b` |
| llava:7b | ~5GB | 一般 | 中 | `ollama pull llava:7b` |

用户可在设置页查看此列表，自行决定安装哪个模型，系统不强制。

### 8.4 禁用模式降级策略

当 VLM 禁用或连接失败时，系统降级为纯模板匹配模式：

| 功能 | VLM 模式 | 禁用模式 |
|------|---------|---------|
| 职位信息识别 | VLM 一次返回全部字段 | 无法识别，跳过评分 |
| 页面状态检测 | VLM 语义理解 | 模板匹配上限弹窗 |
| 前置检测 | VLM 分析页面 | 仅检测浏览器进程 |
| 按钮定位 | OpenCV 模板匹配 | OpenCV 模板匹配 |
| 投递策略 | 精准评分投递 | 盲投（仅黑名单过滤） |

## 九、投递前置检测

### 9.1 检测流程

```
用户点击「启动投递」或定时任务触发
            │
            ▼
┌───────────────────────────────┐
│  Step 1: 浏览器检测             │
│  - Edge 是否运行               │
│  - 是否在 Boss 直聘页面         │
└───────────┬───────────────────┘
            │ 通过
            ▼
┌───────────────────────────────┐
│  Step 2: 截图 + VLM 分析       │
│  - 是否已登录                   │
│  - 简历是否已上传               │
│  - 简历完整度                   │
│  - 是否已搜索职位方向            │
└───────────┬───────────────────┘
            │
            ▼
┌───────────────────────────────┐
│  Step 3: 结果判定               │
│  全部通过 → 允许启动投递        │
│  任一失败 → 返回检测结果+引导    │
└───────────────────────────────┘
```

### 9.2 前置检测引擎

```python
# backend/app/core/preflight.py
import subprocess
import psutil
from app.core.browser import BrowserController
from app.core.vlm import VLMEngine
from app.utils.logger import get_logger

logger = get_logger(__name__)

class PreflightChecker:
    """投递前置检测引擎"""

    def __init__(self, vlm: VLMEngine, browser: BrowserController):
        self.vlm = vlm
        self.browser = browser

    def run_all(self) -> dict:
        """执行全部前置检测，返回结果"""
        results = {
            "browser_running": False,
            "on_boss_page": False,
            "logged_in": False,
            "resume_uploaded": False,
            "resume_completeness": "unknown",
            "has_direction": False,
            "screenshot_path": None,
            "errors": []
        }

        # Step 1: 浏览器检测
        results["browser_running"] = self._check_browser()
        if not results["browser_running"]:
            results["errors"].append("Edge 浏览器未运行，请先打开 Edge")
            return results

        # Step 2: 是否在 Boss 直聘
        results["on_boss_page"] = self._check_boss_page()
        if not results["on_boss_page"]:
            results["errors"].append("当前不在 Boss 直聘页面")
            return results

        # Step 3: VLM 分析页面状态
        screenshot = self.browser.take_screenshot()
        results["screenshot_path"] = screenshot

        if self.vlm.mode != "disabled":
            analysis = self.vlm.check_preflight(screenshot)
            results["logged_in"] = analysis.get("logged_in", False)
            results["resume_uploaded"] = analysis.get("resume_uploaded", False)
            results["resume_completeness"] = analysis.get("resume_completeness", "unknown")
            results["has_direction"] = analysis.get("has_search_direction", False)

            if not results["logged_in"]:
                results["errors"].append("Boss 直聘未登录，请先登录")
            if not results["resume_uploaded"]:
                results["errors"].append("简历未上传，请前往「我的简历」完善简历")
            if not results["has_direction"]:
                results["errors"].append("未检测到投递方向，请先搜索目标职位")
        else:
            # 禁用模式，无法检测，给出警告
            results["errors"].append("VLM 已禁用，无法自动检测简历和方向，请手动确认")

        return results

    def _check_browser(self) -> bool:
        """检测 Edge 是否运行"""
        for proc in psutil.process_iter(["name"]):
            if "msedge" in proc.info["name"].lower():
                return True
        return False

    def _check_boss_page(self) -> bool:
        """检测是否在 Boss 直聘页面"""
        try:
            # 通过窗口标题判断
            import win32gui
            window = self.browser.find_boss_window()
            return window is not None
        except Exception:
            return False

    @property
    def all_passed(self) -> bool:
        """是否全部检测通过"""
        result = self.run_all()
        return len(result["errors"]) == 0
```

### 9.3 「前往 Boss 直聘」按钮

```python
# backend/app/api/preflight.py
import webbrowser
from fastapi import APIRouter

router = APIRouter()

@router.post("/open-boss")
async def open_boss():
    """打开浏览器跳转到 Boss 直聘"""
    webbrowser.open("https://www.zhipin.com/web/geek/job-recommend")
    return {"success": True, "url": "https://www.zhipin.com"}

@router.get("/preflight")
async def run_preflight(vlm=Depends(get_vlm), browser=Depends(get_browser)):
    """执行前置检测"""
    checker = PreflightChecker(vlm, browser)
    result = checker.run_all()
    return result
```

前端调用：

```typescript
// frontend/src/api/preflight.ts
import { api } from './index'

export const openBoss = () => api.post('/preflight/open-boss')
export const runPreflight = () => api.get('/preflight')
```

```vue
<!-- Dashboard.vue 中的按钮 -->
<el-button type="primary" size="large" @click="handleOpenBoss">
  前往 Boss 直聘
</el-button>
```

## 十、关键词权重评分系统

### 10.1 评分模型

```
职位总分 = 基础分 + Σ(正向关键词命中权重) + Σ(负向关键词命中权重)

判断逻辑:
  - 任一"排除"关键词命中 → 直接跳过（一票否决）
  - 总分 < 投递阈值 → 跳过
  - 总分 >= 投递阈值 → 投递
```

### 10.2 配置数据结构

```yaml
# config/default.yaml
scoring:
  base_score: 50
  threshold: 40

  positive_keywords:
    - keyword: "NLP"
      weight: 10
      mode: "boost"
    - keyword: "大模型"
      weight: 9
      mode: "boost"
    - keyword: "RAG"
      weight: 8
      mode: "boost"
    - keyword: "Agent"
      weight: 8
      mode: "boost"
    - keyword: "智能体"
      weight: 7
      mode: "boost"
    - keyword: "LangChain"
      weight: 6
      mode: "boost"
    - keyword: "Transformer"
      weight: 6
      mode: "boost"
    - keyword: "微调"
      weight: 5
      mode: "boost"
    - keyword: "LoRA"
      weight: 5
      mode: "boost"

  negative_keywords:
    - keyword: "计算机视觉"
      weight: -8
      mode: "penalty"
    - keyword: "CV"
      weight: -8
      mode: "exclude"           # 命中即排除
    - keyword: "图像处理"
      weight: -6
      mode: "penalty"
    - keyword: "目标检测"
      weight: -6
      mode: "penalty"
    - keyword: "嵌入式"
      weight: -5
      mode: "penalty"
    - keyword: "前端"
      weight: 0
      mode: "exclude"
```

### 10.3 评分引擎

```python
# backend/app/core/scorer.py
class JobScorer:
    def __init__(self, config: dict):
        self.base_score = config['scoring']['base_score']
        self.threshold = config['scoring']['threshold']
        self.positive = config['scoring']['positive_keywords']
        self.negative = config['scoring']['negative_keywords']

    def score(self, job_title: str, job_desc: str = "") -> dict:
        text = f"{job_title} {job_desc}".lower()
        score = self.base_score
        reasons = []

        # 排除关键词（一票否决）
        for kw in self.negative:
            if kw['mode'] == 'exclude' and kw['keyword'].lower() in text:
                return {'score': 0, 'should_apply': False,
                        'reasons': [f"排除关键词命中: {kw['keyword']}"]}

        # 正向加分
        for kw in self.positive:
            if kw['keyword'].lower() in text:
                score += kw['weight']
                reasons.append(f"+{kw['weight']} {kw['keyword']}")

        # 负向减分
        for kw in self.negative:
            if kw['mode'] == 'penalty' and kw['keyword'].lower() in text:
                score += kw['weight']
                reasons.append(f"{kw['weight']} {kw['keyword']}")

        return {'score': score, 'should_apply': score >= self.threshold, 'reasons': reasons}
```

### 10.4 预设方向模板

```yaml
presets:
  nlp_focus:
    name: "NLP/大模型方向"
    description: "侧重NLP、大模型、RAG、Agent，弱化CV/视觉"
    positive:
      - {keyword: "NLP", weight: 10}
      - {keyword: "大模型", weight: 9}
      - {keyword: "LLM", weight: 9}
      - {keyword: "RAG", weight: 8}
      - {keyword: "Agent", weight: 8}
      - {keyword: "智能体", weight: 7}
      - {keyword: "LangChain", weight: 6}
      - {keyword: "Transformer", weight: 6}
      - {keyword: "微调", weight: 5}
    negative:
      - {keyword: "计算机视觉", weight: -8, mode: "penalty"}
      - {keyword: "CV", weight: 0, mode: "exclude"}
      - {keyword: "图像处理", weight: -6, mode: "penalty"}
      - {keyword: "目标检测", weight: -6, mode: "penalty"}

  algorithm_general:
    name: "算法通用方向"
    description: "不设强偏好，仅排除明显不匹配的"
    positive:
      - {keyword: "算法", weight: 5}
      - {keyword: "AI", weight: 4}
    negative: []

  fullstack:
    name: "全栈方向"
    description: "算法+工程均可"
    positive:
      - {keyword: "全栈", weight: 8}
      - {keyword: "Python", weight: 5}
      - {keyword: "Vue", weight: 4}
      - {keyword: "Node", weight: 4}
    negative: []
```

## 十一、API 接口设计

| 方法 | 路径 | 功能 |
|------|------|------|
| **配置管理** | | |
| GET | `/api/config` | 获取当前投递配置 |
| POST | `/api/config` | 保存投递配置 |
| PUT | `/api/config/keywords` | 更新关键词权重 |
| GET | `/api/config/presets` | 获取预设方向模板 |
| POST | `/api/config/preset/{name}` | 加载预设方向 |
| POST | `/api/score/preview` | 预览职位标题评分 |
| **任务控制** | | |
| POST | `/api/task/start` | 启动投递任务（含前置检测） |
| POST | `/api/task/stop` | 停止投递任务 |
| GET | `/api/task/status` | 获取任务运行状态 |
| GET | `/api/task/logs` | 实时日志（SSE 推送） |
| **前置检测** | | |
| GET | `/api/preflight` | 执行前置检测 |
| POST | `/api/preflight/open-boss` | 打开浏览器跳转 Boss 直聘 |
| **模型配置** | | |
| GET | `/api/model/config` | 获取模型配置 |
| POST | `/api/model/config` | 保存模型配置 |
| GET | `/api/model/status` | 检测 Ollama 状态 + 模型列表 |
| POST | `/api/model/test` | 测试模型连接 |
| GET | `/api/model/suggest` | 获取推荐模型列表 |
| **数据统计** | | |
| GET | `/api/stats/daily/{date}` | 获取某日统计数据 |
| GET | `/api/stats/trend` | 获取7日趋势数据 |
| GET | `/api/history` | 获取投递历史记录 |
| GET | `/api/blacklist` | 获取/管理黑名单 |
| POST | `/api/blacklist/add` | 添加黑名单公司 |

## 十二、核心投递流程

```
用户点击「启动投递」
        │
        ▼
┌───────────────────────────────────────────┐
│  0. 前置检测                                │
│     - 浏览器运行？Boss登录？简历上传？方向？  │
│     - 全部通过 → 继续                       │
│     - 任一失败 → 返回错误+引导，不启动       │
└──────────────────┬────────────────────────┘
                   │ 通过
                   ▼
┌───────────────────────────────────────────┐
│  1. 初始化                                  │
│     - 加载配置（关键词/黑名单/阈值/模型）     │
│     - 检查今日是否已运行                     │
│     - 前置浏览器窗口                        │
└──────────────────┬────────────────────────┘
                   ▼
┌───────────────┬───────────────────────────┐
│               │  2. 循环处理职位             │
│   ┌───────────▼────────────┐               │
│   │  截图 → VLM 识别        │               │
│   │  返回JSON: 所有职位信息  │               │
│   │  + 页面状态              │               │
│   └───────────┬────────────┘               │
│               ▼                            │
│   ┌───────────────────────┐                │
│   │  页面状态检测           │                │
│   │  上限弹窗？验证码？     │                │
│   └───────┬───────┬───────┘                │
│       是  │       │ 否                     │
│           ▼       ▼                        │
│   ┌──────────┐  ┌──────────────────────┐   │
│   │ 结束投递  │  │  遍历 VLM 返回的职位   │   │
│   │ 生成报表  │  │  ┌────────────────┐  │   │
│   └──────────┘  │  │ 黑名单匹配？    │  │   │
│                 │  └────┬───────┬───┘  │   │
│                 │   是  │  否   │      │   │
│                 │   跳过 │       ▼      │   │
│                 │        │  ┌────────┐ │   │
│                 │        │  │3天去重？│ │   │
│                 │        │  └──┬───┬─┘ │   │
│                 │        │  是 │  否│   │   │
│                 │        │  跳过│    ▼   │   │
│                 │        │      │ 评分？│   │
│                 │        │      └──┬──┬┘│   │
│                 │        │     低分 │  │高分│  │
│                 │        │      跳过│  ▼   │   │
│                 │        │          │ 点击 │   │
│                 │        │          │「沟通」│  │
│                 │        │          └──┬───┘│   │
│                 │        │             │记录 │   │
│                 │        └─────────────┘    │   │
│                 └───────────┬───────────────┘   │
│                             ▼                   │
│                    滚动/翻页，下一页             │
└─────────────────────────────┬───────────────────┘
                              ▼
┌───────────────────────────────────────────┐
│  3. 结束：达到上限 / 无更多职位              │
│     - 生成 BI 报表 → HTML                   │
│     - 更新 daily_stats 表                   │
│     - SSE 推送完成通知                      │
└───────────────────────────────────────────┘
```

## 十三、外包公司黑名单

```yaml
blacklist:
  companies:
    - 法本
    - 法本信息
    - 润建
    - 润建股份
    - 武汉佰钧成
    - 佰钧成
    - 软通动力
    - 中软国际
    - 文思海辉
    - 文思
    - 海辉
    - 博彦科技
    - 博彦
    - 神州数码
    - 上海新致
    - 新致软件
    - 大宇宙
    - 中电金信
    - 普华永道信息技术
    - 印孚瑟斯
    - 塔塔
    - 易宝软件
    - 华胜天成
    - 柯莱特
    - 联通智网

  keywords:
    - 外包
    - 驻场
    - 人力
    - 派遣
    - 顾问有限公司
```

## 十四、数据库设计

```sql
-- 投递记录表
CREATE TABLE applications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    company_name TEXT NOT NULL,
    job_title TEXT,
    salary TEXT,
    city TEXT,
    job_score INTEGER,
    score_reasons TEXT,               -- JSON
    apply_time DATETIME DEFAULT CURRENT_TIMESTAMP,
    status TEXT DEFAULT 'applied',    -- applied / skipped / failed
    skip_reason TEXT                  -- blacklist / duplicate / low_score / limit_reached
);

-- 每日统计表
CREATE TABLE daily_stats (
    date TEXT PRIMARY KEY,
    total_scanned INTEGER DEFAULT 0,
    total_applied INTEGER DEFAULT 0,
    total_skipped INTEGER DEFAULT 0,
    blacklist_skipped INTEGER DEFAULT 0,
    duplicate_skipped INTEGER DEFAULT 0,
    low_score_skipped INTEGER DEFAULT 0,
    limit_reached BOOLEAN DEFAULT 0,
    start_time DATETIME,
    end_time DATETIME
);

-- 配置版本表
CREATE TABLE config_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    config_json TEXT,
    changed_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    changed_by TEXT DEFAULT 'web'
);

-- 前置检测记录表
CREATE TABLE preflight_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    check_time DATETIME DEFAULT CURRENT_TIMESTAMP,
    browser_running BOOLEAN,
    on_boss_page BOOLEAN,
    logged_in BOOLEAN,
    resume_uploaded BOOLEAN,
    resume_completeness TEXT,
    has_direction BOOLEAN,
    screenshot_path TEXT,
    errors TEXT                       -- JSON array
);
```

## 十五、EXE 打包方案

### 15.1 打包架构

```
开发环境：
  frontend/ (Vue 3)  →  npm run build  →  frontend/dist/
                                                │
  backend/ (FastAPI) + frontend/dist/  →  PyInstaller  →  BossAuto.exe
                                                                      │
                                                                      ├── Python 运行时
                                                                      ├── FastAPI + 依赖
                                                                      ├── 前端静态文件
                                                                      ├── 默认配置
                                                                      └── 模板图片

打包后目录：
  BossAuto/
  ├── BossAuto.exe               # 主程序（双击运行）
  ├── config/                    # 配置文件
  │   ├── default.yaml
  │   └── model_config.yaml
  ├── data/
  │   └── templates/             # 按钮模板图片
  └── logs/                      # 运行日志（自动创建）
```

### 15.2 PyInstaller 配置

```python
# build/boss_auto.spec
import sys
from pathlib import Path

block_cipher = None

a = Analysis(
    ['../backend/run.py'],
    pathex=['../backend'],
    binaries=[],
    datas=[
        # 前端构建产物
        ('../frontend/dist', 'frontend_dist'),
        # 默认配置
        ('../backend/config/default.yaml', 'config'),
        ('../backend/config/model_config.yaml', 'config'),
        # 模板图片
        ('../backend/data/templates', 'data/templates'),
    ],
    hiddenimports=[
        'uvicorn.logging',
        'uvicorn.loops',
        'uvicorn.loops.auto',
        'uvicorn.protocols',
        'uvicorn.protocols.http',
        'uvicorn.protocols.http.auto',
        'uvicorn.protocols.websockets',
        'uvicorn.protocols.websockets.auto',
        'uvicorn.lifespan',
        'uvicorn.lifespan.on',
    ],
    hookspath=['hooks'],
    cipher=block_cipher,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    name='BossAuto',
    console=False,           # 无控制台窗口
    icon='build/icon.ico',
    onefile=False,           # 目录模式（启动更快）
    upx=True,
)
```

### 15.3 构建脚本

```bat
@echo off
:: build/build_all.bat - 一键构建

echo [1/3] 构建前端...
cd /d "%~dp0\..\frontend"
call npm install
call npm run build
if errorlevel 1 (
    echo 前端构建失败！
    exit /b 1
)

echo [2/3] 打包后端...
cd /d "%~dp0\..\backend"
call E:\Miniconda3\Scripts\conda.bat activate E:\envs\boss_auto
pyinstaller ..\build\boss_auto.spec --distpath ..\dist --workpath ..\build\temp
if errorlevel 1 (
    echo 后端打包失败！
    exit /b 1
)

echo [3/3] 构建完成！
echo 输出目录: %~dp0\..\dist\BossAuto\
echo 双击 BossAuto.exe 即可运行。
pause
```

### 15.4 傻瓜式部署流程

```
用户拿到 BossAuto.zip
    │
    ▼
解压到任意目录（如 D:\BossAuto\）
    │
    ▼
双击 BossAuto.exe
    │
    ▼
程序自动启动 FastAPI 服务 (localhost:8088)
    │
    ▼
程序自动打开默认浏览器到控制台首页
    │
    ▼
首次使用引导：
  1. 系统设置 → 配置模型（可选，不配置也能用降级模式）
  2. 投递配置 → 设置关键词权重
  3. 点击「前往 Boss 直聘」→ 登录 + 上传简历 + 搜索职位
  4. 回到控制台 → 点击「重新检测」→ 全部通过
  5. 点击「启动投递」
```

## 十六、Git 规范

### 16.1 分支策略

```
main          生产分支，保持可发布状态
├── develop   开发主线
│    ├── feature/vlm-engine      VLM 引擎开发
│    ├── feature/preflight       前置检测开发
│    ├── feature/frontend-ui     前端界面开发
│    └── feature/exe-packaging   EXE 打包
└── hotfix/xxx                   紧急修复
```

### 16.2 提交规范

```
<type>(<scope>): <subject>

type:    feat | fix | docs | style | refactor | test | chore | build
scope:   frontend | backend | vlm | scorer | preflight | config | build
subject: 简短描述（中文）

示例：
  feat(vlm): 集成 Qwen2.5-VL 视觉识别引擎
  feat(frontend): 添加模型配置页面
  fix(scorer): 修复排除关键词大小写匹配问题
  build: 配置 PyInstaller 打包脚本
```

### 16.3 .gitignore 要点

```
# Python
__pycache__/
*.pyc
*.egg-info/
.env

# Node
node_modules/
frontend/dist/

# 运行时数据
backend/data/*.db
backend/logs/
backend/report/output/

# 打包产物
dist/
build/temp/
*.spec.bak

# IDE
.vscode/
.idea/
```

## 十七、本地服务启动

### 17.1 开发启动脚本

```python
# backend/run.py
import uvicorn

if __name__ == "__main__":
    uvicorn.run(
        "app.main:app",
        host="0.0.0.0",
        port=8088,
        reload=True,
        log_level="info"
    )
```

### 17.2 生产启动（打包后）

```python
# 打包后 run.py 的行为
import uvicorn
import webbrowser
import threading
import sys
from pathlib import Path

def open_browser():
    """延迟打开浏览器"""
    import time
    time.sleep(2)
    webbrowser.open("http://localhost:8088")

if __name__ == "__main__":
    # 打包后自动打开浏览器
    if getattr(sys, 'frozen', False):
        threading.Thread(target=open_browser, daemon=True).start()

    uvicorn.run("app.main:app", host="0.0.0.0", port=8088, log_level="warning")
```

### 17.3 访问方式

- 开发环境：`http://localhost:5173`（前端 dev server，代理 API 到 8088）
- 生产环境：`http://localhost:8088`（FastAPI 直接服务前端）
- 手机访问（同局域网）：`http://<电脑IP>:8088`

## 十八、TRAE 定时任务

```yaml
name: "Boss直聘每日自动投递"
cron_expression: "0 9 * * 1-5"
timezone: "Asia/Shanghai"
message: |
  执行 Boss 直聘自动投递任务：
  1. 确认本地服务已启动（http://localhost:8088）
  2. 如服务未启动，执行：E:\desktop\简历\boss_auto\dist\BossAuto\BossAuto.exe
  3. 调用 POST http://localhost:8088/api/task/start 启动投递
  4. 等待任务完成，查看 GET http://localhost:8088/api/task/status
  5. 生成 BI 报表路径：E:\desktop\简历\boss_auto\backend\report\output\
  6. 如果投递数为 0，检查 Edge 登录状态并通知用户
```

## 十九、异常处理

| 异常场景 | 处理策略 |
|----------|----------|
| 浏览器未打开 | API 返回错误，前端提示用户打开浏览器 |
| 未登录 Boss 直聘 | 前置检测拦截，红色告警，不启动任务 |
| 简历未上传 | 前置检测拦截，提示前往简历页面 |
| 未选定投递方向 | 前置检测拦截，提示先搜索职位 |
| VLM 未配置/连接失败 | 降级为模板匹配模式，前端显示警告 |
| 滑块验证码出现 | 暂停任务，SSE 推送通知，等待用户手动完成 |
| VLM 返回格式异常 | 重试 2 次，仍失败则跳过当前卡片 |
| 页面加载超时 | 等待 10s 后刷新 |
| 连续 5 次识别失败 | 暂停 60s，截图保存 |
| 服务端口被占用 | 自动切换到 8089 |

## 二十、实施计划

| 阶段 | 内容 | 预计工时 |
|------|------|----------|
| Phase 1 | 项目骨架 + Git 初始化 + 目录结构 | 0.5 小时 |
| Phase 2 | 后端框架（FastAPI + 数据库 + 路径管理） | 2 小时 |
| Phase 3 | VLM 引擎（Ollama/Remote/Disabled 三模式） | 2 小时 |
| Phase 4 | 前置检测引擎（浏览器检测 + VLM 分析） | 1.5 小时 |
| Phase 5 | 核心引擎（browser + action + scorer + worker） | 3 小时 |
| Phase 6 | 前端框架（Vue 3 + 路由 + 布局 + API 层） | 2 小时 |
| Phase 7 | 前端页面（Dashboard + Config + Settings） | 3 小时 |
| Phase 8 | 前端页面（Monitor + Report + History） | 2 小时 |
| Phase 9 | 模板截图 + 联调测试 | 2 小时 |
| Phase 10 | PyInstaller 打包 + 傻瓜式部署验证 | 2 小时 |
| Phase 11 | 试运行 + 调优 | 持续 |

## 二十一、风险与应对

| 风险 | 影响 | 应对 |
|------|------|------|
| Boss 直聘页面改版 | VLM 提示词失效 | VLM 有泛化能力，小幅改版不影响；大幅改版更新提示词 |
| VLM 幻觉（编造不存在的信息） | 误判职位信息 | 关键字段（公司名）与黑名单做模糊匹配，容错率高 |
| Ollama 未安装 | 无法使用 VLM | 降级为模板匹配模式，UI 引导用户安装 |
| 显存不足 | VLM 推理失败 | 推荐 3B 模型，显存占用低；自动降级 |
| 账号被风控 | 投递受限 | 频率控制 + 随机间隔 + 日限 80 |
| 浏览器窗口被遮挡 | 截图错误 | 启动时自动前置最大化 |
| 服务未启动时定时触发 | 任务失败 | 定时任务先检测服务，未启动则先启动 |
| 打包后体积过大 | 部署不便 | UPX 压缩 + 排除不必要的包 |
