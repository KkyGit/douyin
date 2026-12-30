<script setup lang="ts">
import { ref, computed, onMounted, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import {
  VideoPlay,
  VideoPause,
  Setting,
  Refresh,
  Pointer,
  ChatDotRound,
  CircleClose,
  Filter,
  CircleCheck,
} from '@element-plus/icons-vue'
import StatCard from '@/components/StatCard.vue'
import StartConfirmDialog from '@/components/StartConfirmDialog.vue'
import { getAccountStats, getTodayStats } from '@/api/stats'
import type { DouyinAccountStatsResponse, DouyinAccountSummary } from '@/api/stats'
import type { DouyinTodayStats, TaskState } from '@/api/types'
import { useAccountStore } from '@/stores/account'
import { useConfigStore } from '@/stores/config'
import { useSystemStore } from '@/stores/system'
import { useTaskStore } from '@/stores/task'

const router = useRouter()
const accountStore = useAccountStore()
const configStore = useConfigStore()
const systemStore = useSystemStore()
const taskStore = useTaskStore()

const stats = ref<DouyinTodayStats | null>(null)
const statsLoading = ref(false)
const accountSummary = ref<DouyinAccountStatsResponse | null>(null)
// 从机视图：仅展示本机今日使用过的账号明细与合计
const slaveRows = computed(() => {
  const used = new Set(accountStore.usedAccountsToday)
  return (accountSummary.value?.items ?? []).filter((item) => used.has(item.account))
})
const slaveTotal = computed(() =>
  slaveRows.value.reduce(
    (acc, row) => ({
      clicked_count: acc.clicked_count + row.clicked_count,
      sent_count: acc.sent_count + row.sent_count,
      duplicate_skipped: acc.duplicate_skipped + row.duplicate_skipped,
    }),
    { clicked_count: 0, sent_count: 0, duplicate_skipped: 0 },
  ),
)
const showStartConfirm = ref(false)
// 默认取后台配置的搜索关键词；用户手动改过则以输入值为准（清空则不检索）
const keywordOverride = ref<string | null>(null)
const searchKeyword = computed({
  get: () => keywordOverride.value ?? configStore.config?.douyin.search_keyword ?? '单身奶爸',
  set: (v: string) => { keywordOverride.value = v },
})

const showTaskBrief = computed(() => {
  const s = taskStore.status
  return !!s && s.state !== 'idle'
})

const sentCount = computed(() => {
  const s = taskStore.status?.stats
  return s ? (s.sent_count ?? s.total_applied ?? 0) : 0
})

const profileFilterSummary = computed(() => {
  const pf = configStore.config?.douyin.profile_filter
  if (!pf) return '全部关闭'
  const enabled = [
    pf.works_enabled ? '作品' : '',
    pf.following_enabled ? '关注' : '',
    pf.followers_enabled ? '粉丝' : '',
    pf.likes_enabled ? '获赞' : '',
    pf.douyin_id_enabled ? '抖音号' : '',
    pf.video_date_enabled ? '作品日期' : '',
  ].filter(Boolean)
  return enabled.length ? `已开启：${enabled.join('、')}` : '全部关闭'
})

const progressPercent = computed(() => {
  const limit = configStore.config?.douyin.daily_limit ?? 80
  if (limit <= 0) return 0
  return Math.min(100, Math.round((sentCount.value / limit) * 100))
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

async function loadAccountSummary() {
  try {
    accountSummary.value = await getAccountStats()
  } catch {
    // 汇总失败不阻断主统计
  }
}

async function loadStats() {
  statsLoading.value = true
  try {
    await loadAccountSummary()
    if (systemStore.role === 'slave' && !accountStore.account) {
      // 从机未填账号时只显示本机今日账号合计，不显示全账号数据
      stats.value = accountSummary.value?.total
        ? {
            ...accountSummary.value.total,
            ...slaveTotal.value,
            limit_reached: false,
          }
        : null
    } else {
      // 主机留空账号 = 全部账号合计；填写账号 = 该账号跨所有机器的今日合计
      stats.value = await getTodayStats(accountStore.account || undefined)
    }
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

async function handleQuickStart() {
  if (taskStore.isRunning) {
    ElMessage.info('任务正在运行中，可点击旁边的「停止任务」按钮')
    return
  }
  if (!accountStore.account) {
    ElMessage.warning('请先在右上角填写当前账号后再启动')
    accountStore.requestSelect()
    return
  }
  showStartConfirm.value = true
}

async function startFromCurrentVideo() {
  // 仅本次任务置空关键词，不改后台默认配置；跳过检索，直接从当前视频点评论开始
  keywordOverride.value = ''
  await handleQuickStart()
}

async function handleStartConfirm() {
  if (!accountStore.account) {
    ElMessage.warning('请先在右上角填写当前账号后再启动')
    accountStore.requestSelect()
    return
  }
  accountStore.recordUsedAccount(accountStore.account)
  const ok = await taskStore.startTask({
    dry_run: false,
    max_iterations: configStore.config?.douyin.max_iterations,
    search_keyword: searchKeyword.value,
    account: accountStore.account,
  })
  if (ok) {
    ElMessage.success('抖音评论私信任务已启动，已留在控制台')
    await loadStats()
  } else {
    ElMessage.error(taskStore.error || '启动失败')
  }
}

async function handleStop() {
  const ok = await taskStore.stopTask()
  if (ok) {
    ElMessage.success('停止请求已发送')
  } else {
    ElMessage.error(taskStore.error || '停止失败')
  }
}

watch(
  () => accountStore.account,
  () => loadStats(),
)

watch(
  () => taskStore.isRunning,
  async (newVal, oldVal) => {
    if (oldVal && !newVal) {
      taskStore.stopPolling()
      await loadStats()
      if (taskStore.status?.state === 'failed') {
        ElMessage.error('任务失败：' + (taskStore.status?.error || '未知错误'))
      } else if (taskStore.status?.state === 'completed') {
        ElMessage.success('任务已完成')
      }
    }
  },
)

function gotoConfig() {
  router.push('/config')
}

function selectAccountRow(row: DouyinAccountSummary) {
  if (row.account) accountStore.switchAccount(row.account)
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
    <StartConfirmDialog v-model="showStartConfirm" @confirm="handleStartConfirm" />

    <!-- 今日统计：按账号过滤，按「筛选 → 执行 → 转化」漏斗排列 -->
    <el-row :gutter="16" class="dashboard-row">
      <el-col :xs="24" :sm="12" :md="6">
        <StatCard
          title="扫描评论"
          :value="stats?.scanned_count ?? 0"
          :icon="Refresh"
          color="#409eff"
          suffix="条"
          :loading="statsLoading"
        />
      </el-col>
      <el-col :xs="24" :sm="12" :md="6">
        <StatCard
          title="意向跳过"
          :value="stats?.intent_skipped ?? 0"
          :icon="Filter"
          color="#e6a23c"
          suffix="个"
          :loading="statsLoading"
        />
      </el-col>
      <el-col :xs="24" :sm="12" :md="6">
        <StatCard
          title="主页身份跳过"
          :value="stats?.profile_filter_skipped ?? 0"
          :icon="CircleClose"
          color="#f56c6c"
          suffix="个"
          :loading="statsLoading"
        />
      </el-col>
      <el-col :xs="24" :sm="12" :md="6">
        <StatCard
          title="去重跳过"
          :value="stats?.duplicate_skipped ?? 0"
          :icon="CircleClose"
          color="#e6a23c"
          suffix="个"
          :loading="statsLoading"
        />
      </el-col>
    </el-row>

    <el-row :gutter="16" class="dashboard-row">
      <el-col :xs="24" :sm="12" :md="6">
        <StatCard
          title="点击头像"
          :value="stats?.clicked_count ?? 0"
          :icon="Pointer"
          color="#409eff"
          suffix="次"
          :loading="statsLoading"
        />
      </el-col>
      <el-col :xs="24" :sm="12" :md="6">
        <StatCard
          title="已发私信"
          :value="stats?.sent_count ?? 0"
          :icon="ChatDotRound"
          color="#67c23a"
          :suffix="`条 / ${stats?.daily_limit ?? 0}`"
          :loading="statsLoading"
        />
      </el-col>
      <el-col :xs="24" :sm="12" :md="6">
        <StatCard
          title="上限达成"
          :value="stats?.limit_reached ? '已达到' : '未达到'"
          :color="stats?.limit_reached ? '#f56c6c' : '#909399'"
          :loading="statsLoading"
        />
      </el-col>
      <el-col :xs="24" :sm="12" :md="6">
        <StatCard
          title="截流转化"
          :value="`${stats?.replied_count ?? 0}/${stats?.converted_count ?? 0}`"
          :icon="CircleCheck"
          color="#67c23a"
          suffix="回复/转化"
          :loading="statsLoading"
        />
      </el-col>
    </el-row>

    <!-- 主机视图：今日各账号汇总 -->
    <el-row v-if="systemStore.role === 'host'" :gutter="16" class="dashboard-row">
      <el-col :span="24">
        <el-card shadow="hover">
          <template #header>
            <div class="card-header">
              <span class="card-header__title">
                今日各账号汇总
                <el-tag size="small" type="info" style="margin-left: 8px">
                  今日活跃账号 {{ accountSummary?.account_count ?? 0 }} 个
                </el-tag>
                <el-tag v-if="!accountStore.account" size="small" type="success" style="margin-left: 6px">
                  全部账号合计
                </el-tag>
              </span>
              <el-button text :icon="Refresh" :loading="statsLoading" @click="loadStats">
                刷新汇总
              </el-button>
            </div>
          </template>
          <el-table
            :data="accountSummary?.items ?? []"
            size="small"
            empty-text="今日暂无账号数据"
            @row-click="selectAccountRow"
          >
            <el-table-column prop="account" label="账号" min-width="140" show-overflow-tooltip />
            <el-table-column prop="clicked_count" label="点击头像" width="100" />
            <el-table-column prop="sent_count" label="已发私信" width="100" />
            <el-table-column prop="duplicate_skipped" label="去重跳过" width="100" />
            <el-table-column prop="total_skipped" label="跳过总数" width="100" />
            <el-table-column label="操作" width="120">
              <template #default="{ row }">
                <el-button link type="primary" @click.stop="selectAccountRow(row)">
                  按此账号筛选
                </el-button>
              </template>
            </el-table-column>
          </el-table>
          <div v-if="accountStore.account" class="account-summary__footer">
            <el-button link type="primary" @click="accountStore.clearAccount()">
              清除账号筛选，查看全部账号合计
            </el-button>
          </div>
        </el-card>
      </el-col>
    </el-row>

    <!-- 从机视图：只看本机今天用过的账号与合计 -->
    <el-row v-else :gutter="16" class="dashboard-row">
      <el-col :span="24">
        <el-card shadow="hover">
          <template #header>
            <div class="card-header">
              <span class="card-header__title">
                本机今日账号
                <el-tag size="small" type="info" style="margin-left: 8px">
                  今日登了 {{ accountStore.usedAccountsToday.length }} 个账号
                </el-tag>
              </span>
              <el-button text :icon="Refresh" :loading="statsLoading" @click="loadStats">
                刷新统计
              </el-button>
            </div>
          </template>
          <el-table
            :data="slaveRows"
            size="small"
            empty-text="今天尚未启动任务，暂无本机账号记录"
          >
            <el-table-column prop="account" label="账号" min-width="160" show-overflow-tooltip />
            <el-table-column prop="clicked_count" label="点击头像" width="110" />
            <el-table-column prop="sent_count" label="已发私信" width="110" />
            <el-table-column prop="duplicate_skipped" label="去重跳过" width="110" />
          </el-table>
          <div class="account-summary__footer">
            本机合计：点击 {{ slaveTotal.clicked_count }} 次 · 已发 {{ slaveTotal.sent_count }} 条
          </div>
        </el-card>
      </el-col>
    </el-row>

    <!-- 3. 快捷操作 + 配置摘要 -->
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
            <el-input
              v-model="searchKeyword"
              style="width: 170px"
              placeholder="搜索关键词（留空不检索）"
              clearable
            />
            <div class="quick-actions__control">
              <el-button
                type="success"
                size="large"
                :icon="VideoPlay"
                :disabled="taskStore.isRunning || taskStore.starting"
                @click="handleQuickStart"
              >
                一键启动私信
              </el-button>
              <el-button
                type="primary"
                size="large"
                :icon="VideoPlay"
                title="跳过关键词搜索，直接从当前视频详情页打开评论区"
                :disabled="taskStore.isRunning || taskStore.starting"
                @click="startFromCurrentVideo"
              >
                从当前视频开始
              </el-button>
              <el-button
                type="danger"
                size="large"
                :icon="VideoPause"
                :loading="taskStore.stopping"
                :disabled="!taskStore.isRunning || taskStore.stopping"
                @click="handleStop"
              >
                停止任务
              </el-button>
            </div>
            <el-button size="large" :icon="Setting" @click="gotoConfig">
              运行配置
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
            <el-descriptions-item label="话术模板">
              {{ configStore.config.douyin.templates?.length || 0 }} 条（{{ configStore.config.douyin.templates?.[0]?.text || '-' }}）
            </el-descriptions-item>
            <el-descriptions-item label="每日私信上限">
              {{ configStore.config.douyin.daily_limit }} 条
            </el-descriptions-item>
            <el-descriptions-item label="去重天数">
              {{ configStore.config.douyin.dedup_days }} 天
            </el-descriptions-item>
            <el-descriptions-item label="滚动步数">
              {{ configStore.config.douyin.scroll_clicks }} 次
            </el-descriptions-item>
            <el-descriptions-item label="主页身份筛选">
              {{ profileFilterSummary }}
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

    <!-- 4. 任务状态简报 -->
    <el-row v-if="showTaskBrief" :gutter="16" class="dashboard-row">
      <el-col :span="24">
        <el-card shadow="hover">
          <template #header>
            <div class="card-header">
              <span class="card-header__title">任务状态简报</span>
            </div>
          </template>
          <div class="task-brief">
            <div class="task-brief__row">
              <span class="task-brief__label">当前状态：</span>
              <el-tag :type="taskStateTagType">{{ taskStateText }}</el-tag>
              <span class="task-brief__label task-brief__label--ml">已发私信：</span>
              <span class="task-brief__value">{{ sentCount }} 条</span>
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
  align-items: center;
}
.quick-actions__control {
  display: flex;
  gap: 8px;
  align-items: center;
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
.account-summary__footer {
  margin-top: 8px;
  text-align: right;
}
</style>
