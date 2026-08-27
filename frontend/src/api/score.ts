import { api } from './index'
import type { ScorePreviewRequest, ScorePreviewResponse } from './types'

// 评分预览
export const scorePreview = (req: ScorePreviewRequest) =>
  api.post<ScorePreviewResponse>('/score/preview', req)
