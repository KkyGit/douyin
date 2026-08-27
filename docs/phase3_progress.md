# Phase 3 进度文档 — VLM 视觉识别引擎

> 阶段：Phase 3
> 日期：2026-08-04
> 对应方案章节：第七节 VLM 视觉识别方案、第八节 模型配置系统
> 状态：✅ 已完成

## 一、本阶段目标

实现 VLM 视觉识别引擎，作为职位信息识别与页面状态检测的核心。要求：

- 支持 Ollama 本地部署 / 远程 OpenAI 兼容 API / 禁用 三种模式可切换
- 提供 `recognize_jobs()` 识别职位列表截图的结构化输出
- 提供 `check_preflight()` 分析页面登录/简历/方向状态
- 提供 `test_connection()` 供前端「测试连接」按钮调用
- 失败重试 + JSON 解析容错（VLM 偶尔返回 markdown 包裹或非 JSON 内容）

## 二、交付物

### 1. 核心模块 `backend/app/core/vlm.py`

| 类/函数 | 职责 |
|---------|------|
| `VLMEngine(config: dict)` | VLM 引擎主类，根据 config.mode 路由到对应通道 |
| `VLMEngine.recognize_jobs(screenshot_path)` | 识别职位列表，返回 `{jobs, page_state, has_limit_popup, has_captcha}` |
| `VLMEngine.check_preflight(screenshot_path)` | 前置检测，返回 `{logged_in, resume_uploaded, resume_completeness, has_search_direction}` |
| `VLMEngine.test_connection()` | 测试当前配置可用性 |
| `get_default_engine()` | 全局单例工厂，基于 `config/model_config.yaml` 创建 |
| `reset_default_engine()` | 配置变更后重置单例 |

### 2. 三种模式实现

| 模式 | 通道 | 实现 |
|------|------|------|
| `ollama` | 本地 Ollama `/api/chat` | `_call_ollama()` 发送 base64 图片 + prompt，要求 `format: json` |
| `remote` | OpenAI 兼容 `/chat/completions` | `_call_remote()` 使用多模态消息格式，启用 `response_format: json_object` |
| `disabled` | 不调用模型 | 直接返回兜底字典，不阻塞业务流程 |

### 3. 关键设计点

- **JSON 解析容错**：`_parse_json_response()` 兼容纯 JSON / markdown ```` ```json ```` 包裹 / 前后空白 / 非法内容四种情况
- **失败重试**：`_call_with_retry()` 按 `max_retries` 配置自动重试，最后一次失败时返回 `{error: ...}` 字典而非抛异常
- **统一日志**：使用项目 `get_logger()`，关键节点（调用失败、解析失败、最终失败）均记录
- **降级策略**：disabled 模式下 `recognize_jobs` 返回 `page_state: "unknown"`，`check_preflight` 各字段返回 `None`，由上层决定是否阻塞

## 三、配置依赖

`backend/config/model_config.yaml`：

```yaml
vlm:
  mode: "ollama"              # ollama / remote / disabled
  ollama_url: "http://localhost:11434"
  ollama_model: "qwen2.5vl:3b"
  remote_url: ""
  remote_api_key: ""
  remote_model: ""
  timeout: 30
  max_retries: 2
```

## 四、验证结果

### 1. 模块导入与实例化

```bash
$ python -c "from app.core.vlm import VLMEngine, get_default_engine; e = get_default_engine(); print(e.mode, e.timeout, e.max_retries)"
mode: ollama | timeout: 30 | retries: 2
```

配置从 yaml 正确加载。

### 2. Ollama 连接测试（未启动 Ollama 时）

```bash
$ e.test_connection()
{'success': False, 'error': 'HTTPConnectionPool(host=\'localhost\', port=11434): Max retries exceeded with url: /api/tags (Caused by NewConnectionError("...由于目标计算机积极拒绝，无法连接。"))'}
```

错误信息清晰，前端可直接展示。

### 3. Disabled 模式兜底

```bash
jobs:       {'jobs': [], 'page_state': 'unknown', 'error': 'VLM disabled'}
preflight:  {'logged_in': None, 'resume_uploaded': None, 'has_search_direction': None}
test:       {'success': True, 'message': '禁用模式，无需连接'}
```

### 4. JSON 解析容错

| 输入 | 输出 |
|------|------|
| `{"a": 1, "b": [2, 3]}` | `{'a': 1, 'b': [2, 3]}` |
| ` ```json\n{"a": 1}\n``` ` | `{'a': 1}` |
| `   {"a": 1}   ` | `{'a': 1}` |
| `VLM 返回的普通文字` | `{'error': 'JSON 解析失败...', 'raw': '...'}` |
| 空字符串 | `{'error': 'empty response'}` |

## 五、与方案的差异

| 项 | 方案 | 实际实现 | 原因 |
|----|------|----------|------|
| 配置读取 | 由 `services/config_service.load_model_config()` 提供 | vlm.py 内联 `_load_model_config()` | config_service 在 Phase 5/6 才实现，避免引入未实现依赖；后续可平滑替换 |
| 重试机制 | 未明确 | `_call_with_retry()` 按 `max_retries` 重试 | 方案 8.1 节有 `max_retries` 配置项，本阶段落实 |
| JSON 容错 | 未明确 | `_parse_json_response()` 兼容 markdown 包裹 | VLM 实际输出常带 ```json``` 包裹，需兜底 |

## 六、遗留事项（后续 Phase 处理）

- **Phase 4**：`core/preflight.py` 调用 `vlm.check_preflight()` 完成前置检测
- **Phase 5**：`core/worker.py` 调用 `vlm.recognize_jobs()` 在投递主循环中识别职位
- **Phase 6**：`api/model.py` 暴露 `/api/model/config` `/api/model/status` `/api/model/test` 接口，调用本引擎
- **Phase 6**：前端 `Settings.vue` 模型配置面板，调用 `test_connection` 实时反馈

## 七、下一步

进入 **Phase 4：投递前置检测引擎**（`backend/app/core/preflight.py` + `backend/app/core/browser.py`）。
