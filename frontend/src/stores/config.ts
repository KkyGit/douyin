import { defineStore } from 'pinia'
import { ref } from 'vue'
import * as configApi from '@/api/config'
import * as scoreApi from '@/api/score'
import type { FullConfig, Preset, ScorePreviewRequest, ScorePreviewResponse } from '@/api/types'

export const useConfigStore = defineStore('config', () => {
  // ----------------- state -----------------
  const config = ref<FullConfig | null>(null)
  const presets = ref<Record<string, Preset>>({})
  const loading = ref(false)
  const saving = ref(false)
  const error = ref<string | null>(null)

  // ----------------- actions -----------------

  async function loadConfig(): Promise<boolean> {
    loading.value = true
    try {
      const data = await configApi.getConfig()
      // 新字段归一化：旧配置文件缺少时补默认值，避免开关显示为关闭
      const d = data.delivery
      if (d.include_headhunter === undefined) d.include_headhunter = true
      if (d.include_agent === undefined) d.include_agent = true
      if (!Array.isArray(d.preferred_locations)) d.preferred_locations = []
      // 旧版 preferred_cities（纯市名数组）迁移为 [[市]] 路径格式
      const raw = d as unknown as Record<string, unknown>
      const oldCities = raw.preferred_cities
      if (
        Array.isArray(oldCities) &&
        oldCities.length > 0 &&
        d.preferred_locations.length === 0
      ) {
        d.preferred_locations = oldCities.map((c) => [String(c)])
        delete raw.preferred_cities
      }
      config.value = data
      error.value = null
      return true
    } catch (e) {
      error.value = (e as Error)?.message || '加载配置失败'
      return false
    } finally {
      loading.value = false
    }
  }

  async function loadPresets(): Promise<boolean> {
    try {
      const data = await configApi.getPresets()
      presets.value = data.presets || {}
      return true
    } catch (e) {
      error.value = (e as Error)?.message || '加载预设失败'
      return false
    }
  }

  async function saveCurrentConfig(): Promise<boolean> {
    if (!config.value) return false
    saving.value = true
    try {
      await configApi.saveConfig(config.value)
      return true
    } catch (e) {
      error.value = (e as Error)?.message || '保存配置失败'
      return false
    } finally {
      saving.value = false
    }
  }

  async function applyPreset(name: string): Promise<boolean> {
    const preset = presets.value[name]
    if (!preset || !config.value) return false
    // 用预设的正向/负向关键词覆盖当前配置
    config.value.scoring.positive_keywords = [...preset.positive]
    config.value.scoring.negative_keywords = [...preset.negative]
    return true
  }

  async function previewScore(req: ScorePreviewRequest): Promise<ScorePreviewResponse | null> {
    try {
      return await scoreApi.scorePreview(req)
    } catch {
      return null
    }
  }

  return {
    config,
    presets,
    loading,
    saving,
    error,
    loadConfig,
    loadPresets,
    saveCurrentConfig,
    applyPreset,
    previewScore,
  }
})
