<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { VideoPlay, VideoPause, Refresh } from '@element-plus/icons-vue'
import { useAccountStore } from '@/stores/account'
import { useTaskStore } from '@/stores/task'
import { useConfigStore } from '@/stores/config'
import { api } from '@/api/index'
import { formatTime } from '@/utils/format'
import type { TaskState } from '@/api/types'
import LogViewer from '@/components/LogViewer.vue'
import StartConfirmDialog from '@/components/StartConfirmDialog.vue'
import TaskResultDialog from '@/components/TaskResultDialog.vue'

const accountStore = useAccountStore()
const task = useTaskStore()
const config = useConfigStore()

const dryRun = ref(false)
const maxIterations = ref(100)
// 默认取后台配置的搜索关键词；用户手动改过则以输入值为准（清空则不检索）
const keywordOverride = ref<string | null>(null)
const searchKeyword = computed({
  get: () => keywordOverride.value ?? config.config?.douyin.search_keyword ?? '单身奶爸',
  set: (v: string) => { keywordOverride.value = v },
})
const initialLoading = ref(true)
const showStartConfirm = ref(false)
const showResultDialog = ref(false)

const dailyLimit = computed(() => config.config?.douyin.daily_limit ?? 80)

const stateTagType: Record<TaskState, 'info' | 'success' | 'warning' | 'primary' | 'danger'> = {
  idle: 'info',
  running: 'success',
  stopping: 'warning',
  completed: 'primary',
  failed: 'danger',
}

const stateLabel: Record<TaskState, string> = {
  idle: '空闲',
  running: '运行中',
  stopping: '停止中',
  completed: '已完成',
  failed: '失败',
}

const currentState = computed<TaskState>(() => task.status?.state ?? 'idle')
const startedAt = computed(() => task.status?.started_at ?? null)
const endedAt = computed(() => task.status?.ended_at ?? null)
const errorMessage = computed(() => task.status?.error ?? null)
const message = computed(() => task.status?.message ?? null)
const vlmMode = computed(() => task.status?.vlm_mode ?? '-')
const stopRequested = computed(() => task.status?.stop_requested ?? false)
const decisions = computed(() => task.status?.last_decisions ?? [])
const actionStats = computed(() => task.status?.action_stats ?? null)

const sentCount = computed(() => {
  const s = task.status?.stats
  return s ? (s.sent_count ?? s.total_applied ?? 0) : 0
})

const statItems = computed(() => [
  { label: '当前视频', value: task.status?.stats?.video_index ?? 1 },
  { label: '本视频已处理', value: task.status?.stats?.current_video_processed ?? 0 },
  { label: '已切视频', value: task.status?.stats?.videos_switched ?? 0 },
  { label: '误点纠正', value: task.status?.stats?.recovered_count ?? 0 },
  { label: '点击头像', value: task.status?.stats?.clicked_count ?? 0 },
  { label: '已发私信', value: sentCount.value },
  { label: '扫描评论', value: task.status?.stats?.scanned_count ?? 0 },
  { label: '去重', value: task.status?.stats?.duplicate_skipped ?? 0 },
  { label: '对象不匹配', value: task.status?.stats?.mismatch_skipped ?? 0 },
  { label: '意向跳过', value: task.status?.stats?.intent_skipped ?? 0 },
  { label: '主页身份跳过', value: task.status?.stats?.profile_filter_skipped ?? 0 },
  { label: '已回复', value: task.status?.stats?.replied_count ?? 0 },
  { label: '已转化', value: task.status?.stats?.converted_count ?? 0 },
  { label: '失败', value: task.status?.stats?.failed_skipped ?? 0 },
  { label: '跳过', value: task.status?.stats?.total_skipped ?? 0 },
])

const actionItems = computed(() => [
  { label: 'Dry Run', value: actionStats.value?.dry_run ? '是' : '否' },
  { label: '点击', value: actionStats.value?.click_count ?? 0 },
  { label: '滚动', value: actionStats.value?.scroll_count ?? 0 },
  { label: '输入', value: actionStats.value?.type_count ?? 0 },
  { label: '按键', value: actionStats.value?.key_count ?? 0 },
])

