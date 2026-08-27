import { api } from './index'
import type { DailyStats, JobRecord } from './types'

// 获取今日统计
export const getTodayStats = () => api.get<DailyStats>('/stats/today')

// 获取投递历史（分页）
export const getApplications = (params: {
  limit?: number
  offset?: number
  status?: string
  date?: string
}) => api.get<{ items: JobRecord[]; total: number }>('/stats/applications', { params })

// 获取多日统计（用于报表趋势）
export const getDailyStats = (days: number = 7) =>
  api.get<DailyStats[]>('/stats/daily', { params: { days } })
