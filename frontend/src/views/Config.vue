<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { Check, Refresh } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import { useConfigStore } from '@/stores/config'
import type { DouyinConfig, DouyinWaitConfig, MessageTemplate } from '@/api/types'

const store = useConfigStore()

// 折叠抽屉：等待超时与识别区域属排查参数，默认收起
const collapseSections = [
  { name: 'intercept', title: '截流筛选与话术', sub: '意向关键词 / 排除词 / 话术模板' },
  { name: 'profile', title: '主页身份筛选（排除同行）', sub: '开关 + 阈值，任一已开启项不满足即跳过私信' },
  { name: 'runtime', title: '运行参数', sub: '每日上限 / 去重 / 最大轮数 / 周期节奏' },
  { name: 'click', title: '点击参数', sub: '点击抖动 / 点击延时 / 窗口前置退避' },
  { name: 'wait', title: '等待超时', sub: '排查用：总时长已由周期节奏控制，一般无需调整' },
  { name: 'crop', title: '识别区域（crop）', sub: '可选，视频流/评论区截图裁剪坐标' },
]
const activeSections = ref(
  collapseSections.filter((s) => s.name !== 'wait' && s.name !== 'crop').map((s) => s.name)
)

const d = computed<DouyinConfig | null>(() => store.config?.douyin ?? null)

// wait 字段列表（带中文说明）
const waitFields: { key: keyof DouyinWaitConfig; label: string; hint: string }[] = [
  { key: 'after_click', label: '点击后等待', hint: '点击头像/按钮后的等待' },
  { key: 'after_open_comments', label: '打开评论区后', hint: '展开评论面板后的等待' },
  { key: 'after_avatar', label: '打开主页后', hint: '进入用户主页后的等待' },
  { key: 'after_private_msg', label: '打开私信框后', hint: '进入私信窗口后的等待' },
  { key: 'after_send', label: '发送后等待', hint: '点击发送后的等待' },
  { key: 'after_next_video', label: '切换视频后', hint: '下滑到下一条视频后的等待' },
  { key: 'inbox_settle', label: '私信窗口稳定', hint: '私信面板稳定等待（避免误判发送结果）' },
]

const cropEntries = computed(() => {
  const crop = d.value?.crop ?? {}
  return Object.entries(crop).map(([key, value]) => ({ key, value: String(value ?? '-') }))
})

// ----------------- 截流筛选与话术 -----------------
const intentKeywordInput = ref('')
const excludeKeywordInput = ref('')

function addKeyword(list: string[], value: string): string {
  const v = value.trim()
  if (v && !list.includes(v)) list.push(v)
  return ''
}

function addIntentKeyword() {
  if (!d.value) return
  intentKeywordInput.value = addKeyword(d.value.intent_keywords, intentKeywordInput.value)
}

function addExcludeKeyword() {
  if (!d.value) return
  excludeKeywordInput.value = addKeyword(d.value.exclude_intent_keywords, excludeKeywordInput.value)
}

function removeIntentKeyword(index: number) {
  d.value?.intent_keywords.splice(index, 1)
}

function removeExcludeKeyword(index: number) {
  d.value?.exclude_intent_keywords.splice(index, 1)
}

const videoKeywordInput = ref('')
const videoExcludeKeywordInput = ref('')

function addVideoKeyword() {
  if (!d.value) return
  videoKeywordInput.value = addKeyword(d.value.video_keywords, videoKeywordInput.value)
}

function addVideoExcludeKeyword() {
  if (!d.value) return
  videoExcludeKeywordInput.value = addKeyword(d.value.video_exclude_keywords, videoExcludeKeywordInput.value)
}

function removeVideoKeyword(index: number) {
  d.value?.video_keywords.splice(index, 1)
}

function removeVideoExcludeKeyword(index: number) {
  d.value?.video_exclude_keywords.splice(index, 1)
}

function addTemplate() {
  const template: MessageTemplate = { name: '', text: '' }
  d.value?.templates.push(template)
}

function removeTemplate(index: number) {
  d.value?.templates.splice(index, 1)
}

async function handleSave() {
  const ok = await store.saveCurrentConfig()
  if (ok) {
    ElMessage.success('配置保存成功')
  } else {
    ElMessage.error(store.error || '配置保存失败')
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
})
</script>

