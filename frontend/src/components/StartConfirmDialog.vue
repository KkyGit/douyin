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
    title="🚀 启动投递前确认"
    width="560px"
    :close-on-click-modal="false"
    align-center
  >
    <el-alert type="warning" :closable="false" show-icon style="margin-bottom: 16px">
      <template #title>
        请确保已完成以下准备，否则投递会失败
      </template>
    </el-alert>

    <div class="check-list">
      <h4>📋 启动前检查清单</h4>
      <ol class="check-items">
        <li>
          <strong>打开 Boss 直聘网页版并登录</strong>
          <div class="check-link">
            <el-link
              href="https://www.zhipin.com/web/geek/jobs"
              target="_blank"
              type="primary"
              :underline="false"
            >
              https://www.zhipin.com/web/geek/jobs
            </el-link>
          </div>
        </li>
        <li><strong>导航到职位列表页</strong>（上方链接已指向职位页）</li>
        <li><strong>浏览器窗口最大化</strong>，职位列表正常显示</li>
        <li><strong>已完成按钮坐标校准</strong>（首次使用需校准，设置页可重新校准）</li>
      </ol>
    </div>

    <el-divider />

    <div class="tips">
      <p>💡 <strong>提示：</strong></p>
      <ul>
        <li>投递过程中请勿移动鼠标或切换浏览器窗口</li>
        <li>如遇 Boss 弹窗，系统会自动处理「留在此页」</li>
        <li>可在监控页随时停止任务</li>
      </ul>
    </div>

    <template #footer>
      <el-button @click="handleCancel">取消</el-button>
      <el-button type="primary" size="large" @click="handleConfirm">
        🚀 我已准备就绪，开始投递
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

.check-link {
  margin-top: 4px;
  padding-left: 4px;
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
