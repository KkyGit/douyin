import { api } from './index'
import type { ConversionUpdatePayload, DouyinEvent, DouyinTodayStats } from './types'

// 获取今日统计（抖音评论私信维度，可按账号过滤）
export const getTodayStats = (account?: string) =>
  api.get<DouyinTodayStats>('/stats/today', { params: account ? { account } : {} })

// 获取私信历史 / 评论点击记录（分页）
export const getEvents = (params: {
  limit?: number
  offset?: number
  status?: string
  date?: string
  username?: string
  /** 来源视频序号 */
  video_index?: number
  /** 仅看命中意向关键词的记录 */
  intent_only?: boolean
}) => api.get<{ items: DouyinEvent[]; total: number }>('/stats/events', { params })

// 获取多日统计（用于报表趋势）
export const getDailyStats = (days: number = 7, account?: string) =>
  api.get<DouyinTodayStats[]>('/stats/daily', {
    params: { days, ...(account ? { account } : {}) },
  })

// 更新单条记录的回复 / 转化状态与备注
export const updateConversion = (eventId: number, payload: ConversionUpdatePayload) =>
  api.patch<{ success: boolean; message: string }>(
    `/stats/events/${eventId}/conversion`,
    payload,
  )
