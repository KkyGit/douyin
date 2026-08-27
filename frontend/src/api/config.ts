import { api } from './index'
import type {
  FullConfig,
  Preset,
} from './types'

// 获取当前配置
export const getConfig = () => api.get<FullConfig>('/config')

// 保存配置（整体替换）
export const saveConfig = (config: FullConfig) =>
  api.put<{ success: boolean; message: string }>('/config', config)

// 获取预设方向
export const getPresets = () =>
  api.get<{ presets: Record<string, Preset>; names: string[] }>('/config/presets')
