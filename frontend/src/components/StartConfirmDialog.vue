<script setup lang="ts">
import { computed } from 'vue'

const props = defineProps<{
  modelValue: boolean
}>()

const emit = defineEmits<{
  'update:modelValue': [value: boolean]
  'confirm': []
  'cancel': []
}>()

const dialogVisible = computed({
  get: () => props.modelValue,
  set: (val) => emit('update:modelValue', val),
})

function handleConfirm() {
  emit('confirm')
  emit('update:modelValue', false)
}

function handleCancel() {
  emit('cancel')
  emit('update:modelValue', false)
}
</script>

<template>
  <el-dialog
    v-model="dialogVisible"
    title="🚀 启动抖音评论私信前确认"
    width="560px"
    :close-on-click-modal="false"
    align-center
  >
    <el-alert type="warning" :closable="false" show-icon style="margin-bottom: 16px">
      <template #title>
        请确保抖音已登录，否则私信会失败
      </template>
    </el-alert>

    <div class="check-list">
      <h4>📋 启动前检查清单</h4>
      <ol class="check-items">
        <li><strong>打开抖音电脑版客户端并登录</strong></li>
        <li><strong>停在视频流界面，评论可打开</strong>（视频右侧可见评论图标）</li>
        <li><strong>抖音窗口保持可见</strong>，不要最小化</li>
        <li><strong>运行中请勿切换窗口或操作鼠标</strong>，以免点击错位</li>
      </ol>
    </div>

    <el-divider />

    <div class="tips">
      <p>💡 <strong>提示：</strong></p>
      <ul>
        <li>流程：打开评论区 → 逐个点头像进主页 → 点私信 → 发送内容 → 返回继续</li>
        <li>已私信过的用户会自动去重跳过，每日上限到达后自动停止</li>
        <li>过程中可在控制台查看状态并停止；后台会自动前置抖音窗口</li>
      </ul>
    </div>

    <template #footer>
      <el-button @click="handleCancel">取消</el-button>
      <el-button type="primary" size="large" @click="handleConfirm">
        🚀 我已准备就绪，开始私信
      </el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.check-list h4 {
  margin: 0 0 12px;
  font-size: 15px;
  color: var(--el-text-color-primary);
}

.check-items {
  margin: 0;
  padding-left: 20px;
  line-height: 2;
  font-size: 14px;
  color: var(--el-text-color-regular);
}

.check-items li {
  margin-bottom: 8px;
}

.tips {
  background: var(--el-fill-color-light);
  border-radius: 8px;
  padding: 12px 16px;
}

.tips ul {
  margin: 4px 0 0;
  padding-left: 20px;
  line-height: 1.8;
  font-size: 13px;
  color: var(--el-text-color-secondary);
}
</style>
