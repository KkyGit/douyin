<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { Refresh, Connection, Check, Close } from '@element-plus/icons-vue'
import { getVlmConfig, saveVlmConfig, testModel, getOcrConfig, saveOcrConfig, testOcr } from '@/api/model'
import type { VlmConfig, VlmMode, OcrConfig, OcrMode, ModelTestResult } from '@/api/types'

const config = ref<VlmConfig | null>(null)
const loading = ref(false)
const saving = ref(false)
const testing = ref(false)
const testResult = ref<ModelTestResult | null>(null)

const modeOptions: { label: string; value: VlmMode; desc: string }[] = [
  { label: 'Ollama 本地', value: 'ollama', desc: '本地部署，完全离线，推荐' },
  { label: '远程 API', value: 'remote', desc: 'OpenAI 兼容格式（OpenAI / DashScope / 自建中转）' },
  { label: '禁用', value: 'disabled', desc: '不使用视觉识别，降级为纯模板匹配' },
]

const isOllama = computed(() => config.value?.mode === 'ollama')
const isRemote = computed(() => config.value?.mode === 'remote')
const isDisabled = computed(() => config.value?.mode === 'disabled')

async function load() {
  loading.value = true
  try {
    config.value = await getVlmConfig()
    testResult.value = null
  } catch (e) {
    ElMessage.error((e as Error)?.message || '加载模型配置失败')
  } finally {
    loading.value = false
  }
}

async function handleSave() {
  if (!config.value) return
  saving.value = true
  try {
    await saveVlmConfig(config.value)
    ElMessage.success('模型配置已保存')
  } catch (e) {
    ElMessage.error((e as Error)?.message || '保存失败')
  } finally {
    saving.value = false
  }
}

async function handleTest() {
  testing.value = true
  testResult.value = null
  try {
    // 测试当前表单配置（未保存也即时生效，便于快速试错）
    testResult.value = await testModel(config.value ?? undefined)
    if (testResult.value.success) {
      ElMessage.success('连接测试成功')
    } else {
      ElMessage.warning('连接测试失败，详见结果')
    }
  } catch (e) {
    ElMessage.error((e as Error)?.message || '测试请求失败')
  } finally {
    testing.value = false
  }
}

function handleModeChange() {
  // 切换模式时清空测试结果
  testResult.value = null
}

// ----------------- OCR 配置 -----------------

const ocrConfig = ref<OcrConfig | null>(null)
const ocrLoading = ref(false)
const ocrSaving = ref(false)
const ocrTesting = ref(false)
const ocrTestResult = ref<ModelTestResult | null>(null)

const ocrModeOptions: { label: string; value: OcrMode; desc: string }[] = [
  { label: '禁用', value: 'disabled', desc: '不使用 OCR，按钮定位仅靠 VLM（坐标可能不准）' },
  { label: 'Ollama 本地', value: 'ollama', desc: '用 ollama 上的 VLM 模型做 OCR，可配更强的模型（如 qwen2.5-vl:7b）' },
  { label: '远程 API', value: 'remote', desc: 'OpenAI 兼容格式（GPT-4o / qwen-vl-max 等），坐标精度最高' },
  { label: '本地 Tesseract', value: 'local', desc: '纯 OCR，无需模型，需安装 tesseract.exe + 中文语言包' },
]

const ocrIsOllama = computed(() => ocrConfig.value?.mode === 'ollama')
const ocrIsLocal = computed(() => ocrConfig.value?.mode === 'local')
const ocrIsRemote = computed(() => ocrConfig.value?.mode === 'remote')
const ocrIsDisabled = computed(() => ocrConfig.value?.mode === 'disabled')

async function loadOcr() {
  ocrLoading.value = true
  try {
    ocrConfig.value = await getOcrConfig()
    ocrTestResult.value = null
  } catch (e) {
    ElMessage.error((e as Error)?.message || '加载 OCR 配置失败')
  } finally {
    ocrLoading.value = false
  }
}

async function handleOcrSave() {
  if (!ocrConfig.value) return
  ocrSaving.value = true
  try {
    await saveOcrConfig(ocrConfig.value)
    ElMessage.success('OCR 配置已保存')
  } catch (e) {
    ElMessage.error((e as Error)?.message || 'OCR 保存失败')
  } finally {
    ocrSaving.value = false
  }
}

