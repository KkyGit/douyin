<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import { ElMessage } from 'element-plus'
import { Monitor, Promotion, Check, Close } from '@element-plus/icons-vue'

const props = defineProps<{
  modelValue: boolean
}>()
const emit = defineEmits<{
  'update:modelValue': [value: boolean]
}>()

const dialogVisible = computed({
  get: () => props.modelValue,
  set: (v) => emit('update:modelValue', v),
})

// 浏览器检测
const browserInfo = ref<{ name: string; supported: boolean; version: string }>({
  name: '',
  supported: false,
  version: '',
})

function detectBrowser() {
  const ua = navigator.userAgent
  if (ua.includes('Edg/')) {
    const match = ua.match(/Edg\/([\d.]+)/)
    browserInfo.value = {
      name: 'Microsoft Edge',
      supported: true,
      version: match ? match[1] : '',
    }
  } else if (ua.includes('Chrome/')) {
    const match = ua.match(/Chrome\/([\d.]+)/)
    browserInfo.value = {
      name: 'Google Chrome',
      supported: true,
      version: match ? match[1] : '',
    }
  } else if (ua.includes('Firefox/')) {
    browserInfo.value = { name: 'Mozilla Firefox', supported: false, version: '' }
  } else if (ua.includes('Safari/') && !ua.includes('Chrome')) {
    browserInfo.value = { name: 'Safari', supported: false, version: '' }
  } else {
    browserInfo.value = { name: '未知浏览器', supported: false, version: '' }
  }
}

onMounted(() => {
  detectBrowser()
})

function handleConfirm() {
  if (!browserInfo.value.supported) {
    ElMessage.warning('请切换到 Chrome 或 Edge 浏览器后再使用本应用')
    return
  }
  dialogVisible.value = false
}
</script>

<template>
  <el-dialog
    v-model="dialogVisible"
    title="🚀 启动前检查"
    width="560px"
    :close-on-click-modal="false"
    :close-on-press-escape="false"
    :show-close="false"
    align-center
  >
    <div class="startup-notice">
      <!-- 浏览器检测 -->
      <div class="check-section">
        <h4 class="section-title">
          <el-icon><Monitor /></el-icon>
          浏览器检查
        </h4>

        <div
          class="browser-status"
          :class="browserInfo.supported ? 'status-ok' : 'status-fail'"
        >
          <div class="status-icon">
            <el-icon v-if="browserInfo.supported" color="#67c23a" :size="24">
              <Check />
            </el-icon>
            <el-icon v-else color="#f56c6c" :size="24">
              <Close />
            </el-icon>
          </div>
          <div class="status-text">
            <div class="browser-name">
              {{ browserInfo.name }}
              <span v-if="browserInfo.version" class="browser-version">
                v{{ browserInfo.version }}
              </span>
            </div>
            <div class="status-desc">
              <template v-if="browserInfo.supported">
                浏览器兼容，可正常使用本应用
              </template>
              <template v-else>
                不兼容，请切换到 Chrome 或 Edge 浏览器
              </template>
            </div>
          </div>
        </div>

        <el-alert
          v-if="!browserInfo.supported"
          type="error"
          :closable="false"
          style="margin-top: 12px"
        >
          ⚠️ 本应用仅支持 <strong>Chrome</strong> 或 <strong>Edge</strong> 浏览器，
          其他浏览器可能导致坐标识别失败、点击偏移等问题。
        </el-alert>
      </div>

      <el-divider />

      <!-- Boss 登录提示 -->
      <div class="check-section">
        <h4 class="section-title">
          <el-icon><Promotion /></el-icon>
          Boss 直聘登录
        </h4>

        <div class="login-tip">
          <p class="tip-main">
            请确保已在当前浏览器中
            <strong>登录 Boss 直聘</strong>
          </p>
          <p class="tip-sub">
            打开以下链接并完成登录，保持页面停留在职位列表页：
          </p>
          <el-link
            href="https://www.zhipin.com/web/geek/jobs"
            target="_blank"
            type="primary"
            :underline="false"
          >
            https://www.zhipin.com/web/geek/jobs
          </el-link>

          <div class="login-checklist">
            <div class="checklist-item">
              <el-icon color="#67c23a"><Check /></el-icon>
              已登录账号（能看到个人头像）
            </div>
            <div class="checklist-item">
              <el-icon color="#67c23a"><Check /></el-icon>
              浏览器窗口已最大化
            </div>
            <div class="checklist-item">
              <el-icon color="#67c23a"><Check /></el-icon>
              职位列表正常显示
            </div>
          </div>
        </div>
      </div>

      <el-divider />

      <div class="notice-footer">
        <el-alert type="info" :closable="false">
          <template #title>
            💡 首次使用需校准 4 个坐标点（职位卡片×2、立即沟通、留在此页），
            校准后可复用。
          </template>
        </el-alert>
      </div>
    </div>

    <template #footer>
      <div class="dialog-footer">
        <el-button
          type="primary"
          size="large"
          :disabled="!browserInfo.supported"
          @click="handleConfirm"
        >
          我已登录，开始使用
        </el-button>
      </div>
    </template>
  </el-dialog>
</template>

<style scoped>
.startup-notice {
  padding: 0 4px;
}

.check-section {
  margin-bottom: 8px;
}

.section-title {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 0 0 16px;
  font-size: 15px;
  color: var(--el-text-color-primary);
}

.browser-status {
  display: flex;
  align-items: center;
  gap: 16px;
  padding: 16px 20px;
  border-radius: 8px;
  border: 1px solid var(--el-border-color-light);
}

.browser-status.status-ok {
  background: var(--el-color-success-light-9);
  border-color: var(--el-color-success-light-7);
}

.browser-status.status-fail {
  background: var(--el-color-danger-light-9);
  border-color: var(--el-color-danger-light-7);
}

.status-icon {
  flex-shrink: 0;
}

.status-text {
  flex: 1;
}

.browser-name {
  font-size: 16px;
  font-weight: 600;
  color: var(--el-text-color-primary);
}

.browser-version {
  margin-left: 8px;
  font-size: 12px;
  font-weight: 400;
  color: var(--el-text-color-secondary);
}

.status-desc {
  margin-top: 4px;
  font-size: 13px;
  color: var(--el-text-color-regular);
}

.login-tip {
  padding: 4px 0;
}

.tip-main {
  margin: 0 0 8px;
  font-size: 15px;
  color: var(--el-text-color-primary);
}

.tip-main strong {
  color: var(--el-color-primary);
}

.tip-sub {
  margin: 0 0 8px;
  font-size: 13px;
  color: var(--el-text-color-secondary);
}

.login-checklist {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin-top: 16px;
  padding: 12px 16px;
  background: var(--el-fill-color-light);
  border-radius: 6px;
}

.checklist-item {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  color: var(--el-text-color-regular);
}

.notice-footer {
  margin-top: 8px;
}

.dialog-footer {
  display: flex;
  justify-content: center;
}
</style>
