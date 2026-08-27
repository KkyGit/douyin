import { api } from './index'
import type { VlmConfig, OcrConfig, ModelTestResult } from './types'

// 获取 VLM 配置
export const getVlmConfig = () => api.get<VlmConfig>('/model/config')

// 保存 VLM 配置
export const saveVlmConfig = (config: VlmConfig) =>
  api.put<{ success: boolean; message: string }>('/model/config', config)

// 测试模型连接（传入当前表单配置以即时验证，未传则后端用已保存配置）
export const testModel = (config?: VlmConfig) =>
  api.post<ModelTestResult>('/model/test', config)

// ----------------- OCR 配置 -----------------

// 获取 OCR 配置
export const getOcrConfig = () => api.get<OcrConfig>('/model/ocr')

// 保存 OCR 配置
export const saveOcrConfig = (config: OcrConfig) =>
  api.put<{ success: boolean; message: string }>('/model/ocr', config)

// 测试 OCR 连接
export const testOcr = (config?: OcrConfig) =>
  api.post<ModelTestResult>('/model/ocr/test', config)
