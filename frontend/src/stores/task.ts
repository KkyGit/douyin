import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import * as taskApi from '@/api/task'
import { api } from '@/api/index'
import { useConfigStore } from '@/stores/config'
import type { PlanItem, TaskStartRequest, TaskStatus } from '@/api/types'

// 轮询间隔（毫秒）
const POLL_INTERVAL = 1500

export const useTaskStore = defineStore('task', () => {
  // ----------------- state -----------------
  const status = ref<TaskStatus | null>(null)
  const loading = ref(false)
  const starting = ref(false)
  const stopping = ref(false)
  const error = ref<string | null>(null)
  // 终端进度日志：每次 current_step 变化时追加一条
  const stepLog = ref<Array<{ time: string; step: string }>>([])
  const lastStep = ref<string>('')
  // 本轮评论处理计划（悬浮窗列表）：识别后立即填充，运行过程实时更新状态
  const plan = ref<PlanItem[]>([])
  // 悬浮窗模式：true 时窗口缩小为仅终端浮窗
  const floating = ref(false)
  let pollTimer: ReturnType<typeof setInterval> | null = null

  const configStore = useConfigStore()

  // ----------------- getters -----------------
  const isRunning = computed(
    () => status.value?.state === 'running' || status.value?.state === 'stopping',
  )
  const isCompleted = computed(
    () => status.value?.state === 'completed' || status.value?.state === 'failed',
  )
  const progressPercent = computed(() => {
    if (!status.value?.stats) return 0
    const stats = status.value.stats
    const sent = stats.sent_count ?? stats.total_applied ?? 0
    const limit = configStore.config?.douyin.daily_limit ?? 80
    if (limit <= 0) return 0
    return Math.min(100, Math.round((sent / limit) * 100))
  })

  // ----------------- actions -----------------

  async function refreshStatus(): Promise<void> {
    loading.value = true
    try {
      status.value = await taskApi.getTaskStatus()
      error.value = null
      // 评论处理计划：整体替换（后端每次处理动作都会更新状态）
      plan.value = status.value?.current_plan || []
      // 检测 current_step 变化，追加到终端日志
      const step = status.value?.current_step
      if (step && step !== lastStep.value) {
        lastStep.value = step
        const now = new Date()
        const time = `${String(now.getHours()).padStart(2, '0')}:${String(now.getMinutes()).padStart(2, '0')}:${String(now.getSeconds()).padStart(2, '0')}`
        stepLog.value.push({ time, step })
        // 保留最近 100 条
        if (stepLog.value.length > 100) {
          stepLog.value = stepLog.value.slice(-100)
        }
      }
      // 任务完成/失败时自动退出悬浮窗模式
      if (isCompleted.value && floating.value) {
        await exitFloating()
      }
    } catch (e: any) {
      error.value = e?.message || '获取状态失败'
    } finally {
      loading.value = false
    }
  }

  async function startTask(req: TaskStartRequest): Promise<boolean> {
    starting.value = true
    error.value = null
    stepLog.value = []
    lastStep.value = ''
    plan.value = []
    try {
      await taskApi.startTask(req)
    } catch (e: any) {
      error.value = e?.response?.data?.detail || e?.message || '启动失败'
      starting.value = false
      return false
    }
    // 启动接口已成功：即使刷新状态失败也不影响任务已启动的事实
    starting.value = false
    startPolling()
    await refreshStatus()
    // 启动后保持当前页面，不自动进入悬浮监控模式
    return true
  }

  async function stopTask(): Promise<boolean> {
    stopping.value = true
    try {
      await taskApi.stopTask()
      await refreshStatus()
      return true
    } catch (e: any) {
      error.value = e?.message || '停止失败'
      return false
    } finally {
      stopping.value = false
    }
  }

  // ----------------- 悬浮窗模式 -----------------

  async function enterFloating(): Promise<void> {
    try {
      const res = await api.post<{ success: boolean }>('/window/float')
      // 只有 API 成功才进入悬浮模式，避免窗口没缩小但前端只显示终端
      if (res?.success) {
        floating.value = true
      }
    } catch {
      // 窗口 API 失败不影响任务运行，保持完整窗口
    }
  }

  async function exitFloating(): Promise<void> {
    try {
      await api.post('/window/restore')
    } catch {
      // ignore
    }
    floating.value = false
  }

  /** 红点点击：停止任务 + 恢复完整窗口 */
  async function stopAndExit(): Promise<void> {
    // 先立即退出悬浮模式（UI 马上恢复），再停任务
    floating.value = false
    try { await api.post('/window/restore') } catch { /* ignore */ }
    await stopTask()
  }

  function startPolling(): void {
    stopPolling()
    pollTimer = setInterval(refreshStatus, POLL_INTERVAL)
  }

  function stopPolling(): void {
    if (pollTimer) {
      clearInterval(pollTimer)
      pollTimer = null
    }
  }

  // 自动轮询：运行中持续轮询，完成后停止
  function autoPoll(): void {
    if (isRunning.value) {
      startPolling()
    } else {
      stopPolling()
    }
  }

  return {
    status,
    loading,
    starting,
    stopping,
    error,
    stepLog,
    lastStep,
    plan,
    floating,
    isRunning,
    isCompleted,
    progressPercent,
    refreshStatus,
    startTask,
    stopTask,
    startPolling,
    stopPolling,
    autoPoll,
    enterFloating,
    exitFloating,
    stopAndExit,
  }
})
