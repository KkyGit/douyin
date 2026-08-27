# BossAuto 改动档案

> 检索方式：Ctrl+F 模块名/症状关键词。条目格式见 `.trae/skills/changelog-first`。
> 改代码前先查这里，改完立即追加。

## v3.3.26 (2026-08-27)

- **[投递] 假投递根治（点击被抢却记成功）**：用户点「停止」后手在鼠标上 → SetCursorPos 后 0.2s 等待窗口内鼠标被拖走 → 点击落空但记录成功。修复：按下前守卫拉回 + 点击后落点校验(delta>30px 重试) + 失败记 click_failed。
  教训：投递成功的唯一判据是「立即沟通点击落点正确」，click 返回值必须接收
  涉及：`action.py` `worker.py` `tests/test_click_guard.py`（新增）
- **[投递] 删除 OCR 按钮验证（设计哲学落地）**：每职位 2~4 秒的「立即沟通/继续沟通」文本验证被物理删除，缓存坐标闭眼点。幽灵职位由点击后 is_on_chat_page 检测兜底。
  教训：坐标=免判断，兜底=监听器+点击后检测。禁止复活（测试有 hasattr 断言）
  涉及：`worker.py`（删 _verify_communicate_button/_capture_button_region）
- **[悬浮窗] current_plan 拟投列表**：识别完成立即列出本轮拟投名单（每家一行），投递过程实时更新状态 pending→applying→applied/skipped/failed。
  教训：用户中止任务是因为「点了卡片后悬浮窗 4 秒零反馈」，不是流程卡死
  涉及：`worker.py`(_set_plan/_update_plan) `stores/task.ts` `TerminalProgress.vue` `tests/test_plan.py`（新增）
- **[悬浮窗] 投递全程 STEP 反馈**：点卡片(带坐标)→点立即沟通→成功/跳过，每步推 current_step。
- **[工程] 设计哲学 skill + changelog-first skill**：`.trae/skills/` 下新增投递流程设计哲学（坐标=免判断/兜底机制/灵魂三问）和改动档案技能；本 changelog 即其后建。
- **[工程] 打包 skill**：`boss-auto-packaging` 固化打包全流程（版本号→前端build→PyInstaller→Inno→verify_pkg验证→归档），含三个路径坑（spec在build非backend、ISCC在用户目录、verify须递归tuple）。

## v3.3.25 (2026-08-27)

- **[城市] 广州海珠区被误杀(reason=city)**：VLM 输出格式不稳定（`广州·海珠区`/`广州海珠区`/`广州·天河区·石碑`），按 `·` 切分失败把整串当市名。修复：市名前缀匹配 + 区子串容错。
  教训：VLM 输出格式必须做容错，结构化切分是脆弱的
  涉及：`filter.py:111-159`
- **[投递] no_position 误杀（半卡误差）**：VLM 坐标偏半张卡落在两卡中心正中间，超容差被判幻觉。修复：网格范围内就近吸附继续投，网格范围外才判真幻觉。
  涉及：`worker.py:1686-1703`
- **[悬浮窗] 时序修正**：删掉投递前冗余的「要投某某公司」单条消息，保留识别后整轮名单。

## v3.3.24 (2026-08-27)

- **[坐标] 幻影卡错位（识别晔生科技点到易唐信）**：像素网格检出 6 张卡但 VLM 只识别 5 个职位（首卡为相位巧合幻影），位置索引对齐整体错位一位。修复：Y 坐标匹配——按 VLM card_center 就近匹配网格卡，幻影卡匹配不到职位永不被点。
  涉及：`worker.py` `vlm.py`（prompt 加回 card_center）`tests/test_y_match.py`（新增）
- **[日志] 埋点 action_trace.log**：独立文件记录每次点击的 target/actual/delta、Y匹配、坐标计算。排查坐标 bug 的证据链。
  涉及：`action.py` `logger.py` `worker.py` `tests/test_trace_log.py`（新增）
- **[悬浮窗] 识别后预览名单**（后被 v3.3.26 的 current_plan 机制取代增强）。

## v3.3.23 (2026-08-26)

- **[版本] 版本号冻结**：打包后配置只在首次运行复制到用户目录，之后永远读旧副本。修复：版本号从构建资源(_MEIPASS)读取。
- **[功能] 猎头/代招投递开关**：VLM 识别 recruiter_type（识别不到一律 direct 防误杀）。
- **[功能] 期望城市省→市→区级联**：element-china-area-data 的 pcaTextArr（regionData 的 value 是区划代码不能用）。
- **[前端] 配置页重构**：折叠抽屉 + el-menu-item-group 分组 + 常用城市快捷标签 + 区级「不限」+ 薪资纯输入框(留空=不限)。
  教训：二级导航用官方 el-sub-menu，自创 sticky 侧栏被痛批
- **[安装包] Inno Setup 安装前自动 taskkill**（默认的 Restart Manager 只弹窗建议，不可靠）。

## v3.3.22 (2026-08-26)

- **[投递] 地址栏实时监听器**：后台守护线程轮询地址栏 URL，非 jobs 页立即触发恢复（此前只靠主循环截图前强校验，跳错页后会连续空滚动）。
- **[投递] 点击后 chat 页检测**：UIAutomation 读地址栏（ValuePattern.Current.Value），比 VLM 快且准。

## v3.3.19~3.3.20 (2026-08-26)

- **[数据库] 时区 8 小时偏移**：SQLite 的 CURRENT_TIMESTAMP 是 UTC，显示差 8 小时。修复：显式写本地时间 + 历史记录迁移。
- **[截图] 多屏截图全黑**：ImageGrab.grab(bbox=...) 只截主屏。修复：all_screens=True 抓虚拟屏再裁剪 + 全黑防御。
  教训：凡 bbox 截图必须 all_screens=True（详见 project_memory）
- **[投递] no_position 缺 score_result 参数**。

## v3.3.18 (2026-08-26)

- **[投递] 详情切换验证误杀**：灰度降采样图与上一职位面板比对，不同职位 MAD 值相似（0.07~2.8 < 阈值3.0）被误判点击失败。修复：点击前后自比对（显著变化像素≥0.5%）。
  教训：不要拿两个不同事物的低维统计量做区分

## 历史稳定教训（跨版本）

- **[投递] Boss 120 次投递后弹提示框**：点「好」后才弹「留在此页」卡片，两步弹窗。
- **[投递] 每日上限 150 次是总量**，非单次。
- **[模型] qwen3-vl thinking 模式**：content 为空要回落 thinking 字段，加 think:false。
- **[模型] VLM 输出 markdown 包裹 JSON**：解析需容错（纯JSON/markdown/前后空白/无效四种）。
- **[运行] uvicorn --reload 在本环境改文件即崩**：开发期禁用。
- **[终端] trae 内置终端沙箱**：pip 写 E 盘被拒，用外部 PowerShell。
- **[前端] Vite proxy 双栈 ECONNREFUSED**：改用后端 CORS + axios 直连。
- **[架构] koa-connect 包装 Express 中间件 ctx 泄漏**：必须原生 Koa 重写。
