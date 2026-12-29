<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { Refresh, Search, Delete, Monitor } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import { api } from '@/api/index'

type LogEntry =
  | { id: number; kind: 'log'; line: string; time: string; level: string; text: string; isWait: boolean }
  | { id: number; kind: 'gap'; seconds: number; label: string }

interface FlowRow {
  id: number
  time: string
  user: string
  buttons: string
  judgments: string
  message: string
  result: string
}

interface TailResponse {
  lines?: string[]
  offset?: number
  size?: number
  file?: string
  error?: string
}

const entries = ref<LogEntry[]>([])
const offset = ref<number | null>(null)
const file = ref('douyin_dm.log')
const level = ref('')
const keyword = ref('')
const onlyWait = ref(false)
const autoFollow = ref(true)
const viewMode = ref<'all' | 'flow'>('all')
const loading = ref(false)
const calibrating = ref(false)
const showCalibration = ref(false)
const calibration = ref<Record<string, unknown> | null>(null)
const lastUpdate = ref('')
const fileSize = ref(0)
const errorMessage = ref('')

const containerRef = ref<HTMLElement | null>(null)
let timer: number | undefined
let inFlight = false
let nextId = 0
let lastTs: number | null = null

const MAX_ENTRIES = 1500
const GAP_SECONDS = 3

// 等待/卡顿特征：主动等待、远端超时、加载/界面切换等
const WAIT_RE = /周期补齐等待|节奏等待|原地等待|等待视频加载|等待界面切换|等待搜索结果|加载中|VLM 调用失败|Read timed out|超时|前置失败|未进入预期页面|误点纠正|停止请求/

function parseLine(line: string): { time: string; level: string; text: string; ts: number | null } {
  const m = line.match(/^(\d{4}-\d{2}-\d{2})?\s*(\d{2}):(\d{2}):(\d{2})\s+\[(\w+)\]\s*(.*)$/)
  if (!m) {
    return { time: '', level: '', text: line, ts: null }
  }
  const date = m[1] || new Date().toISOString().slice(0, 10)
  const ts = new Date(`${date}T${m[2]}:${m[3]}:${m[4]}`).getTime() / 1000
  return { time: `${date.slice(5)} ${m[2]}:${m[3]}:${m[4]}`, level: m[5], text: m[6], ts }
}

function appendLines(rawLines: string[]) {
  const allowGap = !level.value && !keyword.value
  for (const line of rawLines) {
    const parsed = parseLine(line)
    if (allowGap && parsed.ts !== null && lastTs !== null) {
      const diff = parsed.ts - lastTs
      if (diff >= GAP_SECONDS && diff < 3600) {
        entries.value.push({
          id: nextId++,
          kind: 'gap',
          seconds: Math.round(diff),
          label: diff >= 10
            ? '可能卡在远端 VLM / 抖音加载 / 周期等待'
            : '短暂停顿（等待加载或界面切换）',
        })
      }
    }
    if (parsed.ts !== null) lastTs = parsed.ts
    entries.value.push({
      id: nextId++,
      kind: 'log',
      line,
      time: parsed.time,
      level: parsed.level,
      text: parsed.text,
      isWait: WAIT_RE.test(line),
    })
  }
  if (entries.value.length > MAX_ENTRIES) {
    entries.value = entries.value.slice(-MAX_ENTRIES)
  }
}

async function fetchTail(reset = false) {
  if (inFlight) return
  inFlight = true
  loading.value = true
  errorMessage.value = ''
  try {
    const data = await api.get<TailResponse>('/logs/tail', {
      params: {
        offset: reset ? undefined : offset.value ?? undefined,
        lines: 500,
        level: level.value,
        keyword: keyword.value,
        file: file.value,
      },
    })
    if (data.error) {
      errorMessage.value = data.error
    } else {
      if (reset) {
        entries.value = []
        lastTs = null
      }
      appendLines(data.lines || [])
      if (typeof data.offset === 'number') offset.value = data.offset
      if (typeof data.size === 'number') fileSize.value = data.size
      lastUpdate.value = new Date().toLocaleTimeString('zh-CN', { hour12: false })
    }
  } catch (e: unknown) {
    errorMessage.value = e instanceof Error ? e.message : '日志接口请求失败'
  } finally {
    inFlight = false
    loading.value = false
    if (autoFollow.value) {
      await nextTick()
      if (containerRef.value) {
        containerRef.value.scrollTop = containerRef.value.scrollHeight
      }
    }
  }
}

function resetAndFetch() {
  offset.value = null
  lastTs = null
  entries.value = []
  fetchTail(true)
}

async function runCalibration() {
  calibrating.value = true
  try {
    const data = await api.post<Record<string, unknown>>('/calibration/check')
    calibration.value = data
    showCalibration.value = true
    if (!data.ok) ElMessage.warning(String(data.error || '自检未通过'))
  } catch (e: unknown) {
    ElMessage.error(e instanceof Error ? e.message : '屏幕自检请求失败')
  } finally {
    calibrating.value = false
  }
}

