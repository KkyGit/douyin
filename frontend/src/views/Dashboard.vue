<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import {
  VideoPlay,
  Setting,
  Refresh,
  Search,
  Promotion,
  CircleClose,
  Warning,
} from '@element-plus/icons-vue'
import StatCard from '@/components/StatCard.vue'
import StartConfirmDialog from '@/components/StartConfirmDialog.vue'
import { getTodayStats } from '@/api/stats'
import type { DailyStats, TaskState } from '@/api/types'
import { useConfigStore } from '@/stores/config'
import { useTaskStore } from '@/stores/task'

const router = useRouter()
const configStore = useConfigStore()
const taskStore = useTaskStore()

const stats = ref<DailyStats | null>(null)
const statsLoading = ref(false)
const showStartConfirm = ref(false)

const showTaskBrief = computed(() => {
  const s = taskStore.status
  return !!s && s.state !== 'idle'
})

const appliedCount = computed(() => taskStore.status?.stats?.total_applied ?? 0)

const progressPercent = computed(() => {
  const applied = appliedCount.value
  const limit = configStore.config?.delivery.daily_limit ?? 80
  if (limit <= 0) return 0
  return Math.min(100, Math.round((applied / limit) * 100))
})

const taskStateTagType = computed<'success' | 'warning' | 'danger' | 'info'>(() => {
  const state: TaskState | undefined = taskStore.status?.state
  switch (state) {
    case 'running':
      return 'success'
    case 'stopping':
      return 'warning'
    case 'failed':
      return 'danger'
    default:
      return 'info'
  }
})

const taskStateText = computed(() => {
  const map: Record<TaskState, string> = {
    idle: '空闲',
    running: '运行中',
    stopping: '停止中',
    completed: '已完成',
    failed: '失败',
  }
  return map[taskStore.status?.state ?? 'idle'] ?? '未知'
})

const progressStatus = computed<'success' | 'exception' | undefined>(() => {
  const state = taskStore.status?.state
  if (state === 'completed') return 'success'
  if (state === 'failed') return 'exception'
  return undefined
})

async function loadStats() {
  statsLoading.value = true
  try {
    stats.value = await getTodayStats()
  } catch (e) {
    ElMessage.error((e as Error)?.message || '加载今日统计失败')
  } finally {
    statsLoading.value = false
  }
}

async function handleLoadConfig() {
  try {
    await configStore.loadConfig()
    ElMessage.success('配置已加载')
  } catch (e) {
    ElMessage.error((e as Error)?.message || '加载配置失败')
  }
}

async function gotoMonitor() {
  // 任务已在运行 → 直接跳转查看
  if (taskStore.isRunning) {
    router.push('/monitor')
    return
  }
  // 弹出确认弹窗，用户确认后再启动
  showStartConfirm.value = true
}

async function handleStartConfirm() {
  const ok = await taskStore.startTask({ dry_run: false, max_iterations: 100 })
  if (ok) {
    ElMessage.success('投递任务已启动')
  } else {
    ElMessage.error(taskStore.error || '启动失败')
  }
  router.push('/monitor')
}

function gotoConfig() {
  router.push('/config')
}

onMounted(() => {
  loadStats()
  configStore.loadConfig()
  taskStore.refreshStatus()
})
</script>

