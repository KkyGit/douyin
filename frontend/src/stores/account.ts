import { defineStore } from 'pinia'
import { ref } from 'vue'

// 快捷候选账号；顶栏支持手动输入任意账号名（多机各自登录自己的抖音号）
export const ACCOUNT_OPTIONS: ReadonlyArray<{ label: string; value: string }> = [
  { label: '账号 A（account_a）', value: 'account_a' },
  { label: '账号 B（account_b）', value: 'account_b' },
  { label: '账号 C（account_c）', value: 'account_c' },
  { label: '账号 D（account_d）', value: 'account_d' },
]

const ACCOUNT_STORAGE_KEY = 'douyin_dm_account'

function loadSavedAccount(): string {
  try {
    return localStorage.getItem(ACCOUNT_STORAGE_KEY)?.trim() ?? ''
  } catch {
    return ''
  }
}

export const useAccountStore = defineStore('account', () => {
  const accounts = ref([...ACCOUNT_OPTIONS])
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

  return {
    accounts,
    account,
    confirmed,
    selectRequest,
    requestSelect,
    switchAccount,
  }
})
