<script setup lang="ts">
import { ref, computed } from 'vue'
import { ElMessage } from 'element-plus'
import { Loading } from '@element-plus/icons-vue'
import { recordAllClicks, type RecordAllResult } from '@/api/calibrate'

const props = defineProps<{
  modelValue: boolean
}>()
const emit = defineEmits<{
  'update:modelValue': [value: boolean]
  'done': []
}>()

const dialogVisible = computed({
  get: () => props.modelValue,
  set: (v) => emit('update:modelValue', v),
})

const calibrating = ref(false)
const result = ref<RecordAllResult | null>(null)

async function startCalibrate() {
  if (calibrating.value) return
  calibrating.value = true
  result.value = null

  try {
    const res = await recordAllClicks(30, 1.5)
    result.value = res
    if (res.success) {
      ElMessage.success('校准完成！坐标已保存')
      localStorage.setItem('boss_auto_calibrated', 'true')
      emit('done')
      setTimeout(() => { dialogVisible.value = false }, 1500)
    } else {
      ElMessage.error(res.error || '校准失败')
    }
  } catch (e) {
    ElMessage.error('校准请求失败，请检查后端是否运行')
    console.error(e)
  } finally {
    calibrating.value = false
  }
}

function handleSkip() {
  localStorage.setItem('boss_auto_calibrated', 'skip')
  dialogVisible.value = false
}
</script>

<template>
  <el-dialog
    v-model="dialogVisible"
    title="🚀 欢迎使用 Boss 直聘自动投递"
    width="680px"
    :close-on-click-modal="false"
    :close-on-press-escape="!calibrating"
    :show-close="!calibrating"
  >
    <!-- 校准前：详细说明 -->
    <template v-if="!calibrating && !result?.success">
      <el-alert type="info" :closable="false" style="margin-bottom: 16px">
        首次使用需校准 5 个屏幕坐标（约 30 秒），校准后投递时自动复用。
      </el-alert>

      <div class="guide-scroll">
        <div class="guide-steps">
          <h4>📋 校准前准备</h4>
          <ol class="prep-list">
            <li>打开 Boss 直聘网页版并登录</li>
            <li>导航到职位列表页：
              <el-link href="https://www.zhipin.com/web/geek/jobs" target="_blank" type="primary">
                zhipin.com/web/geek/jobs
              </el-link>
            </li>
            <li>浏览器窗口最大化，职位列表正常显示</li>
          </ol>

          <el-divider />

          <h4>🖱️ 点击「开始校准」后，依次点击以下 5 个位置</h4>
          <div class="click-steps">
            <div class="click-step">
              <span class="step-num">1</span>
              <div class="step-body">
                <strong>第一个职位卡片</strong>
                <p>左侧列表中第一家公司的卡片</p>
              </div>
            </div>
            <div class="click-step">
              <span class="step-num">2</span>
              <div class="step-body">
                <strong>第二个职位卡片</strong>
                <p>用于计算卡片高度，推算后续所有卡片坐标</p>
              </div>
            </div>
            <div class="click-step">
              <span class="step-num">3</span>
              <div class="step-body">
                <strong>「立即沟通」按钮</strong>
                <p>右侧详情页橙色按钮，点击后弹出对话框</p>
              </div>
            </div>
            <div class="click-step">
              <span class="step-num">4</span>
              <div class="step-body">
                <strong>「留在此页」按钮</strong>
                <p>弹窗中点击「留在此页」关闭，保持在职位页</p>
              </div>
            </div>
            <div class="click-step">
              <span class="step-num">5</span>
              <div class="step-body">
                <strong>「求职意向」Tab</strong>
                <p>职位列表上方有「推荐 | 意向1 | 意向2 | ...」Tab 栏，点击<strong>第二个Tab</strong>（你的第一个求职意向，不要点「推荐」），用于推荐职位到头时自动切换来源</p>
                <img src="/guide/calibrate-step5.png" alt="Boss直聘Tab栏示例" class="guide-screenshot" />
              </div>
            </div>
          </div>

          <el-divider />

          <div class="tips">
            <p>💡 可连续快速点击（无需等待），超时 30 秒。换屏幕/改分辨率后需重新校准。</p>
          </div>
        </div>
      </div>
    </template>

    <!-- 校准中：等待状态 -->
    <template v-else-if="calibrating">
      <div class="calibrating-box">
        <el-icon class="is-loading" :size="48" color="var(--el-color-primary)">
          <Loading />
        </el-icon>
        <h3>正在监听鼠标点击...</h3>
        <p class="calibrating-tip">
          请切换到 Boss 直聘窗口，依次完成以下 5 步操作：
        </p>
        <div class="calibrating-steps">
          <p>① 点击第一个职位卡片</p>
          <p>② 点击第二个职位卡片（计算卡片高度）</p>
          <p>③ 点击「立即沟通」按钮</p>
          <p>④ 点击「留在此页」按钮</p>
          <p>⑤ 点击「求职意向」Tab（第二个Tab，非「推荐」）</p>
        </div>
        <p class="calibrating-wait">等待操作中...（每步超时 30 秒，可连续点击）</p>
      </div>
    </template>

    <!-- 校准结果 -->
    <template v-else-if="result">
      <el-result
        :icon="result.success ? 'success' : 'error'"
        :title="result.success ? '校准成功' : '校准失败'"
        :sub-title="result.error || '5 个位置坐标已保存'"
      >
        <template v-if="result.config" #extra>
          <el-descriptions :column="1" border size="small" style="margin-top: 12px">
            <el-descriptions-item label="职位卡片起点">
              ({{ result.config.card_start[0] }}, {{ result.config.card_start[1] }})
            </el-descriptions-item>
            <el-descriptions-item label="卡片高度" v-if="result.config.card_height">
              {{ result.config.card_height }} 像素
            </el-descriptions-item>
            <el-descriptions-item label="滚动位置 X" v-if="result.config.scroll_x">
              {{ result.config.scroll_x }}
            </el-descriptions-item>
            <el-descriptions-item label="立即沟通">
              ({{ result.config.communicate_btn[0] }}, {{ result.config.communicate_btn[1] }})
            </el-descriptions-item>
            <el-descriptions-item label="留在此页">
              ({{ result.config.stay_btn[0] }}, {{ result.config.stay_btn[1] }})
            </el-descriptions-item>
            <el-descriptions-item label="职位来源切换" v-if="result.config.source_switch_btn">
              ({{ result.config.source_switch_btn[0] }}, {{ result.config.source_switch_btn[1] }})
            </el-descriptions-item>
          </el-descriptions>
        </template>
      </el-result>
    </template>

    <!-- 底部按钮 -->
    <template #footer>
      <div class="dialog-footer" v-if="!calibrating">
        <el-button v-if="!result?.success" @click="handleSkip">跳过，稍后再说</el-button>
        <el-button
          v-if="!result?.success"
          type="primary"
          size="large"
          @click="startCalibrate"
        >
          🖱️ 开始校准
        </el-button>
        <el-button
          v-if="result && !result.success"
          type="primary"
          @click="startCalibrate"
        >
          重新校准
        </el-button>
        <el-button
          v-if="result?.success"
          type="primary"
          @click="dialogVisible = false"
        >
          完成
        </el-button>
      </div>
    </template>
  </el-dialog>
