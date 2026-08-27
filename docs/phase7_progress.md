# Phase 7 进度文档 — 投递稳定性优化与打包准备

> 阶段：Phase 7（投递核心链路稳定性优化 + 前端体验增强 + 打包准备）
> 起始日期：2026-08-05
> 对应方案章节：第十二节 投递流程 / 第十三节 滚动翻页 / 第十四节 Web UI 设计
> 当前状态：✅ 核心投递链路已稳定，可完成 100 次投递，准备打包 EXE

---

## 一、本阶段目标

1. 解决多屏环境下鼠标点击/滚动失效问题
2. 优化滚动高度，确保能完整加载第二页职位列表
3. 优化投递配置（每日上限、评分预设参数）
4. 减少模型调用量（轻量识别 + 列表区域裁剪）
5. 用 UIAutomation 读地址栏 URL 替代 VLM 视觉方案检测 chat 页
6. 前端增加终端进度组件，提升用户体验
7. 准备 EXE 打包

---

## 二、已完成功能

### 2.1 多屏鼠标操作修复

**问题**：pyautogui 在多屏环境下坐标转换错误，导致点击/滚动失效。

**方案**：改用 win32 API（SetCursorPos + mouse_event）。

**改动文件**：
- `backend/app/core/action.py`：新增 `_win32_click`、`_win32_move_to`，所有点击/移动用 SetCursorPos
- `backend/app/core/browser.py`：窗口查找只匹配标题含「直聘」的窗口并缓存 hwnd
- `backend/run.py`、`backend/app/main.py`：启动时调用 `SetProcessDpiAwarenessContext` 统一坐标为物理像素
- 增加 DPI 缩放因子兜底（`_get_dpi_scale`）

### 2.2 滚动高度动态计算

**问题**：固定 `scroll_clicks=3` 仅滚动约 2 个卡片高度，无法加载第二页。

**方案**：根据 `card_height` 和窗口高度动态计算滚动量。

**改动文件**：
- `backend/app/core/worker.py`：新增 `_crop_list_region` 裁剪列表区域；滚动量计算 `visible_cards = (win_h - 200) // card_h`，正常 `clicks = visible * card_h / 120`，全部重复时 1.5 倍

**关键参数**（当前环境）：
- card_height = 151 像素
- 窗口高度 = 1048 像素
- 可见卡片数 = 5
- 正常滚动 = 6 clicks（720 像素，约 4.8 个卡片高度）
- 全部重复 = 9 clicks（1080 像素，约 7.2 个卡片高度）

### 2.3 滚动位置修正

**问题**：滚动时鼠标位于右侧详情卡片，滚动事件被拦截。

**方案**：滚动前将鼠标移到 `card_start`（第一个卡片坐标），确保滚动作用于左侧列表。

### 2.4 投递配置优化

**改动文件**：
- `backend/config/default.yaml`：
  - `daily_limit`: 3 → 100（默认值）
  - 新增 `max_daily_limit: 150`（每日上限，Boss 限制）
  - 修复负向关键词 weight 为负数（之前为 1 导致反而加分）
- `frontend/src/views/Config.vue`：
  - daily_limit 输入框 max=150，提示"上限 150"
  - 评分参数卡片顶部增加公式说明
  - 新增 AI 智能生成预设切图（disabled 状态）
  - 移除 ScorePreview 评分预览组件

### 2.5 轻量识别 + 列表区域裁剪

**问题**：全屏截图 + 完整 VLM 识别耗时过长，输出字段过多。

**方案**：
1. 截图后裁剪左侧列表区域（左 50%，跳过顶部 7% 导航栏）
2. 新增 `recognize_jobs_lite` 方法，只识别公司名 + 职位名 + 标签

**改动文件**：
- `backend/app/core/vlm.py`：新增 `_PROMPT_RECOGNIZE_JOBS_LITE` 和 `recognize_jobs_lite` 方法
- `backend/app/core/worker.py`：`_recognize_jobs` 改用列表裁剪 + lite 识别
- `backend/app/core/browser.py`：新增 `take_list_screenshot` 公共方法

