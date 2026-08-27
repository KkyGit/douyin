<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { Check, Refresh } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import { pcaTextArr } from 'element-china-area-data'
import { useConfigStore } from '@/stores/config'
import KeywordEditor from '@/components/KeywordEditor.vue'
import type { Keyword } from '@/api/types'

const store = useConfigStore()
const route = useRoute()

const selectedPreset = ref('')

// ----------------- 折叠抽屉 -----------------
interface SectionDef {
  name: string
  title: string
  sub: string
}

const collapseSections: SectionDef[] = [
  { name: 'preset', title: '预设方向', sub: '快速加载关键词与评分模板' },
  { name: 'keywords', title: '关键词配置', sub: '大方向必选 / 正向加分 / 负向减分' },
  { name: 'score', title: '评分参数', sub: '基础分与投递阈值' },
  { name: 'delivery', title: '投递参数', sub: '每日上限 / 去重 / 批次节奏' },
  { name: 'jobtype', title: '职位类型', sub: '猎头 / 代招职位的投递开关' },
  { name: 'city', title: '期望城市', sub: '常用城市快捷选择 + 省市区级联，最多 3 个地区' },
  { name: 'salary', title: '薪资过滤', sub: '职位薪资与期望区间不重叠则跳过' },
]
// 默认全部展开，点击标题栏收起/展开
const activeSections = ref(collapseSections.map((s) => s.name))

// ----------------- 关键词 -----------------
const positiveKeywords = computed<Keyword[]>({
  get: () => store.config?.scoring.positive_keywords ?? [],
  set: (val) => {
    if (store.config) store.config.scoring.positive_keywords = val
  },
})

const negativeKeywords = computed<Keyword[]>({
  get: () => store.config?.scoring.negative_keywords ?? [],
  set: (val) => {
    if (store.config) store.config.scoring.negative_keywords = val
  },
})

// 大方向必选关键词（字符串数组）
const newRequiredKeyword = ref('')
const requiredKeywords = computed<string[]>({
  get: () => store.config?.scoring.required_keywords ?? [],
  set: (val) => {
    if (store.config) store.config.scoring.required_keywords = val
  },
})

function addRequiredKeyword() {
  const kw = newRequiredKeyword.value.trim()
  if (!kw) return
  if (requiredKeywords.value.includes(kw)) {
    ElMessage.warning('关键词已存在')
    return
  }
  requiredKeywords.value = [...requiredKeywords.value, kw]
  newRequiredKeyword.value = ''
}

function removeRequiredKeyword(idx: number) {
  requiredKeywords.value = requiredKeywords.value.filter((_, i) => i !== idx)
}

// ----------------- 期望城市 -----------------
interface AreaNode {
  value: string
  label: string
  children?: AreaNode[]
}

/** 区级「不限」节点标记：选中后截断为市级路径（全市） */
const CITY_ANY = '__ANY__'

// 省市区级联数据：每个市的子级头部插入「不限」选项，不想到区级细节的用户直接选全市
const cityOptions: AreaNode[] = (pcaTextArr as AreaNode[]).map((prov) => ({
  ...prov,
  children: prov.children?.map((city) => ({
    ...city,
    children: [{ label: '不限', value: CITY_ANY }, ...(city.children ?? [])],
  })),
}))

// 常用城市快捷选择（点击 = 添加/移除该市）
const QUICK_CITIES: { label: string; path: string[] }[] = [
  { label: '北京', path: ['北京市', '市辖区'] },
  { label: '上海', path: ['上海市', '市辖区'] },
  { label: '广州', path: ['广东省', '广州市'] },
  { label: '深圳', path: ['广东省', '深圳市'] },
  { label: '成都', path: ['四川省', '成都市'] },
  { label: '杭州', path: ['浙江省', '杭州市'] },
  { label: '南京', path: ['江苏省', '南京市'] },
  { label: '武汉', path: ['湖北省', '武汉市'] },
  { label: '西安', path: ['陕西省', '西安市'] },
  { label: '苏州', path: ['江苏省', '苏州市'] },
]

const cityCascaderValue = ref<string[]>([])

function isCitySelected(path: string[]): boolean {
  const list = store.config?.delivery.preferred_locations ?? []
  return list.some((p) => p.join('/') === path.join('/'))
}

