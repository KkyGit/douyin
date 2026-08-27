import { api } from './index'

export interface CalibrateStatus {
  calibrated: boolean
  config?: {
    card_start: number[]
    card_height?: number
    scroll_x?: number
    communicate_btn: number[]
    stay_btn: number[]
    source_switch_btn?: number[]
    calibrated_at?: string
  }
  config_path?: string
  error?: string
}

export interface RecordAllResult {
  success: boolean
  config?: {
    card_start: number[]
    card_height?: number
    scroll_x?: number
    communicate_btn: number[]
    stay_btn: number[]
    source_switch_btn?: number[]
    calibrated_at: string
  }
  config_path?: string
  error?: string
  step?: number
  coords_so_far?: Record<string, number[]>
}

export interface SaveRequest {
  card_start: number[]
  communicate_btn: number[]
  stay_btn: number[]
}

// 查询校准状态
export const getCalibrateStatus = () => api.get<CalibrateStatus>('/calibrate/status')

// 连续监听4次点击并自动保存（长超时120s，用户需要在Boss窗口操作）
export const recordAllClicks = (timeoutPerStep: number = 30, interval: number = 1.5) =>
  api.post<RecordAllResult>(
    '/calibrate/record_all',
    { timeout_per_step: timeoutPerStep, interval },
    { timeout: 120000 }, // 2分钟超时
  )

// 手动保存校准坐标
export const saveButtonCoords = (data: SaveRequest) =>
  api.post<{ success: boolean; config_path: string }>('/calibrate/save', data)
