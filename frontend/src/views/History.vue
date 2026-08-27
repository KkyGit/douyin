<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { Refresh, Search, ArrowLeft } from '@element-plus/icons-vue'
import { getApplications } from '@/api/stats'
import type { JobRecord } from '@/api/types'
import { formatTime } from '@/utils/format'

type StatusFilter = '' | 'applied' | 'skipped' | 'failed'

const statusOptions: { label: string; value: StatusFilter }[] = [
  { label: '全部状态', value: '' },
  { label: '已投递', value: 'applied' },
  { label: '已跳过', value: 'skipped' },
  { label: '失败', value: 'failed' },
]

const statusMeta: Record<
  JobRecord['status'],
  { label: string; type: 'success' | 'info' | 'danger' }
> = {
  applied: { label: '已投递', type: 'success' },
  skipped: { label: '已跳过', type: 'info' },
  failed: { label: '失败', type: 'danger' },
}

const items = ref<JobRecord[]>([])
const total = ref(0)
const loading = ref(false)
let loadSeq = 0

const filterStatus = ref<StatusFilter>('')
const filterDate = ref<string>('')

const page = ref(1)
const pageSize = ref(20)

const drawerVisible = ref(false)
const current = ref<JobRecord | null>(null)

const hasFilter = computed(() => filterStatus.value !== '' || filterDate.value !== '')

function statusMetaOf(status: string): { label: string; type: 'success' | 'info' | 'danger' } {
  return statusMeta[status as JobRecord['status']] ?? { label: status, type: 'info' }
}

function parseReasons(raw: string | null): string[] {
  if (!raw) return []
  try {
    const parsed = JSON.parse(raw)
    if (Array.isArray(parsed)) {
      return parsed.filter((x): x is string => typeof x === 'string')
    }
    if (typeof parsed === 'string') return [parsed]
  } catch {
    // 非 JSON，按分隔符兜底
    return raw
      .split(/[;,，；\n]/)
      .map((s) => s.trim())
      .filter(Boolean)
  }
  return []
}

const currentReasons = computed(() =>
  current.value ? parseReasons(current.value.score_reasons) : [],
)

async function load() {
  const seq = ++loadSeq
  loading.value = true
  try {
    const res = await getApplications({
      limit: pageSize.value,
      offset: (page.value - 1) * pageSize.value,
      status: filterStatus.value || undefined,
      date: filterDate.value || undefined,
    })
    if (seq !== loadSeq) return
    items.value = res.items
    total.value = res.total
  } catch (e) {
    if (seq !== loadSeq) return
    ElMessage.error((e as Error)?.message || '加载投递历史失败')
  } finally {
    if (seq === loadSeq) loading.value = false
  }
}

function handleSearch() {
  page.value = 1
  load()
}

function handleReset() {
  filterStatus.value = ''
  filterDate.value = ''
  page.value = 1
  load()
}

function handlePageChange(p: number) {
  page.value = p
  load()
}

function handleSizeChange(s: number) {
  pageSize.value = s
  page.value = 1
  load()
}

function openDetail(row: JobRecord) {
  current.value = row
  drawerVisible.value = true
}

function closeDetail() {
  drawerVisible.value = false
}

onMounted(() => {
  load()
})
</script>

