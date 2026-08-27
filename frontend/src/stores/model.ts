import { defineStore } from 'pinia'
import { ref } from 'vue'
import type { VlmConfig } from '@/api/types'

// model store：VLM 配置状态（Settings 页使用，本批次预留）
export const useModelStore = defineStore('model', () => {
  const config = ref<VlmConfig | null>(null)
  const loading = ref(false)

  async function loadConfig(): Promise<void> {
    // 预留：Settings 页实现时对接 /api/model/config
    loading.value = true
    try {
      // const data = await modelApi.getVlmConfig()
      // config.value = data
    } finally {
      loading.value = false
    }
  }

  return {
    config,
    loading,
    loadConfig,
  }
})
