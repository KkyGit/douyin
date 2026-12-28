import { defineStore } from 'pinia'
import { ref } from 'vue'

// 临时账号枚举，后续接入账号服务后改为接口返回
export const ACCOUNT_OPTIONS: ReadonlyArray<{ label: string; value: string }> = [
  { label: '账号 A（account_a）', value: 'account_a' },
  { label: '账号 B（account_b）', value: 'account_b' },
  { label: '账号 C（account_c）', value: 'account_c' },
  { label: '账号 D（account_d）', value: 'account_d' },
]

export const useAccountStore = defineStore('account', () => {
  const accounts = ref([...ACCOUNT_OPTIONS])
  const account = ref('')
  const confirmed = ref(false)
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