<template>
  <div class="view-history">
    <!-- 过滤栏 -->
    <el-card shadow="never" class="block-card">
      <div class="filter-bar">
        <div class="filter-item">
          <span class="filter-label">状态</span>
          <el-select v-model="filterStatus" style="width: 140px" @change="handleSearch">
            <el-option
              v-for="o in statusOptions"
              :key="o.value"
              :label="o.label"
              :value="o.value"
            />
          </el-select>
        </div>
        <div class="filter-item">
          <span class="filter-label">日期</span>
          <el-date-picker
            v-model="filterDate"
            type="date"
            value-format="YYYY-MM-DD"
            placeholder="选择日期"
            style="width: 180px"
            :clearable="true"
            @change="handleSearch"
          />
        </div>
        <el-button type="primary" :icon="Search" @click="handleSearch">查询</el-button>
        <el-button :icon="Refresh" @click="handleReset" :disabled="!hasFilter">重置</el-button>
        <div class="filter-actions">
          <el-button :icon="Refresh" circle :loading="loading" @click="load" />
        </div>
      </div>
    </el-card>

    <!-- 表格 -->
    <el-card shadow="never" class="block-card">
      <el-table
        v-loading="loading"
        :data="items"
        stripe
        style="width: 100%"
        empty-text="暂无投递记录"
      >
        <el-table-column label="时间" width="170">
          <template #default="{ row }">
            {{ row.apply_time ? formatTime(row.apply_time) : '-' }}
          </template>
        </el-table-column>
        <el-table-column prop="company_name" label="公司" min-width="160" show-overflow-tooltip />
        <el-table-column prop="job_title" label="职位" min-width="200" show-overflow-tooltip />
        <el-table-column prop="city" label="城市" width="100" />
        <el-table-column prop="salary" label="薪资" width="140" show-overflow-tooltip />
        <el-table-column label="评分" width="90" align="center">
          <template #default="{ row }">
            <span v-if="row.job_score !== null && row.job_score !== undefined" class="score-cell">
              {{ row.job_score }}
            </span>
            <span v-else class="text-muted">-</span>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="100" align="center">
          <template #default="{ row }">
            <el-tag :type="statusMetaOf(row.status).type" size="small">
              {{ statusMetaOf(row.status).label }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="100" align="center" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" size="small" @click="openDetail(row)">详情</el-button>
          </template>
        </el-table-column>
      </el-table>

      <div class="pagination-bar">
        <el-pagination
          v-model:current-page="page"
          v-model:page-size="pageSize"
          :page-sizes="[10, 20, 50, 100]"
          :total="total"
          layout="total, sizes, prev, pager, next, jumper"
          background
          @current-change="handlePageChange"
          @size-change="handleSizeChange"
        />
      </div>
    </el-card>

    <!-- 详情抽屉 -->
    <el-drawer
      v-model="drawerVisible"
      title="投递记录详情"
      direction="rtl"
      size="480px"
      :before-close="closeDetail"
    >
      <div v-if="current" class="detail-content">
        <el-descriptions :column="1" border>
          <el-descriptions-item label="公司">{{ current.company_name }}</el-descriptions-item>
          <el-descriptions-item label="职位">{{ current.job_title }}</el-descriptions-item>
          <el-descriptions-item label="城市">{{ current.city || '-' }}</el-descriptions-item>
          <el-descriptions-item label="薪资">{{ current.salary || '-' }}</el-descriptions-item>
          <el-descriptions-item label="评分">
            <span v-if="current.job_score !== null && current.job_score !== undefined">
              {{ current.job_score }}
            </span>
            <span v-else class="text-muted">-</span>
          </el-descriptions-item>
          <el-descriptions-item label="状态">
            <el-tag :type="statusMetaOf(current.status).type" size="small">
              {{ statusMetaOf(current.status).label }}
            </el-tag>
          </el-descriptions-item>
          <el-descriptions-item label="投递时间">
            {{ current.apply_time ? formatTime(current.apply_time) : '-' }}
          </el-descriptions-item>
          <el-descriptions-item v-if="current.skip_reason" label="跳过原因">
            <span class="skip-reason">{{ current.skip_reason }}</span>
          </el-descriptions-item>
        </el-descriptions>

        <div v-if="currentReasons.length" class="reasons-block">
          <div class="reasons-title">评分理由</div>
          <ul class="reasons-list">
            <li v-for="(r, i) in currentReasons" :key="i">{{ r }}</li>
          </ul>
        </div>
        <div v-else class="reasons-empty">
          <el-text type="info" size="small">无评分理由记录</el-text>
        </div>

        <el-button class="detail-close" :icon="ArrowLeft" @click="closeDetail">关闭</el-button>
      </div>
    </el-drawer>
  </div>
</template>

<style scoped>
.view-history {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.block-card {
  width: 100%;
}

.filter-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px 16px;
}

.filter-item {
  display: flex;
  align-items: center;
  gap: 8px;
}

.filter-label {
  font-size: 14px;
  color: #606266;
  white-space: nowrap;
}

.filter-actions {
  margin-left: auto;
}

.pagination-bar {
  margin-top: 16px;
  display: flex;
  justify-content: flex-end;
}

.score-cell {
  font-weight: 600;
  color: #409eff;
}

.text-muted {
  color: #c0c4cc;
}

.detail-content {
  padding: 0 4px;
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.skip-reason {
  color: #e6a23c;
  font-weight: 500;
}

.reasons-block {
  background-color: #f5f7fa;
  border-radius: 6px;
  padding: 12px 16px;
}

.reasons-title {
  font-size: 14px;
  font-weight: 600;
  color: #303133;
  margin-bottom: 8px;
}

.reasons-list {
  margin: 0;
  padding-left: 20px;
  color: #606266;
  font-size: 13px;
  line-height: 1.8;
}

.reasons-empty {
  padding: 8px 0;
}

.detail-close {
  align-self: flex-start;
  margin-top: 8px;
}
</style>
