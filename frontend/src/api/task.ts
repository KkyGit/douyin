import { api } from './index'
import type { TaskStartRequest, TaskStatus } from './types'

// 启动投递任务
export const startTask = (req: TaskStartRequest) =>
  api.post<{ success: boolean; message: string; dry_run: boolean; started_at: string }>(
    '/task/start',
    req,
  )

// 停止任务
export const stopTask = () =>
  api.post<{ success: boolean; message: string }>('/task/stop')

// 查询任务状态
export const getTaskStatus = () => api.get<TaskStatus>('/task/status')
