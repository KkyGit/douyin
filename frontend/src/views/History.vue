<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { Refresh, Search, ArrowLeft } from '@element-plus/icons-vue'
import { getEvents, updateConversion } from '@/api/stats'
import type { ConversionUpdatePayload, DouyinEvent } from '@/api/types'
import { formatTime } from '@/utils/format'

type StatusFilter = '' | DouyinEvent['status']

const statusOptions: { label: string; value: StatusFilter }[] = [
  { label: '全部状态', value: '' },
  { label: '已点头像', value: 'clicked' },
  { label: '已发私信', value: 'sent' },
  { label: '已跳过', value: 'skipped' },
  { label: '失败', value: 'failed' },
]

const statusMeta: Record<
  DouyinEvent['status'],
  { label: string; type: 'success' | 'info' | 'danger' | 'warning' }
> = {
  clicked: { label: '已点头像', type: 'warning' },
  sent: { label: '已发私信', type: 'success' },
  skipped: { label: '已跳过', type: 'info' },
  failed: { label: '失败', type: 'danger' },
}

const items = ref<DouyinEvent[]>([])
const total = ref(0)
const loading = ref(false)
let loadSeq = 0

const filterStatus = ref<StatusFilter>('')
const filterDate = ref<string>('')
const filterUsername = ref('')
const filterAccount = ref('')
const filterIntentOnly = ref(false)
const filterVideoIndex = ref('')

const page = ref(1)
const pageSize = ref(20)

const drawerVisible = ref(false)
const current = ref<DouyinEvent | null>(null)

// 转化标记弹窗
const conversionVisible = ref(false)
const conversionSaving = ref(false)
const conversionTarget = ref<DouyinEvent | null>(null)
const conversionForm = ref({ replied: false, converted: false, note: '' })

const hasFilter = computed(
  () =>
    filterStatus.value !== '' ||
    filterDate.value !== '' ||
    filterUsername.value !== '' ||
    filterAccount.value !== '' ||
    filterIntentOnly.value ||
    filterVideoIndex.value !== '',
)

function videoLabel(index: number | null | undefined): string {
  return index === null || index === undefined ? '-' : `视频#${index}`
}

function boolTagType(value: boolean | null): 'success' | 'warning' | 'info' {
  if (value === true) return 'success'
  if (value === false) return 'warning'
  return 'info'
}

function boolTagLabel(value: boolean | null, yes: string, no: string): string {
  if (value === true) return yes
  if (value === false) return no
  return '未记录'
}

function statusMetaOf(status: string): { label: string; type: 'success' | 'info' | 'danger' | 'warning' } {
  return statusMeta[status as DouyinEvent['status']] ?? { label: status, type: 'info' }
}

