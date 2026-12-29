# Douyin Comment DM — 抖音评论私信自动化

基于 **VLM 视觉识别 + 像素状态分类 + 坐标自动化** 的抖音电脑版评论私信工具：在视频流打开评论区，识别评论用户头像与昵称，逐个进入主页并发送私信，同时把每次点击与发送结果落到中心数据库（Docker PostgreSQL，单机默认本机 SQLite），便于多机共用统计和复盘。

当前版本：**v3.3.27**（见 `backend/config/default.yaml`）

---

## 功能特性

| 模块 | 说明 |
|------|------|
| 评论识别 | VLM 识别评论用户昵称与头像归一化坐标，再与像素检测到的真实头像列配对，避免昵称与头像错位；本屏无待处理候选时自动逐层点击「展开N条回复 / 展开更多」，新露出的回复头像同样进入点击私信流程 |
| 状态机流程 | `feed → comments → profile → dm/dm_inbox → sent → close → comments`，每一步先判定界面状态再动作 |
| 发送校验 | 从消息列表进入会话时核对面板昵称；模糊匹配容忍 OCR 噪音，避免给错人发私信 |
| 异步会话等待 | 新会话列表加载时固定等待目标用户刷新到首位，避免误点旧会话 |
| 去重与限速 | 数据库 + 内存双重去重，支持每日上限、去重天数、滚动幅度、点击抖动与等待参数配置 |
| 事件记录 | 每次头像点击、跳过、失败、发送都落库，并关联发送内容与面板昵称 |
| 统计报表 | 今日点击数、发送数、去重用户数、跳过原因分布与多日趋势 |
| 悬浮窗 | 运行时只保留终端进度浮窗，实时显示当前步骤与本轮用户处理状态 |

## 技术栈

- **后端**：Python 3.10+ / FastAPI / uvicorn / PyAutoGUI / Pillow / NumPy / SciPy / SQLAlchemy / SQLite / PostgreSQL
- **前端**：Vue 3 / TypeScript / Element Plus / Pinia / Vue Router / Chart.js / Vite
- **识别**：VLM（Ollama 本地或远程 API）负责昵称/按钮识别，像素分类负责快速状态判断
- **平台**：macOS / Windows 窗口枚举、前置与截图

## 环境要求

- Python 3.10+，Node.js 18+
- 抖音电脑版已登录，并停在视频流界面
- 已配置 VLM（Ollama 本地模型或远程 API）；抖音流程依赖 VLM 识别昵称与界面元素

## 快速开始

```bash
# 1. 启动后端（端口 8088）
./start_server.sh start

# 2. 启动前端开发服务
cd frontend
npm install
npm run dev
```

浏览器打开 `http://localhost:5173`。服务管理：

```bash
./start_server.sh status
./start_server.sh stop
```

`start_server.sh` 会依次从环境变量、项目根目录 `.env.local`、交互式输入读取 `DEEPSEEK_API_KEY` 与 `DATABASE_URL`，不会把密钥写入源码（模板见 `.env.example`）。未配置 `DATABASE_URL` 时沿用本机 SQLite；多机部署按下方「多机运行与共用中心数据库」配置。

## 核心配置

配置文件：`backend/config/default.yaml`

```yaml
douyin:
  message: 你好
  daily_limit: 150
  dedup_days: 30
  max_iterations: 100
  click_jitter: 3
  click_delay: 0.06
  front_throttle: 1.2
  scroll_clicks: 7
  users_per_video: 5            # 每个视频最多点击处理多少个头像；0 = 不自动切换
  next_video_scroll_clicks: 1   # 视频流下滑多少个滚轮步数算切到下一条视频
  cycle_enabled: true           # 「点头像 → 返回评论区点下一个」周期节奏开关
  cycle_min_seconds: 30         # 随机周期最短秒数
  cycle_max_seconds: 40         # 随机周期最长秒数
  intent_keywords: []           # 命中任一/全部才私信；空=不过滤
  exclude_intent_keywords: []   # 命中任一直接跳过
  intent_match_mode: any        # any | all
  templates:
    - name: 默认
      text: "你好，看到你的评论，方便聊聊吗？"
  template_strategy: round_robin  # round_robin | random
  wait:
    after_click: 1.5
    after_open_comments: 2.0
    after_avatar: 2.5
    after_private_msg: 2.5
    after_send: 0.7
    between_users: 0.2
    after_next_video: 1.0
    inbox_settle: 2.2
```

`inbox_settle` 是消息列表异步加载等待时间。目标用户刷新到首位前不要点击第一行，否则会误点旧会话。

每个视频处理到 `users_per_video` 个头像后，会自动关闭评论区、在视频流下滑到下一条视频、重新打开评论区继续；全局去重仍跨视频生效，不会把已私信用户再处理一遍。

节奏控制：开启 `cycle_enabled` 后，点击头像时随机取 `cycle_min_seconds`~`cycle_max_seconds` 的目标时长并计时，回到评论区确认要点下一个头像时只补齐 `目标 - 已耗时`，期间动作本身变慢不会叠加等待；关闭开关即完全不控节奏，秒数误填 0 也会兜底为 1 秒。

