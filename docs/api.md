# Boss 直聘自动投递 API 文档

> 版本：v3.0 | 后端基础地址：`http://localhost:8088`

## 配置管理

| 方法 | 路径 | 功能 |
|------|------|------|
| GET | `/api/config` | 获取当前投递配置 |
| POST | `/api/config` | 保存投递配置 |
| PUT | `/api/config/keywords` | 更新关键词权重 |
| GET | `/api/config/presets` | 获取预设方向模板 |
| POST | `/api/config/preset/{name}` | 加载预设方向 |
| POST | `/api/score/preview` | 预览职位标题评分 |

## 任务控制

| 方法 | 路径 | 功能 |
|------|------|------|
| POST | `/api/task/start` | 启动投递任务（含前置检测） |
| POST | `/api/task/stop` | 停止投递任务 |
| GET | `/api/task/status` | 获取任务运行状态 |
| GET | `/api/task/logs` | 实时日志（SSE 推送） |

## 前置检测

| 方法 | 路径 | 功能 |
|------|------|------|
| GET | `/api/preflight` | 执行前置检测 |
| POST | `/api/preflight/open-boss` | 打开浏览器跳转 Boss 直聘 |

## 模型配置

| 方法 | 路径 | 功能 |
|------|------|------|
| GET | `/api/model/config` | 获取模型配置 |
| POST | `/api/model/config` | 保存模型配置 |
| GET | `/api/model/status` | 检测 Ollama 状态 + 模型列表 |
| POST | `/api/model/test` | 测试模型连接 |
| GET | `/api/model/suggest` | 获取推荐模型列表 |

## 数据统计

| 方法 | 路径 | 功能 |
|------|------|------|
| GET | `/api/stats/daily/{date}` | 获取某日统计数据 |
| GET | `/api/stats/trend` | 获取7日趋势数据 |
| GET | `/api/history` | 获取投递历史记录 |
| GET | `/api/blacklist` | 获取/管理黑名单 |
| POST | `/api/blacklist/add` | 添加黑名单公司 |
