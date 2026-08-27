// API 响应类型定义

// ----------------- 投递记录 / 统计 -----------------

export interface JobRecord {
  id: number
  company_name: string
  job_title: string
  salary: string
  city: string
  job_score: number | null
  score_reasons: string | null
  apply_time: string
  status: 'applied' | 'skipped' | 'failed'
  skip_reason?: string | null
}

export interface DailyStats {
  date: string
  total_scanned: number
  total_applied: number
  total_skipped: number
  blacklist_skipped: number
  duplicate_skipped: number
  low_score_skipped: number
  limit_reached: boolean
  start_time: string | null
  end_time: string | null
}

// ----------------- 配置 -----------------

export interface Keyword {
  keyword: string
  weight: number
  mode?: 'boost' | 'penalty' | 'exclude'
}

export interface ScoringConfig {
  base_score: number
  threshold: number
  required_keywords?: string[]
  positive_keywords: Keyword[]
  negative_keywords: Keyword[]
}

export interface DeliveryConfig {
  daily_limit: number
  dedup_days: number
  batch_size: number
  batch_interval_min: number
  batch_interval_max: number
  salary_min: number
  salary_max: number
  include_headhunter?: boolean
  include_agent?: boolean
  /** 期望地区，每项为省市区路径：[省, 市] 或 [省, 市, 区] */
  preferred_locations?: string[][]
}

export interface Preset {
  name: string
  description?: string
  positive: Keyword[]
  negative: Keyword[]
}

export interface ResumeConfig {
  directory: string
  selected_file: string
}

export interface FullConfig {
  scoring: ScoringConfig
  delivery: DeliveryConfig
  presets?: Record<string, Preset>
}

// ----------------- 评分预览 -----------------

export interface ScorePreviewRequest {
  job_title: string
  job_desc?: string
  company?: string
  tags?: string[]
}

export interface ScoreResult {
  score: number
  should_apply: boolean
  reasons: string[]
  excluded: boolean
  excluded_by: string | null
  base_score: number
  threshold: number
}

export interface FilterResult {
  should_skip: boolean
  skip_reason: string | null
  matched_keyword: string | null
}

export interface ScorePreviewResponse {
  input: ScorePreviewRequest
  score: ScoreResult
  filter: FilterResult
  should_apply: boolean
  decision: string
}

// ----------------- 前置检测 -----------------

export interface PreflightResult {
  passed: boolean
  checked_at: string
  vlm_mode: string
  browser_running: boolean
  on_boss_page: boolean
  logged_in: boolean | null
  resume_uploaded: boolean | null
  resume_completeness: string
  has_direction: boolean | null
  window_title: string | null
  screenshot_path: string | null
  errors: string[]
  warnings: string[]
}

// ----------------- 任务 -----------------

export interface TaskStartRequest {
  dry_run: boolean
  max_iterations?: number
}

export interface TaskStats {
  iterations: number
  total_scanned: number
  total_applied: number
  total_skipped: number
  blacklist_skipped: number
  duplicate_skipped: number
  low_score_skipped: number
  excluded_skipped: number
  headhunter_skipped?: number
  agent_skipped?: number
  city_skipped?: number
}

export interface ActionStats {
  dry_run: boolean
  click_count: number
  scroll_count: number
  type_count: number
  key_count: number
}

export interface Decision {
  iteration: number
  idx: number
  company: string
  title: string
  action: 'applied' | 'skipped'
  score?: number | null
  reasons?: string[]
  skip_reason?: string
  matched?: string | null
}

export type TaskState = 'idle' | 'running' | 'stopping' | 'completed' | 'failed'

// 拟投计划条目（悬浮窗列表渲染，投递过程实时更新状态）
export interface PlanItem {
  company: string
  title: string
  status: 'pending' | 'applying' | 'applied' | 'skipped' | 'failed'
  reason?: string
}

export interface TaskStatus {
  state: TaskState
  dry_run: boolean | null
  started_at: string | null
  ended_at: string | null
  error: string | null
  stats: TaskStats | null
  last_jobs_count: number
  last_decisions: Decision[]
  action_stats: ActionStats | null
  vlm_mode: string
  stop_requested: boolean
  current_step?: string
  current_plan?: PlanItem[]
  message?: string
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