截流筛选与话术：

- `intent_keywords` 用于从评论正文中筛高意向用户；为空时不过滤。
- `exclude_intent_keywords` 命中任一关键词直接跳过。
- `templates` 支持变量 `{username}`、`{comment}`、`{video}`，其中 `{video}` 渲染为当前视频序号。
- 私信文案统一在话术模板里配置；`douyin.message` 仅作后端兜底（模板为空或显式传 `message` 时生效），前端不再单独展示，避免与模板重复。

主页身份筛选（排除同行），在前端「运行配置 → 主页身份筛选（排除同行）」或 `douyin.profile_filter` 中配置：

- 作品数、关注数、粉丝数、获赞数、抖音号位数各有一项独立开关与可配置阈值，默认全部关闭。
- 任一开关打开后，进入用户主页时会额外识别一次顶部资料区；已开启的条件要求**严格大于**阈值（默认 `> 20 / 200 / 100 / 100 / 9`）。
- 任一已开启条件不满足或主页身份识别失败，即跳过私信，记录跳过原因并计入 `profile_filter_skipped`；不点击私信按钮、不发送任何消息。
- `video_date_enabled` 打开后，还会在主页点开第一个作品并识别发布日期，要求发布日期**严格晚于** `video_date_min`（默认 `2026-01-01`），看完后返回主页再决定是否点私信；主页无作品、未找到作品封面或日期无法识别时放行，避免误杀真实客户。

## 统计口径

- `clicked_count`：真实点击评论头像的次数
- `sent_count`：成功发送私信的次数
- `unique_users`：当日成功私信的去重用户数（昵称模糊匹配）
- `duplicate_skipped`：已私信过而跳过的用户数
- `mismatch_skipped`：会话对象不匹配而放弃发送的次数
- `failed_skipped`：输入或发送失败次数
- `intent_skipped`：评论未命中意向关键词而跳过的次数
- `profile_filter_skipped`：主页身份信息不符合硬性条件而跳过的次数
- `recovered_count`：误点或异常页面自动纠正的次数
- `replied_count`：已标记回复的用户数

## 账号维度隔离（为矩阵预留）

启动任务前必须在前端顶栏**手动填写「当前账号」**（任意账号名，无预设下拉，建议与本机登录的抖音号对应；输入后回车或失焦生效，自动记在本地浏览器，刷新不丢），如 `account_a`；该标识会写入 `douyin_click_events.account` 与 `douyin_messages.account`（老库自动迁移补列）：

- 去重按账号隔离：`is_douyin_user_messaged_recently(username, days, account=...)` 只查该账号 `N` 天内的发送记录，昵称模糊匹配保持不变。因此 A 账号私信过的用户，B 账号仍可正常触达。
- 今日上限按账号隔离：`daily_limit` 只统计当前账号的 `sent` 记录，不会多账号共享额度。
- 历史记录 `/api/stats/events` 返回 `account` 字段，并支持 `account` 过滤，便于后续按账号查看与汇总。
- 历史旧数据没有账号值，不会命中任何具名账号的去重查询。

## 多机运行与共用中心数据库

每台电脑各自运行点击操作（各自登录抖音客户端，鼠标/截图都发生在本机），**共用主电脑 Docker 里的 PostgreSQL 中心库**；搜索关键词、意向词与话术仍由各机 `backend/config/default.yaml` 独立配置。

1. 主电脑安装 Docker / OrbStack 后启动中心库（数据保存在 Docker 卷 `douyin_pgdata`，不落在项目目录）：

```bash
DB_PASSWORD=<强密码> docker compose up -d
# 或把 DB_PASSWORD 写入 .env.local 后：docker compose --env-file .env.local up -d
docker compose ps        # 期望 douyin_center_db 状态 healthy
```

   主电脑防火墙放行 TCP `5432`（仅可信内网），固定局域网 IP（如 `192.168.1.200`），Docker/OrbStack 设为开机自启且主机不要休眠（主机离线时从机无法写库）。

2. 主电脑与每台从机的 `.env.local` 填入同一条中心库地址和各自的 DeepSeek 密钥：

```bash
DEEPSEEK_API_KEY=sk-你的密钥
DATABASE_URL=postgresql://douyin:<强密码>@192.168.1.200:5432/douyin
ROLE=host                      # 仅主电脑设置，从机不设（默认 slave）
```

   内网环境的真实数据库账号密码见 `docs/新机数据库凭证.md`（按用户确认随仓库提交）；`DEEPSEEK_API_KEY` 仍只在各机 `.env.local` 中不入仓。

3. 每台从机 `git clone` 本项目、`pip install -r backend/requirements.txt`，各自登录自己的抖音号，用与抖音号一一对应的 `account` 标识启动任务（如 `account_a`、`account_b`）：相同 `account` 跨机共享去重与每日上限，不同 `account` 之间隔离。搜索关键词、意向词与话术是各机本地配置，可在前端「运行配置」修改，或在控制台启动任务时直接填 `search_keyword`（覆盖 `backend/config/default.yaml`），各机互不干扰。启动时 `init_db()` 会自动幂等建表，之后所有点击、私信、去重、每日上限与历史统计都直接读写中心库，**全局去重即时生效**，无需运行 `sync_report.py`（中心库模式下 `/api/sync/ingest` 已禁用上报）。

