<script setup lang="ts">
import type { Decision } from '@/api/types'

defineProps<{
  decisions: Decision[]
}>()

function formatReason(d: Decision): string {
  const parts: string[] = []
  if (d.reason) parts.push(d.reason)
  if (d.skip_reason) parts.push(d.skip_reason)
  if (d.reasons && d.reasons.length > 0) parts.push(...d.reasons)
  return parts.length > 0 ? parts.join('，') : '-'
}

function decisionStatus(d: Decision): string {
  return d.status || d.action || ''
}

function actionLabel(action: string): string {
  const map: Record<string, string> = {
    clicked: '已点头像',
    sent: '已发私信',
    skipped: '已跳过',
    failed: '失败',
    applied: '已发私信',
  }
  return map[action] ?? action ?? '-'
}

function actionType(action: string): 'success' | 'info' | 'danger' | 'warning' {
  if (action === 'sent' || action === 'applied') return 'success'
  if (action === 'failed') return 'danger'
  if (action === 'clicked') return 'warning'
  return 'info'
}

function rowClassName({ row }: { row: Decision }): string {
  const status = decisionStatus(row)
  return status === 'sent' || status === 'applied'
    ? 'log-row-sent'
    : 'log-row-other'
}
</script>

<template>
  <div class="log-viewer">
    <el-table
      :data="decisions"
      :max-height="500"
      :row-class-name="rowClassName"
      size="small"
      border
    >
      <el-table-column prop="username" label="评论昵称" min-width="140" show-overflow-tooltip />
      <el-table-column prop="message" label="私信内容" min-width="180" show-overflow-tooltip />
      <el-table-column label="动作" width="110" align="center">
        <template #default="{ row }">
          <el-tag :type="actionType(decisionStatus(row))" size="small">{{ actionLabel(decisionStatus(row)) }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column label="原因" min-width="220" show-overflow-tooltip>
        <template #default="{ row }">
          {{ formatReason(row) }}
        </template>
      </el-table-column>
      <template #empty>
        <el-empty description="暂无决策日志" :image-size="80" />
      </template>
    </el-table>
  </div>
</template>

<style scoped>
.log-viewer {
  width: 100%;
}

:deep(.log-row-sent td) {
  background-color: rgba(103, 194, 58, 0.05);
}

:deep(.log-row-other td) {
  background-color: rgba(144, 147, 153, 0.08);
}
</style>