async function handleOcrTest() {
  ocrTesting.value = true
  ocrTestResult.value = null
  try {
    ocrTestResult.value = await testOcr(ocrConfig.value ?? undefined)
    if (ocrTestResult.value.success) {
      ElMessage.success('OCR 连接测试成功')
    } else {
      ElMessage.warning('OCR 连接测试失败，详见结果')
    }
  } catch (e) {
    ElMessage.error((e as Error)?.message || 'OCR 测试请求失败')
  } finally {
    ocrTesting.value = false
  }
}

function handleOcrModeChange() {
  ocrTestResult.value = null
}

// 点击模型名直接填入对应输入框
function selectModel(model: string) {
  if (config.value) {
    config.value.ollama_model = model
    ElMessage.success(`已选择 VLM 模型: ${model}`)
  }
}

function selectOcrModel(model: string) {
  if (ocrConfig.value) {
    ocrConfig.value.ollama_model = model
    ElMessage.success(`已选择 OCR 模型: ${model}`)
  }
}

onMounted(() => {
  load()
  loadOcr()
})
</script>

<template>
  <el-card shadow="never" class="model-config" v-loading="loading">
    <template #header>
      <div class="card-header">
        <span class="card-title">VLM 视觉识别配置</span>
        <el-button text :icon="Refresh" :loading="loading" @click="load">重新加载</el-button>
      </div>
    </template>

    <div v-if="config" class="config-body">
      <!-- 模式选择 -->
      <el-form label-width="120px" label-position="right">
        <el-form-item label="识别模式">
          <el-radio-group v-model="config.mode" @change="handleModeChange">
            <el-radio-button
              v-for="o in modeOptions"
              :key="o.value"
              :value="o.value"
            >
              {{ o.label }}
            </el-radio-button>
          </el-radio-group>
          <div class="mode-desc">
            {{ modeOptions.find((o) => o.value === config?.mode)?.desc }}
          </div>
        </el-form-item>

        <!-- Ollama 配置 -->
        <template v-if="isOllama">
          <el-form-item label="Ollama 地址">
            <el-input
              v-model="config.ollama_url"
              placeholder="http://localhost:11434"
              style="max-width: 360px"
            />
          </el-form-item>
          <el-form-item label="模型名称">
            <el-input
              v-model="config.ollama_model"
              placeholder="如 qwen3-vl:4b"
              style="max-width: 360px"
            />
            <div class="field-hint">
              可从下方「测试连接」结果中复制已安装模型名
            </div>
          </el-form-item>
        </template>

        <!-- Remote 配置 -->
        <template v-if="isRemote">
          <el-form-item label="API 地址">
            <el-input
              v-model="config.remote_url"
              placeholder="https://api.openai.com/v1"
              style="max-width: 360px"
            />
          </el-form-item>
          <el-form-item label="API Key">
            <el-input
              v-model="config.remote_api_key"
              type="password"
              show-password
              placeholder="sk-..."
              style="max-width: 360px"
            />
          </el-form-item>
          <el-form-item label="模型名称">
            <el-input
              v-model="config.remote_model"
              placeholder="gpt-4o"
              style="max-width: 360px"
            />
          </el-form-item>
        </template>

        <!-- 通用参数 -->
        <template v-if="!isDisabled">
          <el-divider content-position="left">通用参数</el-divider>
          <el-form-item label="请求超时">
            <el-input-number v-model="config.timeout" :min="5" :max="120" :step="5" />
            <span class="field-suffix">秒</span>
          </el-form-item>
          <el-form-item label="失败重试">
            <el-input-number v-model="config.max_retries" :min="0" :max="5" :step="1" />
            <span class="field-suffix">次</span>
          </el-form-item>
        </template>

        <!-- 禁用提示 -->
        <el-alert
          v-if="isDisabled"
          type="info"
          :closable="false"
          show-icon
          title="视觉识别已禁用"
          description="将使用纯模板匹配识别评论头像与按钮，准确率较低。建议启用 Ollama 本地模式。"
        />
      </el-form>

      <!-- 操作按钮 -->
      <div class="actions">
        <el-button type="primary" :loading="saving" @click="handleSave">保存配置</el-button>
        <el-button
          :icon="Connection"
          :loading="testing"
          :disabled="isDisabled"
          @click="handleTest"
        >
          测试连接
        </el-button>
      </div>

      <!-- 测试结果 -->
      <div v-if="testResult" class="test-result">
        <el-divider content-position="left">测试结果</el-divider>
        <el-alert
          :type="testResult.success ? 'success' : 'error'"
          :closable="false"
          show-icon
          :title="testResult.success ? '连接成功' : '连接失败'"
        >
          <template v-if="testResult.error || testResult.message" #default>
            {{ testResult.error || testResult.message }}
          </template>
        </el-alert>

        <div v-if="testResult.models && testResult.models.length" class="models-block">
          <div class="models-title">已安装模型（{{ testResult.models.length }}）· 点击选择</div>
          <div class="models-list">
            <el-tag
              v-for="m in testResult.models"
              :key="m"
              :type="m === config.ollama_model ? 'success' : 'info'"
              size="small"
              class="model-tag clickable-tag"
              @click="selectModel(m)"
            >
              {{ m }}
              <el-icon v-if="m === config.ollama_model" class="model-check"><Check /></el-icon>
            </el-tag>
          </div>
          <div v-if="config.mode === 'ollama'" class="models-hint">
            <span v-if="testResult.configured_model_installed === true" class="hint-ok">
              <el-icon><Check /></el-icon> 当前配置模型已安装
            </span>
            <span v-else-if="testResult.configured_model_installed === false" class="hint-warn">
              <el-icon><Close /></el-icon>
              当前配置的模型「{{ config.ollama_model }}」未安装，请改为上方已安装的模型名后保存
            </span>
          </div>
        </div>
      </div>
    </div>
  </el-card>

  <!-- ============ OCR 配置卡片 ============ -->
  <el-card shadow="never" class="model-config" v-loading="ocrLoading" style="margin-top: 16px">
    <template #header>
      <div class="card-header">
        <span class="card-title">OCR 文字识别配置</span>
        <el-button text :icon="Refresh" :loading="ocrLoading" @click="loadOcr">重新加载</el-button>
      </div>
    </template>

    <div v-if="ocrConfig" class="config-body">
      <el-alert
        type="info"
        :closable="false"
        show-icon
        style="margin-bottom: 12px"
        title="OCR 用于辅助识别昵称与按钮坐标"
        description="VLM(qwen3-vl:4b) 语义理解正确但像素坐标不准，OCR 可辅助识别评论昵称与「私信」「发消息」等按钮文字，提升点击命中率。"
      />

      <el-form label-width="120px" label-position="right">
        <!-- 模式选择 -->
        <el-form-item label="OCR 模式">
          <el-radio-group v-model="ocrConfig.mode" @change="handleOcrModeChange">
            <el-radio-button
              v-for="o in ocrModeOptions"
              :key="o.value"
              :value="o.value"
            >
              {{ o.label }}
            </el-radio-button>
          </el-radio-group>
          <div class="mode-desc">
            {{ ocrModeOptions.find((o) => o.value === ocrConfig?.mode)?.desc }}
          </div>
        </el-form-item>

        <!-- Ollama 配置 -->
        <template v-if="ocrIsOllama">
          <el-form-item label="Ollama 地址">
            <el-input
              v-model="ocrConfig.ollama_url"
              placeholder="http://localhost:11434"
              style="max-width: 360px"
            />
          </el-form-item>
          <el-form-item label="模型名称">
            <el-input
              v-model="ocrConfig.ollama_model"
              placeholder="如 qwen2.5-vl:7b（建议用比 VLM 更强的模型）"
              style="max-width: 360px"
            />
            <div class="field-hint">
              可填与 VLM 相同的模型，或更强的模型（坐标识别更准）
            </div>
          </el-form-item>
        </template>

        <!-- 本地 Tesseract 配置 -->
        <template v-if="ocrIsLocal">
          <el-form-item label="Tesseract 路径">
            <el-input
              v-model="ocrConfig.tesseract_cmd"
              placeholder="留空则用 PATH 查找，如 C:\Program Files\Tesseract-OCR\tesseract.exe"
              style="max-width: 420px"
            />
          </el-form-item>
          <el-form-item label="识别语言">
            <el-input
              v-model="ocrConfig.tesseract_lang"
              placeholder="chi_sim+eng"
              style="max-width: 200px"
            />
            <div class="field-hint">chi_sim 为简体中文，+eng 加英文</div>
          </el-form-item>
        </template>

        <!-- 远程 OCR 配置（OpenAI 兼容） -->
        <template v-if="ocrIsRemote">
          <el-form-item label="API 地址">
            <el-input
              v-model="ocrConfig.remote_url"
              placeholder="https://api.openai.com/v1"
              style="max-width: 420px"
            />
          </el-form-item>
          <el-form-item label="API Key">
            <el-input
              v-model="ocrConfig.remote_api_key"
              type="password"
              show-password
              placeholder="sk-..."
              style="max-width: 360px"
            />
          </el-form-item>
          <el-form-item label="模型名称">
            <el-input
              v-model="ocrConfig.remote_model"
              placeholder="如 gpt-4o、qwen-vl-max"
              style="max-width: 360px"
            />
            <div class="field-hint">
              OpenAI 兼容格式，与 VLM 远程模式配置方式一致
            </div>
          </el-form-item>
        </template>

        <!-- 通用参数 -->
        <template v-if="!ocrIsDisabled">
          <el-divider content-position="left">通用参数</el-divider>
          <el-form-item label="请求超时">
            <el-input-number v-model="ocrConfig.timeout" :min="5" :max="120" :step="5" />
            <span class="field-suffix">秒</span>
          </el-form-item>
        </template>

        <!-- 禁用提示 -->
        <el-alert
          v-if="ocrIsDisabled"
          type="warning"
          :closable="false"
          show-icon
          title="OCR 已禁用"
          description="按钮定位将仅依赖 VLM 坐标（qwen3-vl:4b 坐标不准，可能点不到按钮）。建议启用本地 Tesseract 或远程 OCR。"
        />
      </el-form>

      <!-- 操作按钮 -->
      <div class="actions">
        <el-button type="primary" :loading="ocrSaving" @click="handleOcrSave">保存配置</el-button>
        <el-button
          :icon="Connection"
          :loading="ocrTesting"
          :disabled="ocrIsDisabled"
          @click="handleOcrTest"
        >
          测试连接
        </el-button>
      </div>

      <!-- 测试结果 -->
      <div v-if="ocrTestResult" class="test-result">
        <el-divider content-position="left">测试结果</el-divider>
        <el-alert
          :type="ocrTestResult.success ? 'success' : 'error'"
          :closable="false"
          show-icon
          :title="ocrTestResult.success ? '连接成功' : '连接失败'"
        >
          <template v-if="ocrTestResult.error || ocrTestResult.message" #default>
            {{ ocrTestResult.error || ocrTestResult.message }}
          </template>
        </el-alert>

        <div v-if="ocrTestResult.models && ocrTestResult.models.length" class="models-block">
          <div class="models-title">已安装模型（{{ ocrTestResult.models.length }}）· 点击选择</div>
          <div class="models-list">
            <el-tag
              v-for="m in ocrTestResult.models"
              :key="m"
              :type="m === ocrConfig?.ollama_model ? 'success' : 'info'"
              size="small"
              class="model-tag clickable-tag"
              @click="selectOcrModel(m)"
            >
              {{ m }}
              <el-icon v-if="m === ocrConfig?.ollama_model" class="model-check"><Check /></el-icon>
            </el-tag>
          </div>
          <div v-if="ocrConfig?.mode === 'ollama'" class="models-hint">
            <span v-if="ocrTestResult.configured_model_installed === true" class="hint-ok">
              <el-icon><Check /></el-icon> 当前配置模型已安装
            </span>
            <span v-else-if="ocrTestResult.configured_model_installed === false" class="hint-warn">
              <el-icon><Close /></el-icon>
              当前配置的模型「{{ ocrConfig?.ollama_model || '未填写' }}」未安装，请点击上方模型名选择
            </span>
          </div>
        </div>
      </div>
    </div>
  </el-card>