async function handleStart() {
  if (!accountStore.account) {
    ElMessage.warning('请先在右上角填写当前账号后再启动')
    accountStore.requestSelect()
    return
  }
  // dry_run 模式直接启动，无需确认
  if (dryRun.value) {
    await doStart()
    return
  }
  // 真实私信：弹出确认弹窗
  showStartConfirm.value = true
}

async function doStart() {
  if (!accountStore.account) {
    ElMessage.warning('请先在右上角填写当前账号后再启动')
    accountStore.requestSelect()
    return
  }
  accountStore.recordUsedAccount(accountStore.account)
  const ok = await task.startTask({
    dry_run: dryRun.value,
    max_iterations: maxIterations.value,
    search_keyword: searchKeyword.value,
    account: accountStore.account,
  })
  if (ok) {
    ElMessage.success(dryRun.value ? '模拟任务已启动' : '抖音评论私信任务已启动')
  } else {
    ElMessage.error(task.error || '启动失败')
  }
}

async function startFromCurrentVideo() {
  // 仅本次任务置空关键词，不改后台默认配置；跳过检索，直接从当前视频点评论开始
  keywordOverride.value = ''
  await handleStart()
}

async function handleStop() {
  const ok = await task.stopTask()
  if (ok) {
    ElMessage.success('停止请求已发送')
  } else {
    ElMessage.error(task.error || '停止失败')
  }
}

async function handleRefresh() {
  await task.refreshStatus()
  if (task.error) {
    ElMessage.error(task.error)
  }
}

// 监听 isRunning 从 true → false，提示任务完成并停止轮询
watch(
  () => task.isRunning,
  async (newVal, oldVal) => {
    if (oldVal && !newVal) {
      task.stopPolling()
      if (currentState.value === 'failed') {
        ElMessage.error('任务失败：' + (errorMessage.value || '未知错误'))
      } else {
        ElMessage.success('任务已完成')
      }
      // 弹出结果卡片
      showResultDialog.value = true
      // 将应用窗口置于前台
      try {
        await api.post('/window/focus')
      } catch {
        // 忽略错误
      }
    }
  },
)

onMounted(async () => {
  await Promise.all([task.refreshStatus(), config.loadConfig()])
  initialLoading.value = false
  if (task.isRunning) {
    task.startPolling()
  }
})

onUnmounted(() => {
  task.stopPolling()
})
</script>

