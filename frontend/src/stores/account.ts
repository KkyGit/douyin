import { defineStore } from 'pinia'
import { ref } from 'vue'

// 顶栏纯手工输入当前账号（多机各自登录自己的抖音号），无预设下拉
const ACCOUNT_STORAGE_KEY = 'douyin_dm_account'

function loadSavedAccount(): string {
  try {
    return localStorage.getItem(ACCOUNT_STORAGE_KEY)?.trim() ?? ''
  } catch {
    return ''
  }
}

export const useAccountStore = defineStore('account', () => {
  const account = ref(loadSavedAccount())
  const confirmed = ref(Boolean(account.value))
  // 启动前校验未选账号时递增，通知顶栏展开账号下拉
  const selectRequest = ref(0)

  function requestSelect() {
    selectRequest.value += 1
  }

  function switchAccount(value: string): boolean {
    const name = String(value ?? '').trim()
    if (!name) return false
    account.value = name
    confirmed.value = true
    try {
      localStorage.setItem(ACCOUNT_STORAGE_KEY, name)
    } catch {
      // 隐私模式等禁用 localStorage 时仍可在本次会话内使用
    }
    return true
  }

  function clearAccount() {
    account.value = ''
    confirmed.value = false
    try {
      localStorage.removeItem(ACCOUNT_STORAGE_KEY)
    } catch {
      // 忽略存储不可用
    }
  }

  return {
    account,
    confirmed,
    selectRequest,
    requestSelect,
    switchAccount,
    clearAccount,
  }
})