</template>

<style scoped>
.model-config {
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

.config-body {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.mode-desc {
  font-size: 12px;
  color: #909399;
  margin-top: 4px;
  line-height: 1.4;
}

.field-hint {
  font-size: 12px;
  color: #909399;
  margin-top: 4px;
}

.field-suffix {
  margin-left: 8px;
  font-size: 13px;
  color: #909399;
}

.actions {
  display: flex;
  gap: 12px;
  margin-top: 8px;
  padding-left: 120px;
}

.test-result {
  margin-top: 8px;
}

.models-block {
  margin-top: 12px;
  background-color: #f5f7fa;
  border-radius: 6px;
  padding: 12px 16px;
}

.models-title {
  font-size: 13px;
  font-weight: 600;
  color: #303133;
  margin-bottom: 8px;
}

.models-list {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.model-tag {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.clickable-tag {
  cursor: pointer;
  transition: transform 0.1s;
}

.clickable-tag:hover {
  transform: scale(1.05);
}

.model-check {
  font-size: 12px;
}

.models-hint {
  margin-top: 10px;
  font-size: 13px;
}

.hint-ok {
  color: #67c23a;
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.hint-warn {
  color: #e6a23c;
  display: inline-flex;
  align-items: center;
  gap: 4px;
}
</style>