<template>
  <div class="view-monitor">
    <!-- 启动确认弹窗 -->
    <StartConfirmDialog v-model="showStartConfirm" @confirm="doStart" />

    <!-- 任务结果卡片 -->
    <TaskResultDialog v-model="showResultDialog" :status="task.status" />

    <!-- 控制条 -->
    <el-card class="block-card" shadow="never">
      <div class="control-bar">
        <div class="control-item">
          <span class="control-text">搜索关键词</span>
          <el-input v-model="searchKeyword" style="width: 180px" placeholder="留空不检索" clearable />
        </div>
        <div class="control-item">
          <el-switch v-model="dryRun" />
          <span class="control-text">Dry Run 模式：仅模拟流程不真实点击</span>
          <el-tag v-if="dryRun" type="warning" size="small">模拟模式</el-tag>
        </div>
        <div class="control-item">
          <span class="control-text">最大轮数</span>
          <el-input-number v-model="maxIterations" :min="1" :max="500" />
        </div>
        <div class="control-actions">
          <el-button
            type="primary"
            :icon="VideoPlay"
            :loading="task.starting"
            :disabled="task.isRunning || task.starting"
            @click="handleStart"
          >
            启动
          </el-button>
          <el-button
            type="success"
            :icon="VideoPlay"
            title="跳过关键词搜索，直接从当前视频详情页打开评论区"
            :loading="task.starting"
            :disabled="task.isRunning || task.starting"
            @click="startFromCurrentVideo"
          >
            从当前视频开始
          </el-button>
          <el-button
            type="danger"
            :icon="VideoPause"
            :loading="task.stopping"
            :disabled="!task.isRunning || task.stopping"
            @click="handleStop"
          >
            停止
          </el-button>
          <el-button
            :icon="Refresh"
            circle
            :loading="task.loading"
            @click="handleRefresh"
          />
        </div>
      </div>
    </el-card>

    <!-- 状态卡片 -->
    <el-card class="block-card" shadow="never" v-loading="initialLoading">
      <template #header>
        <span class="card-title">任务状态</span>
      </template>
      <el-descriptions :column="2" border>
        <el-descriptions-item label="任务状态">
          <el-tag :type="stateTagType[currentState]" size="small">
            {{ stateLabel[currentState] }}
          </el-tag>
        </el-descriptions-item>
        <el-descriptions-item label="VLM 模式">
          {{ vlmMode }}
        </el-descriptions-item>
        <el-descriptions-item label="启动时间">
          {{ startedAt ? formatTime(startedAt) : '-' }}
        </el-descriptions-item>
        <el-descriptions-item label="结束时间">
          {{ endedAt ? formatTime(endedAt) : '-' }}
        </el-descriptions-item>
        <el-descriptions-item v-if="stopRequested" label="停止请求">
          <el-tag type="warning" size="small">停止请求已发送，等待当前轮结束</el-tag>
        </el-descriptions-item>
        <el-descriptions-item v-if="message" label="消息">
          {{ message }}
        </el-descriptions-item>
      </el-descriptions>
      <el-alert
        v-if="currentState === 'failed' && errorMessage"
        class="error-alert"
        type="error"
        :title="errorMessage"
        show-icon
        :closable="false"
      />
    </el-card>

    <!-- 进度卡片 -->
    <el-card class="block-card" shadow="never">
      <template #header>
        <span class="card-title">私信进度</span>
      </template>
      <div class="progress-section">
        <el-progress
          :percentage="task.progressPercent"
          :stroke-width="18"
          :text-inside="true"
        />
        <div class="progress-text">
          已发私信 <b>{{ sentCount }}</b> / 上限 <b>{{ dailyLimit }}</b>
        </div>
      </div>

      <el-divider content-position="left">运行统计</el-divider>
      <el-row :gutter="12">
        <el-col
          v-for="item in statItems"
          :key="item.label"
          :span="6"
        >
          <div class="mini-card">
            <div class="mini-value">{{ item.value }}</div>
            <div class="mini-label">{{ item.label }}</div>
          </div>
        </el-col>
      </el-row>
      <template v-if="actionStats">
        <el-divider content-position="left">动作统计</el-divider>
        <div class="action-row">
          <div
            v-for="item in actionItems"
            :key="item.label"
            class="mini-card action-card"
          >
            <div class="mini-value">{{ item.value }}</div>
            <div class="mini-label">{{ item.label }}</div>
          </div>
        </div>
      </template>
    </el-card>

    <!-- 决策日志 -->
    <el-card class="block-card" shadow="never">
      <template #header>
        <div class="card-header">
          <span class="card-title">决策日志</span>
          <el-tag type="info" size="small">最近 {{ decisions.length }} 条</el-tag>
        </div>
      </template>
      <LogViewer :decisions="decisions" />
    </el-card>
  </div>
</template>

<style scoped>
.view-monitor {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.block-card {
  width: 100%;
}

.control-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 16px 24px;
}

.control-item {
  display: flex;
  align-items: center;
  gap: 8px;
}

.control-text {
  font-size: 14px;
  color: var(--text-color);
}

.control-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-left: auto;
}

.card-title {
  font-weight: 600;
  font-size: 15px;
}

.card-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.progress-section {
  margin-bottom: 8px;
}

.progress-text {
  margin-top: 10px;
  font-size: 14px;
  color: var(--text-color);
}

.mini-card {
  background-color: var(--bg-color);
  border-radius: 6px;
  padding: 14px 8px;
  text-align: center;
  margin-bottom: 12px;
}

.mini-value {
  font-size: 22px;
  font-weight: 700;
  color: var(--primary-color);
  line-height: 1.2;
}

.mini-label {
  font-size: 12px;
  color: #909399;
  margin-top: 4px;
}

.action-row {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
}

.action-card {
  flex: 1 1 0;
  min-width: 100px;
  margin-bottom: 0;
}

.error-alert {
  margin-top: 12px;
}
</style>
