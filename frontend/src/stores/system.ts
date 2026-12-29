import { defineStore } from 'pinia'
import { ref } from 'vue'
import { api } from '@/api/index'

// 主机 / 从机视图角色（由后端 .env.local 的 ROLE=host 决定，不涉及机器编号）
export const useSystemStore = defineStore('system', () => {
  const role = ref<'host' | 'slave'>('slave')
  const version = ref('')

  async function loadSystemInfo() {
    try {
      const data = await api.get<{ version?: string; role?: string }>('/health')
      role.value = data.role === 'host' ? 'host' : 'slave'
      version.value = data.version ?? ''
    } catch {
      role.value = 'slave'
    }
    return { role: role.value, version: version.value }
  }

  return { role, version, loadSystemInfo }
})