<template>
  <div class="view-dashboard">
    <!-- 启动确认弹窗 -->
    <StartConfirmDialog
      v-model="showStartConfirm"
      @confirm="handleStartConfirm"
    />

    <!-- 1. 今日统计行：4 个 StatCard -->
    <el-row :gutter="16" class="dashboard-row">
      <el-col :xs="24" :sm="12" :md="6">
        <StatCard
          title="今日扫描"
          :value="stats?.total_scanned ?? 0"
          :icon="Search"
          color="#409eff"
          suffix="个"
          :loading="statsLoading"
        />
      </el-col>
      <el-col :xs="24" :sm="12" :md="6">
        <StatCard
          title="今日投递"
          :value="stats?.total_applied ?? 0"
          :icon="Promotion"
          color="#67c23a"
          suffix="个"
          :loading="statsLoading"
        />
      </el-col>
      <el-col :xs="24" :sm="12" :md="6">
        <StatCard
          title="今日跳过"
          :value="stats?.total_skipped ?? 0"
          :icon="CircleClose"
          color="#909399"
          suffix="个"
          :loading="statsLoading"
        />
      </el-col>
      <el-col :xs="24" :sm="12" :md="6">
        <StatCard
          title="黑名单过滤"
          :value="stats?.blacklist_skipped ?? 0"
          :icon="Warning"
          color="#f56c6c"
          suffix="个"
          :loading="statsLoading"
        />
      </el-col>
    </el-row>

    <!-- 3. 次级统计行：3 个 StatCard -->
    <el-row :gutter="16" class="dashboard-row">
      <el-col :xs="24" :sm="8">
        <StatCard
          title="重复投递过滤"
          :value="stats?.duplicate_skipped ?? 0"
          color="#e6a23c"
          suffix="个"
          :loading="statsLoading"
        />
      </el-col>
      <el-col :xs="24" :sm="8">
        <StatCard
          title="低分跳过"
          :value="stats?.low_score_skipped ?? 0"
          color="#909399"
          suffix="个"
          :loading="statsLoading"
        />
      </el-col>
      <el-col :xs="24" :sm="8">
        <StatCard
          title="上限达成"
          :value="stats?.limit_reached ? '已达到' : '未达到'"
          :color="stats?.limit_reached ? '#f56c6c' : '#909399'"
          :loading="statsLoading"
        />
      </el-col>
    </el-row>

    <!-- 4. 快捷操作 + 配置摘要 -->
    <el-row :gutter="16" class="dashboard-row">
      <el-col :xs="24" :md="12">
        <el-card shadow="hover">
          <template #header>
            <div class="card-header">
              <span class="card-header__title">快捷操作</span>
              <el-button
                text
                :icon="Refresh"
                :loading="statsLoading"
                @click="loadStats"
              >
                刷新统计
              </el-button>
            </div>
          </template>
          <div class="quick-actions">
            <el-button type="success" size="large" :icon="VideoPlay" @click="gotoMonitor">
              一键启动投递
            </el-button>
            <el-button size="large" :icon="Setting" @click="gotoConfig">
              编辑投递配置
            </el-button>
          </div>
        </el-card>
      </el-col>

      <el-col :xs="24" :md="12">
        <el-card shadow="hover">
          <template #header>
            <div class="card-header">
              <span class="card-header__title">当前配置摘要</span>
              <el-button
                v-if="!configStore.config"
                text
                :icon="Refresh"
                :loading="configStore.loading"
                @click="handleLoadConfig"
              >
                加载配置
              </el-button>
            </div>
          </template>
          <el-descriptions v-if="configStore.config" :column="1" border>
            <el-descriptions-item label="评分阈值">
              {{ configStore.config.scoring.threshold }}
            </el-descriptions-item>
            <el-descriptions-item label="每日上限">
              {{ configStore.config.delivery.daily_limit }} 个
            </el-descriptions-item>
            <el-descriptions-item label="去重天数">
              {{ configStore.config.delivery.dedup_days }} 天
            </el-descriptions-item>
          </el-descriptions>
          <div v-else class="config-empty">
            <el-empty description="未加载配置" :image-size="60" />
            <el-button
              type="primary"
              :loading="configStore.loading"
              @click="handleLoadConfig"
            >
              加载配置
            </el-button>
          </div>
        </el-card>
      </el-col>
    </el-row>

    <!-- 5. 任务状态简报 -->
    <el-row v-if="showTaskBrief" :gutter="16" class="dashboard-row">
      <el-col :span="24">
        <el-card shadow="hover">
          <template #header>
            <div class="card-header">
              <span class="card-header__title">任务状态简报</span>
              <el-button text type="primary" @click="gotoMonitor">查看详情</el-button>
            </div>
          </template>
          <div class="task-brief">
            <div class="task-brief__row">
              <span class="task-brief__label">当前状态：</span>
              <el-tag :type="taskStateTagType">{{ taskStateText }}</el-tag>
              <span class="task-brief__label task-brief__label--ml">已投递：</span>
              <span class="task-brief__value">{{ appliedCount }} 个</span>
            </div>
            <el-progress
              :percentage="progressPercent"
              :status="progressStatus"
              class="task-brief__progress"
            />
          </div>
        </el-card>
      </el-col>
    </el-row>
  </div>
</template>

<style scoped>
.view-dashboard {
  display: flex;
  flex-direction: column;
}
.dashboard-row {
  margin-top: 16px;
}
.dashboard-row .el-col {
  margin-bottom: 16px;
}
.card-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.card-header__title {
  font-size: 16px;
  font-weight: 600;
  color: #303133;
}
.quick-actions {
  display: flex;
  gap: 12px;
  flex-wrap: wrap;
}
.quick-actions__hint {
  margin-top: 12px;
}
.config-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 12px;
  padding: 8px 0;
}
.task-brief {
  display: flex;
  flex-direction: column;
  gap: 16px;
}
.task-brief__row {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.task-brief__label {
  font-size: 14px;
  color: #909399;
}
.task-brief__label--ml {
  margin-left: 16px;
}
.task-brief__value {
  font-size: 14px;
  font-weight: 600;
  color: #303133;
}
.task-brief__progress {
  width: 100%;
}
</style>