<template>
  <div class="view-config" v-loading="store.loading">
    <template v-if="d">
      <el-collapse v-model="activeSections" class="config-collapse">
        <!-- 截流筛选与话术 -->
        <el-collapse-item name="intercept">
          <template #title>
            <div class="clp-title">
              <span class="clp-main">截流筛选与话术</span>
              <span class="clp-sub">意向关键词 / 排除词 / 话术模板</span>
            </div>
          </template>
          <el-form label-width="120px" class="param-form intercept-form">
            <el-form-item label="意向关键词">
              <div class="keyword-editor">
                <div class="keyword-tags">
                  <el-tag
                    v-for="(kw, idx) in d.intent_keywords"
                    :key="`intent-${idx}-${kw}`"
                    closable
                    disable-transitions
                    @close="removeIntentKeyword(idx)"
                  >
                    {{ kw }}
                  </el-tag>
                  <span v-if="!d.intent_keywords.length" class="keyword-empty">暂无意向关键词</span>
                </div>
                <div class="keyword-input-row">
                  <el-input
                    v-model="intentKeywordInput"
                    placeholder="输入关键词后回车添加"
                    clearable
                    @keyup.enter="addIntentKeyword"
                  />
                  <el-button @click="addIntentKeyword">添加</el-button>
                </div>
                <span class="param-hint">命中任一/全部才私信，留空不过滤</span>
              </div>
            </el-form-item>

            <el-form-item label="排除关键词">
              <div class="keyword-editor">
                <div class="keyword-tags">
                  <el-tag
                    v-for="(kw, idx) in d.exclude_intent_keywords"
                    :key="`exclude-${idx}-${kw}`"
                    type="warning"
                    closable
                    disable-transitions
                    @close="removeExcludeKeyword(idx)"
                  >
                    {{ kw }}
                  </el-tag>
                  <span v-if="!d.exclude_intent_keywords.length" class="keyword-empty">暂无排除关键词</span>
                </div>
                <div class="keyword-input-row">
                  <el-input
                    v-model="excludeKeywordInput"
                    placeholder="输入关键词后回车添加"
                    clearable
                    @keyup.enter="addExcludeKeyword"
                  />
                  <el-button @click="addExcludeKeyword">添加</el-button>
                </div>
                <span class="param-hint">命中任一直接跳过</span>
              </div>
            </el-form-item>

            <el-form-item label="匹配模式">
              <el-radio-group v-model="d.intent_match_mode">
                <el-radio value="any">命中任一</el-radio>
                <el-radio value="all">命中全部</el-radio>
              </el-radio-group>
              <span class="param-hint">意向关键词为空时该选项不生效</span>
            </el-form-item>

            <el-form-item label="语义匹配">
              <el-switch v-model="d.intent_semantic_match" />
              <span class="param-hint">开启后，评论语义相近（如「哪儿能入手」≈「怎么买」）也算命中；字面命中优先</span>
            </el-form-item>

            <el-form-item label="话术模板">
              <div class="template-editor">
                <div v-if="!d.templates.length" class="template-empty">暂无话术模板，请添加一个</div>
                <div
                  v-for="(tpl, idx) in d.templates"
                  :key="idx"
                  class="template-item"
                >
                  <div class="template-item__head">
                    <el-input
                      v-model="tpl.name"
                      placeholder="模板名称，例如：默认"
                      class="template-name"
                    />
                    <el-button
                      type="danger"
                      plain
                      size="small"
                      @click="removeTemplate(idx)"
                    >
                      删除
                    </el-button>
                  </div>
                  <el-input
                    v-model="tpl.text"
                    type="textarea"
                    :rows="2"
                    placeholder="话术内容，支持变量：{username}、{comment}、{video}"
                  />
                </div>
                <div class="template-actions">
                  <el-button @click="addTemplate">添加模板</el-button>
                  <span class="param-hint">可用变量：{username}、{comment}、{video}</span>
                </div>
              </div>
            </el-form-item>

            <el-form-item label="话术策略">
              <el-radio-group v-model="d.template_strategy">
                <el-radio value="round_robin">轮询</el-radio>
                <el-radio value="random">随机</el-radio>
              </el-radio-group>
              <span class="param-hint">多条话术时按此策略选取</span>
            </el-form-item>

          </el-form>
        </el-collapse-item>

        <!-- 视频标题 + #话题 前置筛选 -->
        <el-collapse-item name="video">
          <template #title>
            <div class="clp-title">
              <span class="clp-main">视频标题 / 话题前置筛选</span>
              <span class="clp-sub">不符合直接滑到下一条，不打开评论区</span>
            </div>
          </template>
          <el-alert type="info" :closable="false" class="profile-alert">
            实时识别视频左下角标题与 #话题，不写死坐标；留空不做视频级过滤。识别失败时放行，避免网络问题卡住。
          </el-alert>
          <el-form label-width="120px" class="param-form intercept-form">
            <el-form-item label="视频包含词">
              <div class="keyword-editor">
                <div class="keyword-tags">
                  <el-tag v-for="(kw, idx) in d.video_keywords" :key="`vkw-${idx}-${kw}`" closable disable-transitions @close="removeVideoKeyword(idx)">{{ kw }}</el-tag>
                  <span v-if="!d.video_keywords.length" class="keyword-empty">暂无视频关键词</span>
                </div>
                <div class="keyword-input-row">
                  <el-input v-model="videoKeywordInput" placeholder="输入标题或话题关键词，回车添加" @keyup.enter="addVideoKeyword" />
                  <el-button @click="addVideoKeyword">添加</el-button>
                </div>
                <span class="param-hint">标题 + #话题 命中任一/全部才打开评论区，留空不过滤</span>
              </div>
            </el-form-item>
            <el-form-item label="视频排除词">
              <div class="keyword-editor">
                <div class="keyword-tags">
                  <el-tag v-for="(kw, idx) in d.video_exclude_keywords" :key="`vex-${idx}-${kw}`" type="warning" closable disable-transitions @close="removeVideoExcludeKeyword(idx)">{{ kw }}</el-tag>
                  <span v-if="!d.video_exclude_keywords.length" class="keyword-empty">暂无视频排除词</span>
                </div>
                <div class="keyword-input-row">
                  <el-input v-model="videoExcludeKeywordInput" placeholder="命中任一直接跳过该视频" @keyup.enter="addVideoExcludeKeyword" />
                  <el-button @click="addVideoExcludeKeyword">添加</el-button>
                </div>
                <span class="param-hint">命中任一直接滑到下一条视频</span>
              </div>
            </el-form-item>
            <el-form-item label="匹配模式">
              <el-radio-group v-model="d.video_match_mode">
                <el-radio value="any">命中任一</el-radio>
                <el-radio value="all">命中全部</el-radio>
              </el-radio-group>
              <span class="param-hint">视频包含词为空时该选项不生效</span>
            </el-form-item>
          </el-form>
        </el-collapse-item>

        <!-- 主页身份筛选（排除同行） -->
        <el-collapse-item name="profile">
          <template #title>
            <div class="clp-title">
              <span class="clp-main">主页身份筛选（排除同行）</span>
              <span class="clp-sub">开关 + 阈值，任一已开启项不满足即跳过私信</span>
            </div>
          </template>
          <el-alert type="info" :closable="false" class="profile-alert">
            开关默认全部关闭。只要有任一开关打开，进入主页后会额外识别一次顶部资料区（作品 / 关注 / 粉丝 / 获赞 / 抖音号）；
            已开启的条件要求<strong>严格大于</strong>阈值（例如作品数 &gt; 20），任一不满足或识别失败就跳过私信并记录原因。
            打开「第一个作品发布日期」后，还会点开主页第一个作品读取发布日期，要求<strong>晚于</strong>设定日期；主页无作品或日期无法识别时不拦截。
          </el-alert>
          <el-form label-width="120px" class="param-form">
            <el-form-item label="作品数量">
              <el-switch v-model="d.profile_filter.works_enabled" />
              <el-input-number
                v-model="d.profile_filter.works_min"
                :min="0"
                :max="100000"
                :disabled="!d.profile_filter.works_enabled"
              />
              <span class="param-hint">作品数 &gt; 此值，默认 20</span>
            </el-form-item>
            <el-form-item label="关注数量">
              <el-switch v-model="d.profile_filter.following_enabled" />
              <el-input-number
                v-model="d.profile_filter.following_min"
                :min="0"
                :max="100000"
                :disabled="!d.profile_filter.following_enabled"
              />
              <span class="param-hint">关注数 &gt; 此值，默认 200</span>
            </el-form-item>
            <el-form-item label="粉丝数量">
              <el-switch v-model="d.profile_filter.followers_enabled" />
              <el-input-number
                v-model="d.profile_filter.followers_min"
                :min="0"
                :max="100000"
                :disabled="!d.profile_filter.followers_enabled"
              />
              <span class="param-hint">粉丝数 &gt; 此值，默认 100</span>
            </el-form-item>
            <el-form-item label="获赞数量">
              <el-switch v-model="d.profile_filter.likes_enabled" />
              <el-input-number
                v-model="d.profile_filter.likes_min"
                :min="0"
                :max="10000000"
                :disabled="!d.profile_filter.likes_enabled"
              />
              <span class="param-hint">获赞数 &gt; 此值，默认 100</span>
            </el-form-item>
            <el-form-item label="抖音号位数">
              <el-switch v-model="d.profile_filter.douyin_id_enabled" />
              <el-input-number
                v-model="d.profile_filter.douyin_id_min_len"
                :min="0"
                :max="100"
                :disabled="!d.profile_filter.douyin_id_enabled"
              />
              <span class="param-hint">抖音号位数 &gt; 此值，默认 9</span>
            </el-form-item>
            <el-form-item label="作品发布日期">
              <el-switch v-model="d.profile_filter.video_date_enabled" />
              <el-date-picker
                v-model="d.profile_filter.video_date_min"
                type="date"
                value-format="YYYY-MM-DD"
                placeholder="选择日期"
                :disabled="!d.profile_filter.video_date_enabled"
                class="profile-date-picker"
              />
              <span class="param-hint">第一个作品发布日期 &gt; 此日期，默认 2026-01-01</span>
            </el-form-item>
          </el-form>
        </el-collapse-item>

        <!-- 运行参数 -->
        <el-collapse-item name="runtime">
          <template #title>
            <div class="clp-title">
              <span class="clp-main">运行参数</span>
              <span class="clp-sub">每日上限 / 去重 / 最大轮数 / 周期节奏</span>
            </div>
          </template>
          <el-form label-width="120px" class="param-form">
            <el-form-item label="默认搜索关键词">
              <el-input v-model="d.search_keyword" placeholder="留空则不检索" clearable />
              <span class="param-hint">任务启动时的默认检索词；留空则不搜索，直接在当前视频流开始</span>
            </el-form-item>
            <el-form-item label="每日私信上限">
              <el-input-number v-model="d.daily_limit" :min="1" :max="500" />
              <span class="param-hint">条 / 天，达到后自动停止</span>
            </el-form-item>
            <el-form-item label="去重天数">
              <el-input-number v-model="d.dedup_days" :min="1" :max="60" />
              <span class="param-hint">天，已私信过的用户在此期间内跳过</span>
            </el-form-item>
            <el-form-item label="单次最大轮数">
              <el-input-number v-model="d.max_iterations" :min="1" :max="1000" />
              <span class="param-hint">一轮任务最多处理的评论数</span>
            </el-form-item>
            <el-form-item label="滚动步数">
              <el-input-number v-model="d.scroll_clicks" :min="1" :max="20" />
              <span class="param-hint">评论区每次滚动浏览的步数</span>
            </el-form-item>
            <el-form-item label="每视频头像数">
              <el-input-number v-model="d.users_per_video" :min="0" :max="100" />
              <span class="param-hint">处理多少个头像后切换下一条视频；0 表示不自动切换</span>
            </el-form-item>
            <el-form-item label="切视频滚动">
              <el-input-number v-model="d.next_video_scroll_clicks" :min="1" :max="10" />
              <span class="param-hint">视频流下滑多少个滚轮步数算切到下一条视频</span>
            </el-form-item>
            <el-form-item label="周期节奏">
              <el-switch v-model="d.cycle_enabled" />
              <span class="param-hint">关闭后不控节奏；开启时按下方区间随机间隔点击下一个头像（1~300 秒）</span>
            </el-form-item>
            <el-form-item label="周期最短秒数">
              <el-input-number
                v-model="d.cycle_min_seconds"
                :min="1"
                :max="300"
                :step="1"
                :disabled="!d.cycle_enabled"
              />
              <span class="param-hint">点头像到点下一个的最短间隔（秒），最小 1 秒、最大 300 秒；误填 0 按 1 秒处理</span>
            </el-form-item>
            <el-form-item label="周期最长秒数">
              <el-input-number
                v-model="d.cycle_max_seconds"
                :min="1"
                :max="300"
                :step="1"
                :disabled="!d.cycle_enabled"
              />
              <span class="param-hint">每轮在最短与最长之间随机取目标时长（最小 1 秒，自动不小于最短），实际动作耗时超出则不再补等</span>
            </el-form-item>
          </el-form>
        </el-collapse-item>

        <!-- 点击参数 -->
        <el-collapse-item name="click">
          <template #title>
            <div class="clp-title">
              <span class="clp-main">点击参数</span>
              <span class="clp-sub">用于降低误触与风控概率</span>
            </div>
          </template>
          <el-form label-width="120px" class="param-form">
            <el-form-item label="点击抖动">
              <el-input-number v-model="d.click_jitter" :min="0" :max="5" :step="0.1" :precision="2" />
              <span class="param-hint">像素，点击坐标随机偏移范围</span>
            </el-form-item>
            <el-form-item label="点击延时">
              <el-input-number v-model="d.click_delay" :min="0" :max="10" :step="0.1" :precision="2" />
              <span class="param-hint">秒，鼠标按下与松开之间的停留</span>
            </el-form-item>
            <el-form-item label="窗口前置退避">
              <el-input-number v-model="d.front_throttle" :min="0" :max="30" :step="0.5" :precision="1" />
              <span class="param-hint">秒，窗口前置失败后的退避等待</span>
            </el-form-item>
          </el-form>
        </el-collapse-item>

        <!-- 等待超时 -->
        <el-collapse-item name="wait">
          <template #title>
            <div class="clp-title">
              <span class="clp-main">等待超时</span>
              <span class="clp-sub">各环节等待时间（秒），网络慢可适当调大</span>
            </div>
          </template>
          <el-form label-width="140px" class="param-form">
            <el-form-item
              v-for="f in waitFields"
              :key="f.key"
              :label="f.label"
            >
              <el-input-number
                v-model="d.wait[f.key]"
                :min="0"
                :max="30"
                :step="0.5"
                :precision="2"
              />
              <span class="param-hint">{{ f.hint }}</span>
            </el-form-item>
          </el-form>
        </el-collapse-item>

        <!-- 识别区域 crop -->
        <el-collapse-item name="crop">
          <template #title>
            <div class="clp-title">
              <span class="clp-main">识别区域（crop）</span>
              <span class="clp-sub">可选，视频流/评论区截图裁剪坐标；留空则使用全屏</span>
            </div>
          </template>
          <el-alert type="info" :closable="false" class="crop-alert">
            此区域由后端使用，前端仅展示当前保存的裁剪配置。如需修改，请调整后端配置后重新加载。
          </el-alert>
          <div v-if="cropEntries.length" class="crop-grid">
            <div v-for="e in cropEntries" :key="e.key" class="crop-item">
              <span class="crop-key">{{ e.key }}</span>
              <span class="crop-value">{{ e.value }}</span>
            </div>
          </div>
          <div v-else class="crop-empty">未配置裁剪区域（使用全屏识别）</div>
        </el-collapse-item>
      </el-collapse>

      <div class="action-bar">
        <el-button
          type="primary"
          :icon="Check"
          :loading="store.saving"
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
.param-form {
  max-width: 680px;
}
.param-hint {
  margin-left: 8px;
  color: var(--el-text-color-secondary);
  font-size: 13px;
}
.intercept-form {
  max-width: 760px;
}
.keyword-editor {
  width: 100%;
}
.keyword-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  min-height: 28px;
  margin-bottom: 8px;
}
.keyword-empty {
  color: var(--el-text-color-placeholder);
  font-size: 13px;
  line-height: 24px;
}
.keyword-input-row {
  display: flex;
  gap: 8px;
  max-width: 420px;
}
.template-editor {
  width: 100%;
}
.template-item {
  padding: 12px;
  margin-bottom: 12px;
  background: var(--el-fill-color-light);
  border-radius: 6px;
}
.template-item__head {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 8px;
}
.template-name {
  max-width: 260px;
}
.template-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
}
.template-actions .param-hint {
  flex: 1 1 auto;
}
.template-empty {
  color: var(--el-text-color-secondary);
  font-size: 13px;
  margin-bottom: 12px;
}
.crop-alert {
  margin-bottom: 16px;
}
.profile-alert {
  margin-bottom: 16px;
}
.profile-date-picker {
  width: 170px;
}
.crop-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(160px, 1fr));
  gap: 12px;
}
.crop-item {
  display: flex;
  justify-content: space-between;
  padding: 10px 14px;
  background: var(--el-fill-color-light);
  border-radius: 6px;
}
.crop-key {
  color: var(--el-text-color-secondary);
  font-size: 13px;
}
.crop-value {
  color: var(--el-text-color-primary);
  font-weight: 600;
  font-size: 13px;
}
.crop-empty {
  color: var(--el-text-color-secondary);
  font-size: 13px;
  padding: 8px 0;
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
