<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { Refresh, Search, Promotion, CircleClose, TrendCharts } from '@element-plus/icons-vue'
import { Line, Bar } from 'vue-chartjs'
import {
  Chart as ChartJS,
  Title,
  Tooltip,
  Legend,
  PointElement,
  LineElement,
  CategoryScale,
  LinearScale,
  BarElement,
  Filler,
  type ChartData,
  type ChartOptions,
} from 'chart.js'
import StatCard from '@/components/StatCard.vue'
import { getDailyStats } from '@/api/stats'
import type { DailyStats } from '@/api/types'

ChartJS.register(
  Title,
  Tooltip,
  Legend,
  PointElement,
  LineElement,
  CategoryScale,
  LinearScale,
  BarElement,
  Filler,
)

const rangeOptions = [
  { label: '近 7 天', value: 7 },
  { label: '近 14 天', value: 14 },
  { label: '近 30 天', value: 30 },
]

const days = ref(7)
const data = ref<DailyStats[]>([])
const loading = ref(false)
let loadSeq = 0

const labels = computed(() => data.value.map((d) => d.date.slice(5))) // MM-DD

const sum = (sel: (d: DailyStats) => number) =>
  data.value.reduce((acc, d) => acc + sel(d), 0)

const totalScanned = computed(() => sum((d) => d.total_scanned))
const totalApplied = computed(() => sum((d) => d.total_applied))
const totalSkipped = computed(() => sum((d) => d.total_skipped))
const avgApplied = computed(() =>
  data.value.length ? Math.round(totalApplied.value / data.value.length) : 0,
)

const summaryCards = computed(() => [
  { title: '累计扫描', value: totalScanned.value, icon: Search, color: '#409eff', suffix: '个' },
  { title: '累计投递', value: totalApplied.value, icon: Promotion, color: '#67c23a', suffix: '个' },
  { title: '累计跳过', value: totalSkipped.value, icon: CircleClose, color: '#909399', suffix: '个' },
  { title: '日均投递', value: avgApplied.value, icon: TrendCharts, color: '#e6a23c', suffix: '个' },
])

const lineData = computed<ChartData<'line'>>(() => ({
  labels: labels.value,
  datasets: [
    {
      label: '扫描',
      data: data.value.map((d) => d.total_scanned),
      borderColor: '#409eff',
      backgroundColor: 'rgba(64, 158, 255, 0.15)',
      tension: 0.35,
      fill: true,
      pointRadius: 3,
      pointHoverRadius: 5,
    },
    {
      label: '投递',
      data: data.value.map((d) => d.total_applied),
      borderColor: '#67c23a',
      backgroundColor: 'rgba(103, 194, 58, 0.15)',
      tension: 0.35,
      fill: true,
      pointRadius: 3,
      pointHoverRadius: 5,
    },
    {
      label: '跳过',
      data: data.value.map((d) => d.total_skipped),
      borderColor: '#909399',
      backgroundColor: 'rgba(144, 147, 153, 0.1)',
      tension: 0.35,
      fill: false,
      pointRadius: 3,
      pointHoverRadius: 5,
    },
  ],
}))

const lineOptions: ChartOptions<'line'> = {
  responsive: true,
  maintainAspectRatio: false,
  plugins: {
    legend: { position: 'top' },
    tooltip: { mode: 'index', intersect: false },
  },
  scales: {
    y: { beginAtZero: true, ticks: { precision: 0 } },
  },
  interaction: { mode: 'index', intersect: false },
}

const barData = computed<ChartData<'bar'>>(() => ({
  labels: labels.value,
  datasets: [
    {
      label: '黑名单',
      data: data.value.map((d) => d.blacklist_skipped),
      backgroundColor: '#f56c6c',
    },
    {
      label: '去重',
      data: data.value.map((d) => d.duplicate_skipped),
      backgroundColor: '#e6a23c',
    },
    {
      label: '低分',
      data: data.value.map((d) => d.low_score_skipped),
      backgroundColor: '#909399',
    },
  ],
}))

const barOptions: ChartOptions<'bar'> = {
  responsive: true,
  maintainAspectRatio: false,
  plugins: {
    legend: { position: 'top' },
    tooltip: { mode: 'index', intersect: false },
  },
  scales: {
    y: { beginAtZero: true, ticks: { precision: 0 } },
  },
  interaction: { mode: 'index', intersect: false },
}

