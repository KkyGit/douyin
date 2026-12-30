// API 响应类型定义（抖音评论头像点击 + 私信维度）

// ----------------- 配置 -----------------

export interface DouyinWaitConfig {
  after_click: number
  after_open_comments: number
  after_avatar: number
  after_private_msg: number
  after_send: number
  after_next_video: number
  inbox_settle: number
}

export interface DouyinCrop {
  x?: number
  y?: number
  width?: number
  height?: number
  left?: number
  top?: number
  right?: number
  bottom?: number
}

/** 截流获客话术模板 */
export interface MessageTemplate {
  name: string
  text: string
}

/** 主页身份筛选（排除同行）：每项独立开关 + 可配置阈值，严格大于阈值才算通过 */
export interface ProfileFilterConfig {
  works_enabled: boolean
  works_min: number
  following_enabled: boolean
  following_min: number
  followers_enabled: boolean
  followers_min: number
  likes_enabled: boolean
  likes_min: number
  douyin_id_enabled: boolean
  douyin_id_min_len: number
  /** 第一个作品发布日期需严格晚于该日期（YYYY-MM-DD） */
  video_date_enabled: boolean
  video_date_min: string
}

export interface DouyinConfig {
  message: string
  /** 默认搜索关键词；启动时可修改或清空 */
  search_keyword: string
  daily_limit: number
  dedup_days: number
  max_iterations: number
  click_jitter: number
  click_delay: number
  front_throttle: number
  scroll_clicks: number
  users_per_video: number
  next_video_scroll_clicks: number
  /** 「点头像 → 返回评论区点下一个」周期节奏开关 */
  cycle_enabled: boolean
  /** 周期随机时长下限（秒） */
  cycle_min_seconds: number
  /** 周期随机时长上限（秒） */
  cycle_max_seconds: number
  wait: DouyinWaitConfig
  crop?: DouyinCrop
  /** 意向关键词，命中任一/all 才私信；空数组表示不过滤 */
  intent_keywords: string[]
  /** 排除关键词，命中任一直接跳过 */
  exclude_intent_keywords: string[]
  /** 意向关键词匹配模式 */
  intent_match_mode: 'any' | 'all'
  /** 意向/排除关键词的字面未命中时，是否用 VLM 做语义相近判断 */
  intent_semantic_match: boolean
  /** 视频左下角标题 + #话题 前置筛选关键词（命中任一/全部才打开评论区） */
  video_keywords: string[]
  /** 视频标题 + #话题 排除关键词（命中任一直接滑到下一个视频） */
  video_exclude_keywords: string[]
  video_match_mode: 'any' | 'all'
  /** 截流话术模板列表 */
  templates: MessageTemplate[]
  /** 话术模板选取策略 */
  template_strategy: 'round_robin' | 'random'
  /** 主页身份筛选（排除同行） */
  profile_filter: ProfileFilterConfig
}

export interface FullConfig {
  app?: {
    version?: string
  }
  douyin: DouyinConfig
}

// ----------------- 统计 -----------------

export interface DouyinTodayStats {
  date: string
  clicked_count: number
  sent_count: number
  unique_users: number
  scanned_count: number
  duplicate_skipped: number
  mismatch_skipped: number
  failed_skipped: number
  total_skipped: number
  limit_reached: boolean
  daily_limit: number
  start_time: string | null
  end_time: string | null
  /** 意向不符跳过的评论数 */
  intent_skipped: number
  /** 主页身份不符跳过的用户数 */
  profile_filter_skipped: number
  /** 已回复数 */
  replied_count: number
  /** 已转化数 */
  converted_count: number
}