</template>

<style scoped>
.guide-scroll {
  max-height: 420px;
  overflow-y: auto;
  padding-right: 8px;
}

.guide-steps h4 {
  margin: 0 0 12px;
  font-size: 15px;
  color: var(--el-text-color-primary);
}

.prep-list {
  margin: 0;
  padding-left: 20px;
  line-height: 2;
  font-size: 14px;
  color: var(--el-text-color-regular);
}

.click-steps {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.click-step {
  display: flex;
  gap: 12px;
  align-items: flex-start;
}

.step-num {
  flex-shrink: 0;
  width: 28px;
  height: 28px;
  border-radius: 50%;
  background: var(--el-color-primary);
  color: #fff;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 14px;
  font-weight: 600;
}

.step-body strong {
  font-size: 14px;
  color: var(--el-text-color-primary);
}

.step-body p {
  margin: 4px 0 0;
  font-size: 13px;
  color: var(--el-text-color-secondary);
  line-height: 1.5;
}

.guide-screenshot {
  margin-top: 8px;
  max-width: 100%;
  border-radius: 6px;
  border: 1px solid var(--el-border-color-light);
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

.calibrating-box {
  text-align: center;
  padding: 40px 20px;
}

.calibrating-box h3 {
  margin: 16px 0 8px;
  font-size: 18px;
}

.calibrating-tip {
  font-size: 14px;
  color: var(--el-text-color-regular);
  margin-bottom: 16px;
}

.calibrating-steps {
  display: inline-flex;
  flex-direction: column;
  gap: 8px;
  text-align: left;
  font-size: 14px;
  color: var(--el-text-color-primary);
  background: var(--el-fill-color-light);
  padding: 16px 24px;
  border-radius: 8px;
}

.calibrating-wait {
  margin-top: 20px;
  font-size: 13px;
  color: var(--el-color-warning);
}

.dialog-footer {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}
</style>