### 2.6 chat 页检测改为 UIAutomation

**问题**：点击「立即沟通」后用 VLM 视觉方案检测是否跳转到 chat 页，耗时 7-10 秒且不准。

**方案**：用 PowerShell 调用 .NET UIAutomation 读取浏览器地址栏 Edit 控件的 Value（URL）。

**改动文件**：
- `backend/app/core/browser.py`：
  - 新增 `get_browser_url()`：用 UIAutomation 读地址栏 URL
  - 新增 `is_on_chat_page()`：判断 URL 是否包含 `/chat`
- `backend/app/core/worker.py`：chat 检测逻辑替换，等待 0.5s + 读 URL + Alt+Left

**性能提升**：7-10s → 1-2s

### 2.7 校准流程优化

**改动文件**：
- `backend/calibrate.py`：4 步校准（第一个卡片、第二个卡片、立即沟通、留在此页）
- `backend/app/core/browser.py`：缓存 `card_start`、`card_height`、`scroll_x`
- `backend/app/core/worker.py`：启动时鼠标移到 card_start 停留 1 秒校验坐标

### 2.8 终端进度组件

**改动文件**：
- `backend/app/core/worker.py`：新增 `_current_step` 字段和 `_set_step()` 方法，在 8 个关键步骤更新
- `backend/app/api/task.py`：task status 返回 `current_step`
- `frontend/src/api/types.ts`：TaskStatus 新增 `current_step`
- `frontend/src/stores/task.ts`：轮询时检测变化追加到 `stepLog`
- `frontend/src/components/TerminalProgress.vue`：终端样式进度组件（黑底绿字、闪烁光标、自动滚动）
- `frontend/src/views/Monitor.vue`：集成终端进度组件

### 2.9 弹窗关闭逻辑修复

**问题**：`worker.py:751` 引用未定义变量 `popup_shot` 导致 NameError，弹窗残留。

**方案**：
- 修正为使用 `popup_closed` 变量
- 新增 `_find_stay_button` 方法（三步定位：全屏 OCR/VLM → 1/3-2/3 网格裁剪 → 中心兜底）
- 重写 `_close_popup_with_retry`（重置状态 + 新截图 + 验证关闭）

### 2.10 负向关键词权重修复

**问题**：`default.yaml` 中负向关键词 weight 为正数（1），但 scorer.py 是 `score += weight`，导致负向关键词反而加分。

**方案**：将 penalty 模式的 weight 改为负数（计算机视觉 -10、图像处理 -8 等）。

### 2.11 KeywordEditor 负数权重支持

**问题**：`el-input-number` 的 `:min="1"` 把负数权重钳制为 1。

**方案**：weight 的 min 根据 mode 动态（positive → 1，negative → -20），exclude 模式禁用 weight 输入框。

---

## 三、当前系统状态

### 3.1 服务端口
- 后端：http://127.0.0.1:8088（FastAPI + uvicorn）
- 前端开发：http://localhost:5173（Vite dev server）
- VITE_API_BASE：http://127.0.0.1:8088/api

### 3.2 投递能力
- ✅ 可完成 100 次投递（daily_limit=100，max=150）
- ✅ 多屏环境下点击/滚动正常
- ✅ chat 页检测快速准确（UIAutomation 读 URL）
- ✅ 滚动高度足够加载第二页
- ✅ 投递/跳过记录完整（数据库 + 决策日志 + 终端进度）

### 3.3 代码质量
- vue-tsc --noEmit：0 错误
- IDE 诊断：全部文件无错误

---

## 四、待解决问题（暂不处理）

### 4.1 模板适配性低
- **现象**：评分预设只针对算法工程师方向，其他岗位方向需要手动调整
- **后续方案**：接入 LLM 接口，用户输入自然语言描述，自动生成评分预设
- **当前状态**：前端已切图（Config 页 AI 智能生成预设卡片），但 disabled