function toggleQuickCity(c: { label: string; path: string[] }) {
  const d = store.config!.delivery
  const list = (d.preferred_locations ??= [])
  const idx = list.findIndex((p) => p.join('/') === c.path.join('/'))
  if (idx >= 0) {
    list.splice(idx, 1)
    return
  }
  if (list.length >= 3) {
    ElMessage.warning('最多选择 3 个地区')
    return
  }
  list.push([...c.path])
}

function onCitySelect(val: string[] | null) {
  cityCascaderValue.value = []
  if (!val || val.length === 0) return
  const path = [...val]
  // 「不限」→ 截断为市级路径
  if (path[path.length - 1] === CITY_ANY) path.pop()
  if (path.length < 2) {
    ElMessage.warning('请选择到市级，可继续选择区县')
    return
  }
  const d = store.config!.delivery
  const list = (d.preferred_locations ??= [])
  if (list.some((p) => p.join('/') === path.join('/'))) {
    ElMessage.warning('该地区已添加')
    return
  }
  if (list.length >= 3) {
    ElMessage.warning('最多选择 3 个地区')
    return
  }
  list.push(path)
}

function removeLocation(idx: number) {
  store.config!.delivery.preferred_locations?.splice(idx, 1)
}

// ----------------- 薪资（纯输入框，空 = 不限） -----------------
// 后端语义：min=0 / max=999 表示不限，仅作存储格式，前端输入框空串即不限
const salaryMinText = computed<string>({
  get: () => {
    const v = store.config?.delivery.salary_min ?? 0
    return v > 0 ? String(v) : ''
  },
  set: (val: string) => {
    if (!store.config) return
    const cleaned = val.replace(/[^\d]/g, '')
    store.config.delivery.salary_min = cleaned === '' ? 0 : parseInt(cleaned, 10)
  },
})

const salaryMaxText = computed<string>({
  get: () => {
    const v = store.config?.delivery.salary_max ?? 999
    return v < 999 ? String(v) : ''
  },
  set: (val: string) => {
    if (!store.config) return
    const cleaned = val.replace(/[^\d]/g, '')
    store.config.delivery.salary_max = cleaned === '' ? 999 : parseInt(cleaned, 10)
  },
})

// ----------------- 预设 / 保存 -----------------
const presetOptions = computed(() => Object.keys(store.presets))

async function handleApplyPreset() {
  if (!selectedPreset.value) {
    ElMessage.warning('请先选择一个预设方向')
    return
  }
  const ok = await store.applyPreset(selectedPreset.value)
  if (ok) {
    const name = store.presets[selectedPreset.value]?.name ?? selectedPreset.value
    ElMessage.success(`已加载预设：${name}`)
  } else {
    ElMessage.error('加载预设失败')
  }
}

async function handleSave() {
  const ok = await store.saveCurrentConfig()
  if (ok) {
    ElMessage.success('配置保存成功')
  } else {
    ElMessage.error('配置保存失败')
  }
}

async function handleReset() {
  const ok = await store.loadConfig()
  if (ok) {
    ElMessage.success('配置已重置为上次保存的状态')
  } else {
    ElMessage.error(store.error || '重置失败')
  }
}

onMounted(() => {
  store.loadConfig()
  store.loadPresets()
})

// ----------------- 侧边栏子菜单联动（/config?sec=xxx）-----------------
// 子菜单项与折叠抽屉一一对应：跳转后展开目标抽屉并滚动定位
const SECTION_KEYS = ['preset', 'keywords', 'score', 'delivery', 'jobtype', 'city', 'salary']

watch(
  () => route.query.sec,
  async (sec) => {
    if (!sec || typeof sec !== 'string') return
    if (!activeSections.value.includes(sec)) {
      activeSections.value = [...activeSections.value, sec]
    }
    await nextTick()
    // el-collapse-item 的 name 不渲染为 DOM id，按顺序索引定位（与 SECTION_KEYS 一一对应）
    const idx = SECTION_KEYS.indexOf(sec)
    if (idx < 0) return
    const items = document.querySelectorAll('.config-collapse .el-collapse-item__header')
    items[idx]?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  },
  { immediate: true },
)
</script>

