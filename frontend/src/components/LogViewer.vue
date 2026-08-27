<script setup lang="ts">
import type { Decision } from '@/api/types'

defineProps<{
  decisions: Decision[]
}>()

function formatScore(score?: number | null): string {
  if (score === null || score === undefined) return '-'
  return String(score)
}

function formatReasons(d: Decision): string {
  const parts: string[] = []
  if (d.reasons && d.reasons.length > 0) parts.push(...d.reasons)
  if (d.skip_reason) parts.push(d.skip_reason)
  if (d.matched) parts.push(d.matched)
  return parts.length > 0 ? parts.join('，') : '-'
}

function rowClassName({ row }: { row: Decision }): string {
  return row.action === 'applied' ? 'log-row-applied' : 'log-row-skipped'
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
      <el-table-column prop="iteration" label="轮次" width="80" align="center" />
      <el-table-column prop="idx" label="序号" width="70" align="center" />
      <el-table-column prop="company" label="公司" min-width="140" show-overflow-tooltip />
      <el-table-column prop="title" label="职位" min-width="160" show-overflow-tooltip />
      <el-table-column label="评分" width="80" align="center">
        <template #default="{ row }">
          {{ formatScore(row.score) }}
        </template>
      </el-table-column>
      <el-table-column label="操作" width="100" align="center">
        <template #default="{ row }">
          <el-tag v-if="row.action === 'applied'" type="success" size="small">已投递</el-tag>
          <el-tag v-else type="info" size="small">已跳过</el-tag>
        </template>
      </el-table-column>
      <el-table-column label="原因" min-width="200" show-overflow-tooltip>
        <template #default="{ row }">
          {{ formatReasons(row) }}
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

:deep(.log-row-applied td) {
  background-color: rgba(103, 194, 58, 0.05);
}

:deep(.log-row-skipped td) {
  background-color: rgba(144, 147, 153, 0.08);
}
</style>