### 4.2 Boss 120 次投递提示框
- **现象**：Boss 在 120 次投递后会弹出提示对话框，需点击「好」后才弹出「留在此页」卡片
- **影响**：100 次投递不会触发，但测试阶段可能遇到
- **后续方案**：在弹窗关闭逻辑中增加对「好」按钮的检测和点击

### 4.3 每日上限处理
- **现象**：150 次是每天上限，不是单次投递上限
- **后续方案**：优化每日上限管理，跨天重置，支持多批次投递

---

## 五、打包准备

### 5.1 现有打包配置
- `build/boss_auto.spec`：PyInstaller 配置（目录模式，含前端 dist）
- `build/build_all.bat`：一键构建脚本（前端 build + 后端 PyInstaller）
- `build/build_exe.bat`、`build/build_frontend.bat`：分步构建脚本
- `build/installer/boss_auto.iss`：Inno Setup 安装包配置
- `build/hooks/hook-uvicorn.py`：PyInstaller hook

### 5.2 打包入口
- 开发调试：`backend/run.py`（不校准）
- 生产启动：`backend/start.py`（含 4 步校准流程）

### 5.3 打包步骤
1. 前端构建：`cd frontend && npm run build`（输出到 frontend/dist）
2. 后端打包：`pyinstaller build/boss_auto.spec --distpath dist --workpath build/temp --clean`
3. 输出目录：`dist/BossAuto/`
4. 双击 `BossAuto.exe` 运行

### 5.4 注意事项
- 打包前需确认 `frontend/dist` 已构建（spec 中引用）
- `config/` 目录的 yaml 文件会打包进 EXE，但运行时支持外部覆盖
- `data/` 和 `logs/` 目录在运行时自动创建
- 需要图标文件 `build/icon.ico`（当前可能缺失，需确认）

---

## 六、文件变更清单

### 后端
| 文件 | 变更类型 | 说明 |
|------|----------|------|
| `app/core/action.py` | 修改 | win32 API 点击/移动/滚动 |
| `app/core/browser.py` | 修改 | 窗口匹配、DPI、UIAutomation 读 URL、列表截图 |
| `app/core/worker.py` | 修改 | 滚动计算、lite 识别、chat 检测、终端进度、弹窗修复 |
| `app/core/vlm.py` | 修改 | 新增 recognize_jobs_lite |
| `app/core/scorer.py` | 无变更 | 评分逻辑不变 |
| `app/api/task.py` | 修改 | 返回 current_step |
| `app/api/preflight.py` | 修改 | URL 改为 /web/geek/jobs |
| `app/main.py` | 修改 | DPI awareness |
| `calibrate.py` | 修改 | 4 步校准 |
| `start.py` | 修改 | 启动前校准 |
| `run.py` | 修改 | DPI awareness |
| `config/default.yaml` | 修改 | daily_limit、负向权重修复 |

### 前端
| 文件 | 变更类型 | 说明 |
|------|----------|------|
| `views/Config.vue` | 修改 | 说明文字、daily_limit、AI 预设切图 |
| `views/Dashboard.vue` | 修改 | 一键启动直接调 startTask |
| `views/Monitor.vue` | 修改 | 集成终端进度组件 |
| `components/KeywordEditor.vue` | 修改 | 负数权重支持 |
| `components/TerminalProgress.vue` | 新增 | 终端进度组件 |
| `components/ScorePreview.vue` | 删除 | 移除评分预览 |
| `stores/task.ts` | 修改 | stepLog 进度日志 |
| `api/types.ts` | 修改 | TaskStatus 新增 current_step |

---

## 七、下一步计划

1. **EXE 打包测试**：执行 `build/build_all.bat`，验证打包后的 EXE 能否独立运行
2. **移植物理机测试**：将 EXE 复制到其他机器，验证多屏/分辨率兼容性
3. **LLM 预设生成**：接入 LLM 接口，实现自然语言生成评分预设
4. **120 次提示框处理**：增加对「好」按钮的检测
5. **每日上限优化**：跨天重置、多批次投递
