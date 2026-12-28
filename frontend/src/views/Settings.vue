<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { Refresh } from '@element-plus/icons-vue'
import { api } from '@/api/index'
import ModelConfig from '@/components/ModelConfig.vue'

interface HealthInfo {
  status?: string
  version?: string
  service?: string
}

const health = ref<HealthInfo | null>(null)
const healthError = ref<string | null>(null)
const healthLoading = ref(false)

const apiBase = import.meta.env.VITE_API_BASE || ''
const isDev = import.meta.env.DEV

async function loadHealth() {
  healthLoading.value = true
  healthError.value = null
  try {
    health.value = await api.get<HealthInfo>('/health')
  } catch (e) {
    healthError.value = (e as Error)?.message || '健康检查失败'
    health.value = null
  } finally {
    healthLoading.value = false
  }
}

onMounted(() => {
  loadHealth()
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
        <el-descriptions-item label="服务类型">
          {{ health?.service ?? '-' }}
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

    <!-- VLM / OCR 模型配置 -->
    <ModelConfig />

    <!-- 使用说明 -->
    <el-card shadow="never" class="block-card">
      <template #header>
        <span class="card-title">使用说明（抖音 VLM / OCR 识别）</span>
      </template>
      <el-collapse>
        <el-collapse-item title="VLM 视觉识别（推荐）" name="vlm">
          <ol class="doc-list">
            <li>任务通过 VLM 识别评论区头像、昵称、私信按钮与发送结果，是主要识别手段</li>
            <li>安装 Ollama：<code>https://ollama.com</code></li>
            <li>拉取视觉模型：<code>ollama pull qwen3-vl:4b</code></li>
            <li>启动服务：<code>ollama serve</code>（默认端口 11434）</li>
            <li>在上方填入模型名 → 保存配置 → 测试连接后即可使用</li>
          </ol>
        </el-collapse-item>
        <el-collapse-item title="OCR 辅助识别" name="ocr">
          <ol class="doc-list">
            <li>OCR 作为辅助手段，用于识别评论昵称与按钮文字，辅助 VLM 定位</li>
            <li>可选 Ollama 视觉模型、OpenAI 兼容 API 或本地 tesseract 三种模式</li>
            <li>在上方 ModelConfig 中切换 OCR 模式并测试连接</li>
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
            不调用任何模型，使用纯模板匹配识别头像与按钮，准确率较低。仅作为 VLM 不可用时的降级方案。
          </p>
        </el-collapse-item>
      </el-collapse>
    </el-card>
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