4. 主电脑可用 `HOST=0.0.0.0 ./start_server.sh start`（Windows：`.\start_server.ps1 -BindHost 0.0.0.0 start`）开放后台，其他电脑访问 `http://192.168.1.200:8088` 查看统一数据。

**汇总数据在哪看**（按账号维度，无需记录机器 ID；主电脑 `.env.local` 设 `ROLE=host`，从机不设）：

- **主机视图**（`ROLE=host`，`GET /api/health` 返回 `role=host`）：控制台「今日各账号汇总」显示**今日活跃账号数**与每个账号的点击/发送/去重明细；清空顶栏账号时上方卡片为**全部账号合计**，填写或点击某账号时为该账号跨所有机器的今日合计。
- **从机视图**（默认 `slave`）：控制台只显示**本机今日账号**表与「今日登了几个账号」，按本机浏览器当天记录的使用过的账号从中心库取数，不展示其他机器的全账号汇总；本机未填账号时上方卡片显示本机今日合计。
- 「私信历史」支持按账号筛选；「数据报表」为全部账号的多日趋势。接口 `GET /api/stats/accounts` 返回按账号分组汇总与 `account_count`。

> 旧版「各机本地 SQLite + `sync_report.py` 定时汇总」代码保留兼容，但中心库模式下不再使用。

## 兜底与边界处理

页面-动作契约（`PAGE_ACTION_CONTRACT`）明确每个界面只允许执行对应动作，越界先纠正再继续：

- `feed`：只点右侧评论图标；发布日期页返回失败时下一轮只允许返回主页，不点评论按钮。
- `comments`：只点头像或滚动，绝不点私信/发送；未点过主页私信按钮前，底部评论输入框不得触发私信分支。
- `profile`：发完私信后只返回评论区；未发时只点右上角「私信」按钮，并校验坐标落在按钮区，避免误点顶部搜索框。
- `dm` / `dm_inbox`：只有点过主页私信按钮（或有明确目标用户上下文）才允许点会话与发消息；发送前从会话列表进入的路径还会核对面板昵称。
- `other`：未知界面只允许按 Esc / 统一纠正回退，不做业务点击。

异常兜底：

- 截图失败会重新前置窗口重试 3 次；连续 3 轮失败则明确报错停止，避免静默空转。
- 关键动作后校验是否进入预期页面，未切换成功则触发 `_recover_to_safe_state()`：关闭误开的私信面板或返回评论区，同时清空 `_dm_expected`、`_after_send`、`_pending_user`、评论识别缓存，并把悬空的点击事件标记为失败。
- 返回按钮、关闭 X、评论图标等一律先按区域实时检测，失败回退 VLM 识别；**识别不到就不盲点任何固定比例坐标**，改为按 Esc 或等待下一轮重新识别，避免不同页面布局差异导致点错。
- 连续 15 步无进展或登录/验证码界面会出现明确告警，需要人工介入而非绕过。
- `converted_count`：已标记转化的用户数
- `total_skipped`：跳过总数

历史明细同时记录来源视频序号、点击昵称、头像截图坐标、评论正文、命中意向词、话术模板、发送内容、回复/转化状态与跳过原因。转化状态可在历史页手动标记。

## 目录结构

```
auto_click/
├── backend/
│   ├── app/
│   │   ├── api/            # FastAPI 路由：config / model / stats / task / logs / calibration / sync
│   │   ├── core/           # 抖音状态机、窗口截图、VLM/OCR、动作执行
│   │   ├── models/         # SQLite / PostgreSQL 中心库数据模型与事件记录
│   │   ├── services/       # 配置服务
│   │   └── utils/          # 路径、日志
│   ├── config/             # 运行配置
│   └── tests/              # 无 GUI 依赖的单元测试
├── frontend/
│   └── src/
│       ├── views/          # 控制台 / 监控 / 运行配置 / 历史 / 报表 / 实时日志 / 设置
│       ├── components/     # 悬浮终端 / 模型配置 / 结果弹窗
│       ├── stores/         # Pinia 状态
│       └── api/            # 后端接口封装
├── start_server.sh         # macOS 后端服务启动/停止/状态脚本
├── start_server.ps1        # Windows 后端服务启动/停止/状态脚本
├── docker-compose.yml      # 主电脑 Docker PostgreSQL 中心库
├── .env.example            # 密钥与中心库地址配置模板
└── docs/api.md             # API 说明
```

运行时数据写入用户数据目录。数据库沿用历史文件名以保留既有私信记录，前端不再展示任何历史平台概念。

## 验证

```bash
# 后端
cd backend && python -m pytest tests -q

# 前端
cd frontend && npm run build
```

## 免责声明

本工具仅用于个人学习与效率实验。请遵守平台规则，合理控制运行频率，对账号风控后果自行负责。