const FLOW_RE = /\[流水\] 用户=「([^」]*)」 \| 按钮=(.*?) \| 判断=(.*?) \| 私信=(.*?) \| 结果=(.*)$/

function parseFlow(entry: LogEntry): FlowRow | null {
  if (entry.kind !== 'log') return null
  const m = entry.line.match(FLOW_RE)
  if (!m) return null
  return {
    id: entry.id,
    time: entry.time,
    user: m[1],
    buttons: m[2],
    judgments: m[3],
    message: m[4],
    result: m[5],
  }
}

const flowRows = computed<FlowRow[]>(() =>
  entries.value
    .map(parseFlow)
    .filter((r): r is FlowRow => r !== null)
    .reverse(),
)

const visibleEntries = computed(() =>
  onlyWait.value
    ? entries.value.filter((e) => e.kind === 'gap' || e.isWait)
    : entries.value,
)

function resultType(result: string): 'success' | 'danger' | 'warning' | 'info' {
  if (result === '已发送') return 'success'
  if (result.includes('失败') || result.includes('不匹配')) return 'danger'
  if (result.includes('跳过')) return 'warning'
  return 'info'
}

const waitCount = computed(() => entries.value.filter((e) => e.kind === 'gap').length)
const sizeText = computed(() => {
  if (fileSize.value < 1024 * 1024) return `${(fileSize.value / 1024).toFixed(1)} KB`
  return `${(fileSize.value / 1024 / 1024).toFixed(1)} MB`
})

watch([level, keyword, file], () => resetAndFetch())

onMounted(() => {
  resetAndFetch()
  timer = window.setInterval(() => fetchTail(), 1000)
})

onUnmounted(() => {
  if (timer !== undefined) window.clearInterval(timer)
})
</script>