export interface DouyinEvent {
  id: number
  /** 执行该次操作的账号标识 */
  account?: string | null
  username: string
  avatar_x: number
  avatar_y: number
  comment_text: string
  source: string
  status: 'clicked' | 'sent' | 'skipped' | 'failed'
  skip_reason: string | null
  clicked_at: string | null
  sent_content: string | null
  panel_username: string | null
  sent_at: string | null
  message_status: string | null
  /** 来源视频序号 */
  video_index: number | null
  /** 命中的意向关键词 */
  intent_keyword: string | null
  /** 使用的话术模板名 */
  template_name: string | null
  /** 是否已回复 */
  replied: boolean | null
  /** 是否已转化 */
  converted: boolean | null
  /** 转化备注 */
  conversion_note: string | null
  /** 转化信息更新时间 */
  updated_at: string | null
}

export interface ConversionUpdatePayload {
  replied?: boolean | null
  converted?: boolean | null
  note?: string | null
}

// ----------------- 任务 -----------------

export interface TaskStartRequest {
  dry_run: boolean
  max_iterations?: number
  /** 私信内容，留空用后端配置的 douyin.message */
  message?: string
  /** 启动前先在抖音检索的关键词，留空则直接处理当前视频流 */
  search_keyword?: string
  /** 当前运行的抖音账号标识（必填，去重与今日上限按账号隔离） */
  account: string
}

export interface TaskStats {
  iterations: number
  clicked_count: number
  sent_count: number
  scanned_count: number
  duplicate_skipped: number
  mismatch_skipped: number
  failed_skipped: number
  no_position_skipped: number
  total_skipped: number
  unique_users: number
  video_index: number
  videos_switched: number
  /** 误点/异常页面自动纠正次数 */
  recovered_count: number
  current_video_processed: number
  users_per_video: number
  /** sent_count 兼容别名 */
  total_applied: number
  /** 意向不符跳过的评论数 */
  intent_skipped: number
  /** 主页身份不符跳过的用户数 */
  profile_filter_skipped: number
  /** 已回复数 */
  replied_count: number
  /** 已转化数 */
  converted_count: number
}

export interface ActionStats {
  dry_run: boolean
  click_count: number
  scroll_count: number
  type_count: number
  key_count: number
}

export interface Decision {
  username: string
  message: string
  status: 'clicked' | 'sent' | 'skipped' | 'failed'
  action?: string
  reason: string
  skip_reason?: string | null
  reasons?: string[]
}

export type TaskState = 'idle' | 'running' | 'stopping' | 'completed' | 'failed'

/** 评论处理计划条目（悬浮窗列表渲染，运行过程实时更新状态） */
export interface PlanItem {
  username: string
  status: 'pending' | 'applying' | 'clicked' | 'applied' | 'sent' | 'skipped' | 'failed'
  reason?: string
}

export interface TaskStatus {
  state: TaskState
  dry_run: boolean | null
  started_at: string | null
  ended_at: string | null
  error: string | null
  stats: TaskStats | null
  last_decisions: Decision[]
  action_stats: ActionStats | null
  vlm_mode: string
  stop_requested: boolean
  current_step?: string
  current_plan?: PlanItem[]
  message?: string
  daily_limit?: number
}

// ----------------- 模型配置 -----------------

export type VlmMode = 'ollama' | 'remote' | 'disabled'

export interface VlmConfig {
  mode: VlmMode
  ollama_url?: string
  ollama_model?: string
  remote_url?: string
  remote_api_key?: string
  remote_model?: string
  timeout?: number
  max_retries?: number
}

export interface ModelTestResult {
  success: boolean
  message?: string
  models?: string[]
  configured_model_installed?: boolean | null
  error?: string
}

// ----------------- OCR 配置 -----------------

export type OcrMode = 'disabled' | 'ollama' | 'remote' | 'local'

export interface OcrConfig {
  mode: OcrMode
  // ollama（用 VLM 模型做 OCR）
  ollama_url?: string
  ollama_model?: string
  // remote（OpenAI 兼容 API 做 OCR）
  remote_url?: string
  remote_api_key?: string
  remote_model?: string
  // local tesseract
  tesseract_cmd?: string
  tesseract_lang?: string
  timeout?: number
}
