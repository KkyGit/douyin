import { defineStore } from 'pinia'
import { ref } from 'vue'

// 顶栏纯手工输入当前账号（多机各自登录自己的抖音号），无预设下拉
const ACCOUNT_STORAGE_KEY = 'douyin_dm_account'
const DAILY_ACCOUNTS_KEY = 'douyin_dm_daily_accounts'

function loadSavedAccount(): string {
  try {
    return localStorage.getItem(ACCOUNT_STORAGE_KEY)?.trim() ?? ''
  } catch {
    return ''
  }
}

function todayKey(): string {
  const d = new Date()
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

function readDailyAccounts(): Record<string, string[]> {
  try {
    const raw = localStorage.getItem(DAILY_ACCOUNTS_KEY)
    const parsed = raw ? JSON.parse(raw) : {}
    return parsed && typeof parsed === 'object' ? parsed : {}
  } catch {
    return {}
  }
}

function loadUsedAccountsToday(): string[] {
  const list = readDailyAccounts()[todayKey()]
  return Array.isArray(list) ? list.filter((x): x is string => typeof x === 'string') : []
}

export const useAccountStore = defineStore('account', () => {
  const account = ref(loadSavedAccount())
  const confirmed = ref(Boolean(account.value))
  // 本机当天用过的账号（从机视图用来统计「今天登了几个账号」）
  const usedAccountsToday = ref<string[]>(loadUsedAccountsToday())
  // 启动前校验未选账号时递增，通知顶栏展开账号下拉
  const selectRequest = ref(0)

  function requestSelect() {
    selectRequest.value += 1
  }

  function recordUsedAccount(value?: string): void {
    const name = String(value ?? account.value ?? '').trim()
    if (!name) return
    const map = readDailyAccounts()
    const today = todayKey()
    const list = Array.isArray(map[today]) ? map[today] : []
    if (list.includes(name)) return
    map[today] = [...list, name]
    // 只保留最近 7 天，避免 localStorage 无限增长
    for (const key of Object.keys(map)) {
      const days = (new Date(today).getTime() - new Date(key).getTime()) / 86400000
      if (key !== today && days > 7) delete map[key]
    }
    try {
      localStorage.setItem(DAILY_ACCOUNTS_KEY, JSON.stringify(map))
    } catch {
      // 忽略存储不可用
    }
    usedAccountsToday.value = [...map[today]]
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
    recordUsedAccount(name)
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
    usedAccountsToday,
    selectRequest,
    requestSelect,
    switchAccount,
    recordUsedAccount,
    clearAccount,
  }
})
