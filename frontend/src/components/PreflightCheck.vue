<script setup lang="ts">
import { ref, watch } from 'vue'
import { Refresh, Link, View } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import { openBoss, runPreflight } from '@/api/preflight'
import type { PreflightResult } from '@/api/types'
import { formatTime } from '@/utils/format'

const emit = defineEmits<{
  (e: 'passed-change', passed: boolean): void
}>()

const loading = ref(false)
const openingBoss = ref(false)
const result = ref<PreflightResult | null>(null)

type BoolTagType = 'success' | 'info'
type TriTagType = 'success' | 'info' | 'warning'

function boolTag(val: boolean): { type: BoolTagType; text: string } {
  return val ? { type: 'success', text: '是' } : { type: 'info', text: '否' }
}

function triStateTag(val: boolean | null): { type: TriTagType; text: string } {
  if (val === null) return { type: 'warning', text: '未检测（VLM 禁用）' }
  return val ? { type: 'success', text: '是' } : { type: 'info', text: '否' }
}

async function handleRunPreflight() {
  loading.value = true
  try {
    result.value = await runPreflight()
  } catch (e) {
    ElMessage.error((e as Error)?.message || '前置检测失败')
  } finally {
    loading.value = false
  }
}

async function handleOpenBoss() {
  openingBoss.value = true
  try {
    await openBoss()
    ElMessage.success('已发送打开 Boss 直聘指令')
  } catch (e) {
    ElMessage.error((e as Error)?.message || '打开 Boss 直聘失败')
  } finally {
    openingBoss.value = false
  }
}

function formatCheckedAt(s: string): string {
  return formatTime(s)
}

watch(
  () => result.value?.passed,
  (passed) => {
    if (passed !== undefined && passed !== null) {
      emit('passed-change', passed)
    }
  },
)
</script>

<template>
  <el-card v-loading="loading" class="preflight-check" shadow="hover">
    <template #header>
      <div class="preflight-check__header">
        <span class="preflight-check__title">前置检测</span>
        <div class="preflight-check__actions">
          <el-button :icon="Refresh" size="small" @click="handleRunPreflight">刷新</el-button>
          <el-button
            :icon="Link"
            size="small"
            type="primary"
            :loading="openingBoss"
            @click="handleOpenBoss"
          >
            打开 Boss 直聘
          </el-button>
          <el-button :icon="View" size="small" type="primary" @click="handleRunPreflight">
            立即检测
          </el-button>
        </div>
      </div>
    </template>

    <div v-if="!result" class="preflight-check__empty">
      <el-empty description="尚未执行前置检测，点击「立即检测」开始" :image-size="80" />
    </div>

    <div v-else class="preflight-check__body">
      <el-alert
        :type="result.passed ? 'success' : 'error'"
        :closable="false"
        show-icon
        class="preflight-check__status"
      >
        <template #title>
          {{ result.passed ? '✅ 前置检测通过，可以启动投递' : '❌ 前置检测未通过' }}
        </template>
      </el-alert>

      <el-descriptions :column="2" border class="preflight-check__desc">
        <el-descriptions-item label="浏览器运行">
          <el-tag :type="boolTag(result.browser_running).type" size="small">
            {{ boolTag(result.browser_running).text }}
          </el-tag>
        </el-descriptions-item>
        <el-descriptions-item label="Boss 页面">
          <el-tag :type="boolTag(result.on_boss_page).type" size="small">
            {{ boolTag(result.on_boss_page).text }}
          </el-tag>
        </el-descriptions-item>
        <el-descriptions-item label="已登录">
          <el-tag :type="triStateTag(result.logged_in).type" size="small">
            {{ triStateTag(result.logged_in).text }}
          </el-tag>
        </el-descriptions-item>
        <el-descriptions-item label="简历已上传">
          <el-tag :type="triStateTag(result.resume_uploaded).type" size="small">
            {{ triStateTag(result.resume_uploaded).text }}
          </el-tag>
        </el-descriptions-item>
        <el-descriptions-item label="简历完整度">
          {{ result.resume_completeness || '—' }}
        </el-descriptions-item>
        <el-descriptions-item label="投递方向">
          <el-tag :type="triStateTag(result.has_direction).type" size="small">
            {{ triStateTag(result.has_direction).text }}
          </el-tag>
        </el-descriptions-item>
        <el-descriptions-item label="VLM 模式">
          {{ result.vlm_mode }}
        </el-descriptions-item>
        <el-descriptions-item label="检测时间">
          {{ formatCheckedAt(result.checked_at) }}
        </el-descriptions-item>
      </el-descriptions>

      <div v-if="result.errors.length" class="preflight-check__list">
        <el-alert
          v-for="(err, idx) in result.errors"
          :key="'err-' + idx"
          type="error"
          :closable="false"
          show-icon
          :title="err"
          class="preflight-check__alert"
        />
      </div>

      <div v-if="result.warnings.length" class="preflight-check__list">
        <el-alert
          v-for="(warn, idx) in result.warnings"
          :key="'warn-' + idx"
          type="warning"
          :closable="false"
          show-icon
          :title="warn"
          class="preflight-check__alert"
        />
      </div>

      <div v-if="result.screenshot_path" class="preflight-check__screenshot">
        <span class="preflight-check__screenshot-label">截图路径：</span>
        <el-link type="primary" :underline="false" :title="result.screenshot_path">
          {{ result.screenshot_path }}
        </el-link>
      </div>
    </div>
  </el-card>
</template>

<style scoped>
.preflight-check__header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}
.preflight-check__title {
  font-size: 16px;
  font-weight: 600;
  color: #303133;
}
.preflight-check__actions {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}
.preflight-check__empty {
  padding: 8px 0;
}
.preflight-check__body {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.preflight-check__status {
  margin-bottom: 4px;
}
.preflight-check__desc {
  margin-top: 4px;
}
.preflight-check__list {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.preflight-check__alert {
  margin: 0;
}
.preflight-check__screenshot {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  color: #606266;
  word-break: break-all;
}
.preflight-check__screenshot-label {
  color: #909399;
  flex-shrink: 0;
}
</style>