async function load() {
  const seq = ++loadSeq
  loading.value = true
  try {
    const parsedVideoIndex = Number(filterVideoIndex.value)
    const res = await getEvents({
      limit: pageSize.value,
      offset: (page.value - 1) * pageSize.value,
      status: filterStatus.value || undefined,
      date: filterDate.value || undefined,
      account: filterAccount.value || undefined,
      username: filterUsername.value || undefined,
      intent_only: filterIntentOnly.value || undefined,
      video_index:
        filterVideoIndex.value && Number.isFinite(parsedVideoIndex)
          ? parsedVideoIndex
          : undefined,
    })
    if (seq !== loadSeq) return
    items.value = res.items
    total.value = res.total
  } catch (e) {
    if (seq !== loadSeq) return
    ElMessage.error((e as Error)?.message || '加载私信历史失败')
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
  filterUsername.value = ''
  filterAccount.value = ''
  filterIntentOnly.value = false
  filterVideoIndex.value = ''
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

function openDetail(row: DouyinEvent) {
  current.value = row
  drawerVisible.value = true
}

function closeDetail() {
  drawerVisible.value = false
}

function avatarCoord(row: DouyinEvent): string {
  if (row.avatar_x === null || row.avatar_x === undefined) return '-'
  return `(${row.avatar_x}, ${row.avatar_y})`
}

function openConversion(row: DouyinEvent) {
  conversionTarget.value = row
  conversionForm.value = {
    replied: row.replied ?? false,
    converted: row.converted ?? false,
    note: row.conversion_note ?? '',
  }
  conversionVisible.value = true
}

async function saveConversion() {
  if (!conversionTarget.value) return
  conversionSaving.value = true
  try {
    const payload: ConversionUpdatePayload = {
      replied: conversionForm.value.replied,
      converted: conversionForm.value.converted,
      note: conversionForm.value.note.trim() || null,
    }
    await updateConversion(conversionTarget.value.id, payload)
    ElMessage.success('转化信息已更新')
    conversionVisible.value = false
    await load()
  } catch (e) {
    ElMessage.error((e as Error)?.message || '更新转化信息失败')
  } finally {
    conversionSaving.value = false
  }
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
        <div class="filter-item">
          <span class="filter-label">账号</span>
          <el-input
            v-model="filterAccount"
            placeholder="按账号筛选"
            clearable
            style="width: 150px"
            @keyup.enter="handleSearch"
            @clear="handleSearch"
          />
        </div>
        <div class="filter-item">
          <span class="filter-label">昵称</span>
          <el-input
            v-model="filterUsername"
            placeholder="点击昵称"
            clearable
            style="width: 160px"
            @keyup.enter="handleSearch"
            @clear="handleSearch"
          />
        </div>
        <div class="filter-item">
          <span class="filter-label">来源视频序号</span>
          <el-input
            v-model="filterVideoIndex"
            type="number"
            min="1"
            placeholder="如 1"
            clearable
            style="width: 130px"
            @keyup.enter="handleSearch"
            @clear="handleSearch"
          />
        </div>
        <div class="filter-item">
          <el-switch v-model="filterIntentOnly" @change="handleSearch" />
          <span class="filter-label">仅看意向用户</span>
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
        empty-text="暂无私信记录"
      >
        <el-table-column label="时间" width="170">
          <template #default="{ row }">
            {{ row.clicked_at ? formatTime(row.clicked_at) : '-' }}
          </template>
        </el-table-column>
        <el-table-column prop="account" label="账号" width="120" show-overflow-tooltip>
          <template #default="{ row }">{{ row.account || '-' }}</template>
        </el-table-column>
        <el-table-column prop="username" label="点击昵称" min-width="140" show-overflow-tooltip />
        <el-table-column label="头像坐标" width="130">
          <template #default="{ row }">
            {{ avatarCoord(row) }}
          </template>
        </el-table-column>
        <el-table-column prop="comment_text" label="评论内容" min-width="180" show-overflow-tooltip />
        <el-table-column label="来源视频" width="110" align="center">
          <template #default="{ row }">
            {{ videoLabel(row.video_index) }}
          </template>
        </el-table-column>
        <el-table-column label="命中词" width="120" show-overflow-tooltip>
          <template #default="{ row }">
            <el-tag v-if="row.intent_keyword" type="success" size="small">
              {{ row.intent_keyword }}
            </el-tag>
            <span v-else class="text-muted">-</span>
          </template>
        </el-table-column>
        <el-table-column label="话术" width="120" show-overflow-tooltip>
          <template #default="{ row }">
            {{ row.template_name || '-' }}
          </template>
        </el-table-column>
        <el-table-column label="回复状态" width="100" align="center">
          <template #default="{ row }">
            <el-tag :type="boolTagType(row.replied)" size="small">
              {{ boolTagLabel(row.replied, '已回复', '未回复') }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="转化状态" width="100" align="center">
          <template #default="{ row }">
            <el-tag :type="boolTagType(row.converted)" size="small">
              {{ boolTagLabel(row.converted, '已转化', '未转化') }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="110" align="center">
          <template #default="{ row }">
            <el-tag :type="statusMetaOf(row.status).type" size="small">
              {{ statusMetaOf(row.status).label }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="发送内容 / 原因" min-width="180" show-overflow-tooltip>
          <template #default="{ row }">
            <span v-if="row.sent_content" class="sent-content">{{ row.sent_content }}</span>
            <span v-else-if="row.skip_reason" class="skip-cell">{{ row.skip_reason }}</span>
            <span v-else class="text-muted">-</span>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="160" align="center" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" size="small" @click="openDetail(row)">详情</el-button>
            <el-button link type="success" size="small" @click="openConversion(row)">
              标记转化
            </el-button>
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
      title="评论点击 / 私信记录详情"
      direction="rtl"
      size="480px"
      :before-close="closeDetail"
    >
      <div v-if="current" class="detail-content">
        <el-descriptions :column="1" border>
          <el-descriptions-item label="点击昵称">{{ current.username || '-' }}</el-descriptions-item>
          <el-descriptions-item label="面板昵称">{{ current.panel_username || '-' }}</el-descriptions-item>
          <el-descriptions-item label="头像坐标">{{ avatarCoord(current) }}</el-descriptions-item>
          <el-descriptions-item label="评论内容">{{ current.comment_text || '-' }}</el-descriptions-item>
          <el-descriptions-item label="来源">{{ current.source || '-' }}</el-descriptions-item>
          <el-descriptions-item label="来源视频">{{ videoLabel(current.video_index) }}</el-descriptions-item>
          <el-descriptions-item label="命中词">{{ current.intent_keyword || '-' }}</el-descriptions-item>
          <el-descriptions-item label="话术名">{{ current.template_name || '-' }}</el-descriptions-item>
          <el-descriptions-item label="回复状态">
            <el-tag :type="boolTagType(current.replied)" size="small">
              {{ boolTagLabel(current.replied, '已回复', '未回复') }}
            </el-tag>
          </el-descriptions-item>
          <el-descriptions-item label="转化状态">
            <el-tag :type="boolTagType(current.converted)" size="small">
              {{ boolTagLabel(current.converted, '已转化', '未转化') }}
            </el-tag>
          </el-descriptions-item>
          <el-descriptions-item label="转化备注">{{ current.conversion_note || '-' }}</el-descriptions-item>
          <el-descriptions-item label="更新时间">
            {{ current.updated_at ? formatTime(current.updated_at) : '-' }}
          </el-descriptions-item>
          <el-descriptions-item label="状态">
            <el-tag :type="statusMetaOf(current.status).type" size="small">
              {{ statusMetaOf(current.status).label }}
            </el-tag>
          </el-descriptions-item>
          <el-descriptions-item label="点击时间">
            {{ current.clicked_at ? formatTime(current.clicked_at) : '-' }}
          </el-descriptions-item>
          <el-descriptions-item label="发送内容">{{ current.sent_content || '-' }}</el-descriptions-item>
          <el-descriptions-item label="发送时间">
            {{ current.sent_at ? formatTime(current.sent_at) : '-' }}
          </el-descriptions-item>
          <el-descriptions-item label="消息状态">{{ current.message_status || '-' }}</el-descriptions-item>
          <el-descriptions-item v-if="current.skip_reason" label="跳过原因">
            <span class="skip-reason">{{ current.skip_reason }}</span>
          </el-descriptions-item>
        </el-descriptions>

        <el-button class="detail-close" :icon="ArrowLeft" @click="closeDetail">关闭</el-button>
      </div>
    </el-drawer>

    <!-- 转化标记弹窗 -->
    <el-dialog
      v-model="conversionVisible"
      title="标记转化"
      width="480px"
      :close-on-click-modal="false"
    >
      <div v-if="conversionTarget" class="conversion-hint">
        目标用户：<b>{{ conversionTarget.username || '-' }}</b>
        <span class="text-muted">（{{ videoLabel(conversionTarget.video_index) }}）</span>
      </div>
      <el-form label-width="90px">
        <el-form-item label="已回复">
          <el-switch v-model="conversionForm.replied" />
        </el-form-item>
        <el-form-item label="已转化">
          <el-switch v-model="conversionForm.converted" />
        </el-form-item>
        <el-form-item label="备注">
          <el-input
            v-model="conversionForm.note"
            type="textarea"
            :rows="3"
            placeholder="可记录转化渠道、金额等备注"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="conversionVisible = false">取消</el-button>
        <el-button type="primary" :loading="conversionSaving" @click="saveConversion">
          保存
        </el-button>
      </template>
    </el-dialog>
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

.sent-content {
  color: #67c23a;
}

.skip-cell {
  color: #e6a23c;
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

.detail-close {
  align-self: flex-start;
  margin-top: 8px;
}

.conversion-hint {
  margin-bottom: 16px;
  font-size: 14px;
  color: #606266;
}
</style>
