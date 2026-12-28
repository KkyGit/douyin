# 抖音评论私信 API 文档

> 后端基础地址：`http://127.0.0.1:8088`，所有接口前缀 `/api`。

## 系统

| 方法 | 路径 | 功能 |
|------|------|------|
| GET | `/api/health` | 健康检查与版本号 |

## 配置管理

| 方法 | 路径 | 功能 |
|------|------|------|
| GET | `/api/config` | 获取当前配置（含 `douyin` 段） |
| PUT | `/api/config` | 保存配置，请求体必须包含 `douyin` |

## 任务控制

| 方法 | 路径 | 功能 |
|------|------|------|
| POST | `/api/task/start` | 启动抖音私信任务，参数 `dry_run` / `max_iterations` / `message` |
| POST | `/api/task/stop` | 停止当前任务 |
| GET | `/api/task/status` | 查询运行状态、统计、决策日志与当前用户计划 |

## 统计

| 方法 | 路径 | 功能 |
|------|------|------|
| GET | `/api/stats/today` | 今日点击、发送、去重用户数与跳过原因统计 |
| GET | `/api/stats/events` | 分页查询点击/发送明细，支持 `status` / `date` / `username` / `video_index` / `intent_only` 过滤 |
| GET | `/api/stats/daily` | 最近 N 天趋势，参数 `days`，默认 7 |
| PATCH | `/api/stats/events/{event_id}/conversion` | 标记回复/转化状态，body 为 `replied` / `converted` / `note` |

`/api/stats/events` 返回字段包括：`username`、`avatar_x`、`avatar_y`、`comment_text`、`video_index`、`intent_keyword`、`template_name`、`status`、`skip_reason`、`clicked_at`、`sent_content`、`panel_username`、`sent_at`、`replied`、`converted`、`conversion_note`、`updated_at`。

`/api/stats/today` 与 `/api/stats/daily` 额外包含 `intent_skipped`、`profile_filter_skipped`、`replied_count`、`converted_count`。

## 模型配置

| 方法 | 路径 | 功能 |
|------|------|------|
| GET | `/api/model/config` | 获取 VLM 配置 |
| PUT | `/api/model/config` | 保存 VLM 配置 |
| POST | `/api/model/test` | 测试 VLM 连接 |
| GET | `/api/model/ocr` | 获取 OCR 配置 |
| PUT | `/api/model/ocr` | 保存 OCR 配置 |
| POST | `/api/model/ocr/test` | 测试 OCR 连接 |

## 窗口

| 方法 | 路径 | 功能 |
|------|------|------|
| POST | `/api/window/focus` | 聚焦应用窗口 |
| POST | `/api/window/float` | 进入悬浮窗模式 |
| POST | `/api/window/restore` | 恢复完整窗口 |
