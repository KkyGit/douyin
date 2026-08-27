import { api } from './index'
import type { PreflightResult } from './types'

export const openBoss = () => api.post('/preflight/open-boss')
export const runPreflight = () => api.get<PreflightResult>('/preflight')