async function load() {
  const seq = ++loadSeq
  loading.value = true
  try {
    const res = await getDailyStats(days.value)
    if (seq !== loadSeq) return
    data.value = res
  } catch (e) {
    if (seq !== loadSeq) return
    ElMessage.error((e as Error)?.message || '加载报表数据失败')
  } finally {
    if (seq === loadSeq) loading.value = false
  }
}

watch(days, () => load())

onMounted(() => {
  load()
})
</script>

<template>
  <div class="view-report">
    <!-- 顶部控制条 -->
    <el-card shadow="never" class="block-card">
      <div class="control-bar">
        <span class="control-title">报表范围</span>
        <el-radio-group v-model="days" size="small">
          <el-radio-button
            v-for="o in rangeOptions"
            :key="o.value"
            :value="o.value"
          >
            {{ o.label }}
          </el-radio-button>
        </el-radio-group>
        <div class="control-actions">
          <el-button :icon="Refresh" circle :loading="loading" @click="load" />
        </div>
      </div>
    </el-card>

    <!-- 概览卡片 -->
    <el-row :gutter="16">
      <el-col v-for="c in summaryCards" :key="c.title" :xs="24" :sm="12" :md="6">
        <StatCard
          :title="c.title"
          :value="c.value"
          :icon="c.icon"
          :color="c.color"
          :suffix="c.suffix"
          :loading="loading"
        />
      </el-col>
    </el-row>

    <!-- 趋势折线图 -->
    <el-card shadow="never" class="block-card">
      <template #header>
        <span class="card-title">投递趋势（扫描 / 投递 / 跳过）</span>
      </template>
      <div class="chart-wrap" v-loading="loading">
        <Line v-if="data.length" :data="lineData" :options="lineOptions" />
        <el-empty v-else description="暂无数据" :image-size="80" />
      </div>
    </el-card>

    <!-- 跳过分布柱状图 -->
    <el-card shadow="never" class="block-card">
      <template #header>
        <span class="card-title">跳过分布（黑名单 / 去重 / 低分）</span>
      </template>
      <div class="chart-wrap" v-loading="loading">
        <Bar v-if="data.length" :data="barData" :options="barOptions" />
        <el-empty v-else description="暂无数据" :image-size="80" />
      </div>
    </el-card>

    <!-- 明细表 -->
    <el-card shadow="never" class="block-card">
      <template #header>
        <span class="card-title">每日明细</span>
      </template>
      <el-table :data="data" stripe size="small" v-loading="loading" empty-text="暂无数据">
        <el-table-column prop="date" label="日期" width="120" />
        <el-table-column prop="total_scanned" label="扫描" width="90" align="right" />
        <el-table-column prop="total_applied" label="投递" width="90" align="right" />
        <el-table-column prop="total_skipped" label="跳过" width="90" align="right" />
        <el-table-column prop="blacklist_skipped" label="黑名单" width="90" align="right" />
        <el-table-column prop="duplicate_skipped" label="去重" width="90" align="right" />
        <el-table-column prop="low_score_skipped" label="低分" width="90" align="right" />
        <el-table-column label="上限达成" width="100" align="center">
          <template #default="{ row }">
            <el-tag v-if="row.limit_reached" type="danger" size="small">已达</el-tag>
            <el-tag v-else type="info" size="small">未达</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="运行时段" min-width="160">
          <template #default="{ row }">
            <span v-if="row.start_time && row.end_time">
              {{ row.start_time.slice(11, 16) }} - {{ row.end_time.slice(11, 16) }}
            </span>
            <span v-else class="text-muted">-</span>
          </template>
        </el-table-column>
      </el-table>
    </el-card>
  </div>
</template>

<style scoped>
.view-report {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.block-card {
  width: 100%;
}

.control-bar {
  display: flex;
  align-items: center;
  gap: 16px;
}

.control-title {
  font-size: 14px;
  color: #606266;
}

.control-actions {
  margin-left: auto;
}

.card-title {
  font-weight: 600;
  font-size: 15px;
}

.chart-wrap {
  height: 320px;
  display: flex;
  align-items: center;
  justify-content: center;
}

.text-muted {
  color: #c0c4cc;
}

.el-row .el-col {
  margin-bottom: 16px;
}
</style>