<template>
  <div class="view-config" v-loading="store.loading">
    <template v-if="store.config">
      <el-collapse v-model="activeSections" class="config-collapse">
        <!-- 预设方向 -->
        <el-collapse-item name="preset">
          <template #title>
            <div class="clp-title">
              <span class="clp-main">预设方向</span>
              <span class="clp-sub">快速加载关键词与评分模板</span>
            </div>
          </template>
          <div class="preset-row">
            <el-select
              v-model="selectedPreset"
              placeholder="选择预设方向"
              clearable
              class="preset-select"
            >
              <el-option
                v-for="key in presetOptions"
                :key="key"
                :label="store.presets[key].name"
                :value="key"
              />
            </el-select>
            <el-button type="primary" @click="handleApplyPreset">加载预设</el-button>
          </div>
          <div
            v-if="selectedPreset && store.presets[selectedPreset]?.description"
            class="preset-desc"
          >
            {{ store.presets[selectedPreset].description }}
          </div>
          <div class="card-header-row" style="margin-top: 20px">
            <span class="clp-main">AI 智能生成预设</span>
            <el-tag size="small" type="info">开发中</el-tag>
          </div>
          <el-form label-width="0" disabled>
            <el-form-item>
              <el-input
                type="textarea"
                :rows="3"
                placeholder="描述你的求职方向与偏好，例如：6年算法经验，主攻大模型应用/RAG/Agent，不想去CV/视觉/嵌入式方向，期望薪资30-50K"
                disabled
              />
            </el-form-item>
            <el-form-item>
              <el-button type="primary" disabled>✨ 调用 LLM 自动生成预设</el-button>
              <span class="ai-preset-hint">
                后续将接入 LLM 接口，根据你的描述自动生成正向/负向关键词与权重
              </span>
            </el-form-item>
          </el-form>
        </el-collapse-item>

        <!-- 关键词配置 -->
        <el-collapse-item name="keywords">
          <template #title>
            <div class="clp-title">
              <span class="clp-main">关键词配置</span>
              <span class="clp-sub">大方向必选 / 正向加分 / 负向减分</span>
            </div>
          </template>
          <el-alert type="info" :closable="false" style="margin-bottom: 16px">
            职位必须包含以下任一关键词才会进入评分环节，不匹配则直接跳过。留空则不启用大方向过滤。
          </el-alert>
          <div class="required-keywords">
            <el-tag
              v-for="(kw, idx) in requiredKeywords"
              :key="idx"
              closable
              @close="removeRequiredKeyword(idx)"
              style="margin: 0 8px 8px 0"
            >
              {{ kw }}
            </el-tag>
            <el-input
              v-model="newRequiredKeyword"
              placeholder="输入关键词后回车添加"
              style="width: 200px"
              @keyup.enter="addRequiredKeyword"
            />
            <el-button type="primary" link @click="addRequiredKeyword">添加</el-button>
          </div>

          <div class="kw-block">
            <div class="kw-block-title">正向关键词（第二层评分）</div>
            <KeywordEditor v-model="positiveKeywords" title="正向关键词" mode="positive" />
          </div>
          <div class="kw-block">
            <div class="kw-block-title">负向关键词</div>
            <KeywordEditor v-model="negativeKeywords" title="负向关键词" mode="negative" />
          </div>
        </el-collapse-item>

        <!-- 评分参数 -->
        <el-collapse-item name="score">
          <template #title>
            <div class="clp-title">
              <span class="clp-main">评分参数</span>
              <span class="clp-sub">基础分与投递阈值</span>
            </div>
          </template>
          <el-alert type="info" :closable="false" class="score-explain">
            <template #title>
              <div class="score-formula">
                <p>总分 = 基础分 + Σ(正向关键词加分) + Σ(负向关键词减分)</p>
                <ul>
                  <li><strong>基础分</strong>：每个职位的起始分数（不匹配任何关键词时的默认分）</li>
                  <li><strong>阈值</strong>：总分 ≥ 阈值才会投递，低于阈值则跳过（记为低分跳过）</li>
                  <li>命中「排除」类负向关键词 → 一票否决，直接跳过</li>
                  <li>当前仅识别岗位名称与标签，关键词需出现在标题/标签中才会命中</li>
                </ul>
                <p class="score-example">
                  示例：基础分 50 +「大模型」+9 = 59 ≥ 阈值 40 → 投递；
                  基础分 50 +「计算机视觉」-10 = 40 ≥ 40 → 仍投递（仅减分）；
                  基础分 50 命中「CV」排除 → 直接跳过
                </p>
              </div>
            </template>
          </el-alert>
          <el-form label-width="100px" class="param-form">
            <el-form-item label="基础分">
              <el-slider
                v-model="store.config.scoring.base_score"
                :min="0"
                :max="100"
                show-input
                :show-input-controls="false"
                class="param-slider"
              />
            </el-form-item>
            <el-form-item label="阈值">
              <el-slider
                v-model="store.config.scoring.threshold"
                :min="0"
                :max="100"
                show-input
                :show-input-controls="false"
                class="param-slider"
              />
            </el-form-item>
          </el-form>
        </el-collapse-item>

        <!-- 投递参数 -->
        <el-collapse-item name="delivery">
          <template #title>
            <div class="clp-title">
              <span class="clp-main">投递参数</span>
              <span class="clp-sub">每日上限 / 去重 / 批次节奏</span>
            </div>
          </template>
          <el-form label-width="120px" class="param-form">
            <el-form-item label="每日上限">
              <el-input-number v-model="store.config.delivery.daily_limit" :min="1" :max="150" />
              <span class="param-hint">个 / 天（上限 150）</span>
            </el-form-item>
            <el-form-item label="去重天数">
              <el-input-number v-model="store.config.delivery.dedup_days" :min="1" :max="30" />
              <span class="param-hint">天</span>
            </el-form-item>
            <el-form-item label="批次数量">
              <el-input-number v-model="store.config.delivery.batch_size" :min="1" :max="20" />
              <span class="param-hint">个 / 批</span>
            </el-form-item>
            <el-form-item label="批次间隔下限">
              <el-input-number
                v-model="store.config.delivery.batch_interval_min"
                :min="1"
                :max="store.config.delivery.batch_interval_max"
              />
              <span class="param-hint">秒</span>
            </el-form-item>
            <el-form-item label="批次间隔上限">
              <el-input-number
                v-model="store.config.delivery.batch_interval_max"
                :min="store.config.delivery.batch_interval_min"
                :max="60"
              />
              <span class="param-hint">秒</span>
            </el-form-item>
          </el-form>
        </el-collapse-item>

        <!-- 职位类型 -->
        <el-collapse-item name="jobtype">
          <template #title>
            <div class="clp-title">
              <span class="clp-main">职位类型</span>
              <span class="clp-sub">猎头 / 代招职位的投递开关</span>
            </div>
          </template>
          <el-form label-width="120px" class="param-form">
            <el-form-item label="投递猎头职位">
              <el-switch v-model="store.config.delivery.include_headhunter" />
              <span class="param-hint">关闭后，猎头发布的职位直接跳过</span>
            </el-form-item>
            <el-form-item label="投递代招职位">
              <el-switch v-model="store.config.delivery.include_agent" />
              <span class="param-hint">关闭后，带「代招」标记的职位直接跳过</span>
            </el-form-item>
          </el-form>
        </el-collapse-item>

        <!-- 期望城市 -->
        <el-collapse-item name="city">
          <template #title>
            <div class="clp-title">
              <span class="clp-main">期望城市</span>
              <span class="clp-sub">常用城市快捷选择 + 省市区级联，最多 3 个地区</span>
            </div>
          </template>
          <div class="city-quick">
            <span class="city-quick-label">常用城市：</span>
            <el-check-tag
              v-for="c in QUICK_CITIES"
              :key="c.label"
              :checked="isCitySelected(c.path)"
              class="city-quick-tag"
              @change="toggleQuickCity(c)"
            >
              {{ c.label }}
            </el-check-tag>
          </div>
          <el-cascader
            v-model="cityCascaderValue"
            :options="cityOptions"
            check-strictly
            filterable
            placeholder="更多城市：选择省 → 市 → 区（区级可选「不限」）"
            class="city-cascader"
            @change="onCitySelect"
          />
          <div v-if="store.config.delivery.preferred_locations?.length" class="city-tags">
            <el-tag
              v-for="(loc, idx) in store.config.delivery.preferred_locations"
              :key="idx"
              closable
              type="primary"
              effect="light"
              @close="removeLocation(idx)"
            >
              {{ loc.join(' / ') }}
            </el-tag>
          </div>
          <div v-else class="city-empty">尚未选择地区 = 不限城市</div>
        </el-collapse-item>

        <!-- 薪资过滤 -->
        <el-collapse-item name="salary">
          <template #title>
            <div class="clp-title">
              <span class="clp-main">薪资过滤</span>
              <span class="clp-sub">职位薪资与期望区间不重叠则跳过</span>
            </div>
          </template>
          <el-form label-width="120px" class="param-form">
            <el-form-item label="期望最低薪资">
              <el-input v-model="salaryMinText" placeholder="不限" class="salary-input">
                <template #append>K</template>
              </el-input>
              <span class="param-hint">留空 = 不限；职位最高薪资低于此值则跳过</span>
            </el-form-item>
            <el-form-item label="期望最高薪资">
              <el-input v-model="salaryMaxText" placeholder="不限" class="salary-input">
                <template #append>K</template>
              </el-input>
              <span class="param-hint">留空 = 不限；职位最低薪资高于此值则跳过</span>
            </el-form-item>
          </el-form>
        </el-collapse-item>
      </el-collapse>

      <div class="action-bar">
        <el-button
          type="primary"
          :icon="Check"
          :loading="store.saving"
          :disabled="!store.config"
          @click="handleSave"
        >
          保存配置
        </el-button>
        <el-button :icon="Refresh" :disabled="store.loading" @click="handleReset">
          重置
        </el-button>
      </div>
    </template>
  </div>
