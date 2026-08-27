<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { Refresh, Aim } from '@element-plus/icons-vue'
import { api } from '@/api/index'
import ModelConfig from '@/components/ModelConfig.vue'
import OnboardingGuide from '@/components/OnboardingGuide.vue'
import { getCalibrateStatus, type CalibrateStatus } from '@/api/calibrate'

const health = ref<{ status?: string; version?: string } | null>(null)
const healthError = ref<string | null>(null)
const healthLoading = ref(false)

const apiBase = import.meta.env.VITE_API_BASE || ''
const isDev = import.meta.env.DEV

// 校准状态
const calibrateStatus = ref<CalibrateStatus | null>(null)
const showGuide = ref(false)

async function loadHealth() {
  healthLoading.value = true
  healthError.value = null
  try {
    health.value = await api.get<{ status: string; version: string }>('/health')
  } catch (e) {
    healthError.value = (e as Error)?.message || '健康检查失败'
    health.value = null
  } finally {
    healthLoading.value = false
  }
}

async function loadCalibrateStatus() {
  try {
    calibrateStatus.value = await getCalibrateStatus()
  } catch {
    calibrateStatus.value = null
  }
}

function openGuide() {
  showGuide.value = true
}

onMounted(() => {
  loadHealth()
  loadCalibrateStatus()
})
</script>

<template>
  <div class="view-settings">
    <!-- 系统信息 -->
    <el-card shadow="never" class="block-card">
      <template #header>
        <div class="card-header">
          <span class="card-title">系统信息</span>
          <el-button text :icon="Refresh" :loading="healthLoading" @click="loadHealth">
            刷新
          </el-button>
        </div>
      </template>
      <el-descriptions :column="2" border>
        <el-descriptions-item label="服务状态">
          <el-tag v-if="health?.status === 'ok'" type="success" size="small">运行中</el-tag>
          <el-tag v-else-if="healthError" type="danger" size="small">异常</el-tag>
          <el-tag v-else type="info" size="small">检测中</el-tag>
        </el-descriptions-item>
        <el-descriptions-item label="版本">
          v{{ health?.version ?? '-' }}
        </el-descriptions-item>
        <el-descriptions-item label="后端地址">
          {{ apiBase || '(未配置)' }}
        </el-descriptions-item>
        <el-descriptions-item label="运行环境">
          {{ isDev ? '开发模式' : '生产模式' }}
        </el-descriptions-item>
      </el-descriptions>
      <el-alert
        v-if="healthError"
        type="error"
        :title="healthError"
        show-icon
        :closable="false"
        class="health-error"
      />
    </el-card>

    <!-- 按钮坐标校准 -->
    <el-card shadow="never" class="block-card">
      <template #header>
        <div class="card-header">
          <span class="card-title">按钮坐标校准</span>
          <el-button type="primary" :icon="Aim" @click="openGuide">
            {{ calibrateStatus?.calibrated ? '重新校准' : '开始校准' }}
          </el-button>
        </div>
      </template>
      <el-alert
        v-if="calibrateStatus?.calibrated"
        type="success"
        :closable="false"
        style="margin-bottom: 12px"
      >
        已校准（{{ calibrateStatus.config?.calibrated_at || '未知时间' }}）
      </el-alert>
      <el-alert
        v-else
        type="warning"
        :closable="false"
        style="margin-bottom: 12px"
      >
        未校准。投递前需要先校准按钮坐标，否则会降级使用 OCR/VLM 定位（速度慢）。
      </el-alert>
      <el-descriptions v-if="calibrateStatus?.calibrated" :column="1" border size="small">
        <el-descriptions-item label="职位卡片起点">
          ({{ calibrateStatus.config?.card_start?.[0] }}, {{ calibrateStatus.config?.card_start?.[1] }})
        </el-descriptions-item>
        <el-descriptions-item label="立即沟通按钮">
          ({{ calibrateStatus.config?.communicate_btn?.[0] }}, {{ calibrateStatus.config?.communicate_btn?.[1] }})
        </el-descriptions-item>
        <el-descriptions-item label="留在此页按钮">
          ({{ calibrateStatus.config?.stay_btn?.[0] }}, {{ calibrateStatus.config?.stay_btn?.[1] }})
        </el-descriptions-item>
      </el-descriptions>
    </el-card>

    <!-- VLM 模型配置 -->
    <ModelConfig />

    <!-- 使用说明 -->
    <el-card shadow="never" class="block-card">
      <template #header>
        <span class="card-title">使用说明</span>
      </template>
      <el-collapse>
        <el-collapse-item title="Ollama 本地模式（推荐）" name="ollama">
          <ol class="doc-list">
            <li>安装 Ollama：<code>https://ollama.com</code></li>
            <li>拉取视觉模型：<code>ollama pull qwen3-vl:4b</code></li>
            <li>启动服务：<code>ollama serve</code>（默认端口 11434）</li>
            <li>在本页填入模型名 → 保存配置 → 测试连接</li>
          </ol>
        </el-collapse-item>
        <el-collapse-item title="远程 API 模式" name="remote">
          <ol class="doc-list">
            <li>准备 OpenAI 兼容 API 的地址与 Key</li>
            <li>填入 API 地址（如 <code>https://api.openai.com/v1</code>）、Key、模型名</li>
            <li>保存后点「测试连接」验证鉴权</li>
          </ol>
        </el-collapse-item>
        <el-collapse-item title="禁用模式" name="disabled">
          <p class="doc-text">
            不调用任何模型，使用纯模板匹配识别职位卡片，准确率较低。仅作为 VLM 不可用时的降级方案。
          </p>
        </el-collapse-item>
      </el-collapse>
    </el-card>

    <!-- 校准引导弹窗 -->
    <OnboardingGuide v-model="showGuide" @done="loadCalibrateStatus" />
  </div>
</template>

<style scoped>
.view-settings {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.block-card {
  width: 100%;
}

.card-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.card-title {
  font-weight: 600;
  font-size: 15px;
}

.health-error {
  margin-top: 12px;
}

.doc-list {
  margin: 0;
  padding-left: 20px;
  color: #606266;
  font-size: 13px;
  line-height: 1.9;
}

.doc-list code {
  background-color: #f0f2f5;
  border-radius: 3px;
  padding: 1px 6px;
  font-size: 12px;
  color: #d63384;
}

.doc-text {
  margin: 0;
  color: #606266;
  font-size: 13px;
  line-height: 1.7;
}
</style>
