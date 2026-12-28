import { api } from './index'
import type { FullConfig } from './types'

// 获取当前配置（抖音配置）
export const getConfig = () => api.get<FullConfig>('/config')

// 保存配置（整体替换）
export const saveConfig = (config: FullConfig) =>
  api.put<{ success: boolean; message: string }>('/config', config)