</template>

<style scoped>
.view-config {
  padding-bottom: 20px;
}
/* 折叠抽屉容器 */
.config-collapse {
  border-top: none;
  border-bottom: none;
}
.config-collapse :deep(.el-collapse-item) {
  margin-bottom: 10px;
  border-radius: 8px;
  border: 1px solid var(--el-border-color-lighter);
  overflow: hidden;
}
.config-collapse :deep(.el-collapse-item__header) {
  padding: 0 16px;
  height: 52px;
  background: #fafafa;
}
.config-collapse :deep(.el-collapse-item__wrap) {
  border-bottom: none;
}
.config-collapse :deep(.el-collapse-item__content) {
  padding: 16px;
}
.clp-title {
  display: flex;
  align-items: baseline;
  gap: 10px;
  min-width: 0;
}
.clp-main {
  font-weight: 600;
  font-size: 15px;
  color: var(--el-text-color-primary);
}
.clp-sub {
  font-size: 12px;
  color: var(--el-text-color-secondary);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.card-header-row {
  display: flex;
  align-items: center;
  gap: 8px;
}
.preset-row {
  display: flex;
  align-items: center;
  gap: 12px;
}
.preset-select {
  width: 280px;
}
.preset-desc {
  margin-top: 8px;
  color: var(--el-text-color-secondary);
  font-size: 13px;
}
.ai-preset-hint {
  margin-left: 12px;
  color: var(--el-text-color-secondary);
  font-size: 13px;
}
.kw-block {
  margin-top: 20px;
}
.kw-block-title {
  font-weight: 600;
  font-size: 14px;
  margin-bottom: 10px;
}
.score-explain {
  margin-bottom: 16px;
}
.score-formula p {
  margin: 0 0 4px;
  line-height: 1.6;
}
.score-formula ul {
  margin: 4px 0;
  padding-left: 20px;
  line-height: 1.7;
}
.score-formula li {
  font-size: 13px;
}
.score-example {
  margin-top: 6px !important;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}
.param-form {
  max-width: 620px;
}
.param-slider {
  max-width: 420px;
}
.param-hint {
  margin-left: 8px;
  color: var(--el-text-color-secondary);
  font-size: 13px;
}
/* 期望城市 */
.city-quick {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 14px;
}
.city-quick-label {
  font-size: 13px;
  color: var(--el-text-color-secondary);
}
.city-quick-tag {
  margin-right: 2px;
}
.city-cascader {
  width: 100%;
  max-width: 480px;
}
.city-tags {
  margin-top: 14px;
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.city-empty {
  margin-top: 12px;
  color: var(--el-text-color-secondary);
  font-size: 13px;
}
/* 薪资 */
.salary-input {
  width: 140px;
}
.action-bar {
  position: sticky;
  bottom: 0;
  background: #fff;
  padding: 12px 20px;
  border-radius: 8px;
  box-shadow: 0 -2px 8px rgba(0, 0, 0, 0.06);
  display: flex;
  gap: 12px;
  z-index: 10;
  margin-top: 16px;
}
</style>
