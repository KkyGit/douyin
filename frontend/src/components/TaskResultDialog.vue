<script setup lang="ts">
import { computed } from 'vue'
import type { TaskStatus } from '@/api/types'
import { formatTime } from '@/utils/format'

const props = defineProps<{
  modelValue: boolean
  status: TaskStatus | null
}>()
const emit = defineEmits<{
  'update:modelValue': [value: boolean]
}>()

const dialogVisible = computed({
  get: () => props.modelValue,
  set: (v) => emit('update:modelValue', v),
})

const isSuccess = computed(() => props.status?.state === 'completed')
const title = computed(() => isSuccess.value ? '投递任务完成' : '投递任务异常')
const subTitle = computed(() => {
  if (isSuccess.value) return '本次投递任务已圆满结束'
  return props.status?.error || '任务运行中出现异常'
})

const stats = computed(() => {
  const s = props.status?.stats
  return [
    { label: '扫描总数', value: s?.total_scanned ?? 0, color: '#409eff' },
    { label: '投递成功', value: s?.total_applied ?? 0, color: '#67c23a' },
    { label: '跳过总数', value: s?.total_skipped ?? 0, color: '#909399' },
    { label: '去重跳过', value: s?.duplicate_skipped ?? 0, color: '#e6a23c' },
    { label: '黑名单跳过', value: s?.blacklist_skipped ?? 0, color: '#f56c6c' },
    { label: '低分跳过', value: s?.low_score_skipped ?? 0, color: '#909399' },
  ]
})

const duration = computed(() => {
  const started = props.status?.started_at
  const ended = props.status?.ended_at
  if (!started || !ended) return '—'
  const ms = new Date(ended).getTime() - new Date(started).getTime()
  const min = Math.floor(ms / 60000)
  const sec = Math.floor((ms % 60000) / 1000)
  return `${min}分${sec}秒`
})
</script>

<template>
  <el-dialog
    v-model="dialogVisible"
    :title="isSuccess ? '✅ 投递任务完成' : '⚠️ 投递任务异常'"
    width="520px"
    :close-on-click-modal="false"
    align-center
  >
    <el-result
      :icon="isSuccess ? 'success' : 'warning'"
      :title="title"
      :sub-title="subTitle"
    >
      <template #extra>
        <div class="result-extra">
          <div class="result-time" v-if="status?.started_at">
            <span class="result-time__label">开始时间：</span>
            <span>{{ formatTime(status.started_at) }}</span>
          </div>
          <div class="result-time" v-if="status?.ended_at">
            <span class="result-time__label">结束时间：</span>
            <span>{{ formatTime(status.ended_at) }}</span>
          </div>
          <div class="result-time">
            <span class="result-time__label">耗时：</span>
            <span>{{ duration }}</span>
          </div>

          <el-divider />

          <div class="result-stats">
            <div
              v-for="item in stats"
              :key="item.label"
              class="stat-item"
            >
              <span class="stat-item__value" :style="{ color: item.color }">
                {{ item.value }}
              </span>
              <span class="stat-item__label">{{ item.label }}</span>
            </div>
          </div>
        </div>
      </template>
    </el-result>

    <template #footer>
      <el-button @click="dialogVisible = false">关闭</el-button>
      <el-button type="primary" @click="dialogVisible = false">确定</el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.result-extra {
  width: 100%;
}

.result-time {
  font-size: 13px;
  color: var(--el-text-color-regular);
  line-height: 1.8;
}

.result-time__label {
  color: var(--el-text-color-secondary);
}

.result-stats {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 16px;
  margin-top: 8px;
}

.stat-item {
  display: flex;
  flex-direction: column;
  align-items: center;
  padding: 12px 8px;
  background: var(--el-fill-color-light);
  border-radius: 8px;
}

.stat-item__value {
  font-size: 24px;
  font-weight: 600;
  line-height: 1.2;
}

.stat-item__label {
  font-size: 12px;
  color: var(--el-text-color-secondary);
  margin-top: 4px;
}
</style>