<template>
  <div class="logs-page">
    <el-card shadow="never" class="toolbar-card">
      <div class="toolbar">
        <el-select v-model="file" size="small" style="width: 150px">
          <el-option label="主日志 (douyin)" value="douyin_dm.log" />
          <el-option label="坐标埋点 (trace)" value="action_trace.log" />
        </el-select>
        <el-select v-model="level" size="small" clearable placeholder="全部级别" style="width: 120px">
          <el-option label="INFO" value="INFO" />
          <el-option label="WARNING" value="WARNING" />
          <el-option label="ERROR" value="ERROR" />
        </el-select>
        <el-input
          v-model="keyword"
          size="small"
          clearable
          placeholder="关键词过滤，如 Read timed out"
          :prefix-icon="Search"
          style="width: 240px"
        />
        <el-radio-group v-model="viewMode" size="small">
          <el-radio-button value="all">全部日志</el-radio-button>
          <el-radio-button value="flow">操作流水</el-radio-button>
        </el-radio-group>
        <el-switch v-if="viewMode === 'all'" v-model="onlyWait" size="small" active-text="只看等待/卡顿" />
        <el-switch v-if="viewMode === 'all'" v-model="autoFollow" size="small" active-text="自动跟随" />
        <el-button size="small" :icon="Monitor" :loading="calibrating" @click="runCalibration">屏幕自检</el-button>
        <el-button size="small" :icon="Refresh" :loading="loading" @click="fetchTail()">刷新</el-button>
        <el-button size="small" :icon="Delete" @click="resetAndFetch">重载尾部</el-button>
      </div>
      <div class="status-bar">
        <span v-if="viewMode === 'flow'">操作流水 {{ flowRows.length }} 条（按时间倒序，显示最新）</span>
        <span>日志大小 {{ sizeText }}</span>
        <span>显示 {{ visibleEntries.length }} 行（最多保留 {{ MAX_ENTRIES }} 行）</span>
        <span class="status-gap">静默 ≥{{ GAP_SECONDS }}s 共 {{ waitCount }} 次</span>
        <span>最后刷新 {{ lastUpdate || '-' }}</span>
        <span v-if="errorMessage" class="status-error">{{ errorMessage }}</span>
      </div>
    </el-card>

    <el-card shadow="never" class="terminal-card">
      <el-table
        v-if="viewMode === 'flow'"
        :data="flowRows"
        size="small"
        border
        height="100%"
        style="width: 100%"
      >
        <el-table-column prop="time" label="时间" width="115" />
        <el-table-column prop="user" label="用户昵称" min-width="140" show-overflow-tooltip />
        <el-table-column prop="buttons" label="点击的按钮" min-width="200" show-overflow-tooltip />
        <el-table-column prop="judgments" label="判断结果" min-width="240" show-overflow-tooltip />
        <el-table-column prop="message" label="私信内容" min-width="120" show-overflow-tooltip />
        <el-table-column label="结果" width="130" align="center">
          <template #default="{ row }">
            <el-tag :type="resultType(row.result)" size="small">{{ row.result }}</el-tag>
          </template>
        </el-table-column>
        <template #empty>
          <el-empty description="暂无操作流水，运行任务后自动生成" :image-size="80" />
        </template>
      </el-table>

      <div v-else ref="containerRef" class="log-terminal">
        <div
          v-for="item in visibleEntries"
          :key="item.id"
          class="log-row"
          :class="{
            'log-gap': item.kind === 'gap',
            'log-wait': item.kind === 'log' && item.isWait,
            'log-flow': item.kind === 'log' && item.line.includes('[流水]'),
            'log-warn': item.kind === 'log' && item.level === 'WARNING',
            'log-error': item.kind === 'log' && item.level === 'ERROR',
          }"
        >
          <template v-if="item.kind === 'gap'">
            <span class="gap-icon">⏱</span>
            <span class="gap-text">静默 {{ item.seconds }}s — {{ item.label }}</span>
          </template>
          <template v-else>
            <span class="log-time">{{ item.time }}</span>
            <span class="log-level">{{ item.level }}</span>
            <span class="log-text">{{ item.text }}</span>
          </template>
        </div>
        <div v-if="!visibleEntries.length" class="log-empty">暂无日志，等待新输出...</div>
      </div>
    </el-card>

    <el-dialog v-model="showCalibration" title="屏幕自适应自检" width="560px">
      <template v-if="calibration">
        <el-descriptions :column="2" border size="small" class="cal-meta">
          <el-descriptions-item label="窗口矩形">{{ calibration.window_rect || '-' }}</el-descriptions-item>
          <el-descriptions-item label="归一化截图">{{ calibration.screenshot_size || '-' }}</el-descriptions-item>
          <el-descriptions-item label="基准宽度">{{ calibration.canonical_width || '-' }}</el-descriptions-item>
          <el-descriptions-item label="坐标换算系数">{{ calibration.coordinate_scale ?? '-' }}</el-descriptions-item>
        </el-descriptions>
        <div class="cal-title">关键像素检测命中</div>
        <el-descriptions :column="1" border size="small">
          <el-descriptions-item v-for="(val, key) in (calibration.detections as Record<string, unknown> || {})" :key="String(key)" :label="String(key)">
            {{ typeof val === 'object' ? JSON.stringify(val) : val }}
          </el-descriptions-item>
        </el-descriptions>
        <div v-if="(calibration.hints as string[] | undefined)?.length" class="cal-hints">
          <div v-for="(h, i) in (calibration.hints as string[])" :key="i">• {{ h }}</div>
        </div>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.logs-page {
  display: flex;
  flex-direction: column;
  gap: 12px;
  height: calc(100vh - 116px);
}
.toolbar-card {
  flex: none;
}
.toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
}
.status-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 16px;
  margin-top: 10px;
  font-size: 12px;
  color: #909399;
}
.status-gap {
  color: #e6a23c;
}
.status-error {
  color: #f56c6c;
}
.terminal-card {
  flex: 1;
  min-height: 0;
  display: flex;
}
.terminal-card :deep(.el-card__body) {
  flex: 1;
  min-height: 0;
  padding: 0;
  display: flex;
}
.log-terminal {
  flex: 1;
  overflow-y: auto;
  background: #0d1117;
  color: #c9d1d9;
  font-family: 'SFMono-Regular', Consolas, 'Liberation Mono', Menlo, monospace;
  font-size: 12px;
  line-height: 1.65;
  padding: 10px 14px;
}
.log-row {
  white-space: pre-wrap;
  word-break: break-all;
  padding: 1px 4px;
  border-radius: 3px;
}
.log-time {
  color: #6e7681;
  margin-right: 8px;
}
.log-level {
  display: inline-block;
  min-width: 60px;
  color: #58a6ff;
  margin-right: 8px;
}
.log-wait .log-text {
  color: #79c0ff;
}
.log-flow {
  background: rgba(88, 166, 255, 0.09);
}
.log-flow .log-text {
  color: #a5d6ff;
  font-weight: 600;
}
.log-warn .log-level,
.log-warn .log-text {
  color: #e3b341;
}
.log-error .log-level,
.log-error .log-text {
  color: #ff7b72;
}
.log-gap {
  margin: 5px 0;
  padding: 4px 10px;
  background: rgba(230, 162, 60, 0.14);
  border-left: 3px solid #e6a23c;
  color: #f0c78a;
  font-weight: 600;
}
.gap-icon {
  margin-right: 6px;
}
.log-empty {
  color: #6e7681;
  padding: 20px;
  text-align: center;
}
.cal-meta {
  margin-bottom: 14px;
}
.cal-title {
  font-weight: 600;
  margin: 0 0 8px;
  color: #303133;
}
.cal-hints {
  margin-top: 12px;
  font-size: 12px;
  color: #e6a23c;
  line-height: 1.8;
}
</style>
