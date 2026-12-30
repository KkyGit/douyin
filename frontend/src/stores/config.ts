import { defineStore } from 'pinia'
import { ref } from 'vue'
import * as configApi from '@/api/config'
import type { DouyinConfig, DouyinWaitConfig, FullConfig, ProfileFilterConfig } from '@/api/types'

function numOr(v: unknown, fallback: number): number {
  const n = Number(v)
  return Number.isFinite(n) && n >= 0 ? n : fallback
}

// douyin.wait 缺省值：旧配置缺字段时补齐，避免 undefined 绑定报错
const DEFAULT_WAIT: DouyinWaitConfig = {
  after_click: 0.5,
  after_open_comments: 1,
  after_avatar: 1,
  after_private_msg: 1,
  after_send: 1,
  after_next_video: 1,
  inbox_settle: 1.5,
}

const DEFAULT_PROFILE_FILTER: ProfileFilterConfig = {
  works_enabled: false,
  works_min: 20,
  following_enabled: false,
  following_min: 200,
  followers_enabled: false,
  followers_min: 100,
  likes_enabled: false,
  likes_min: 100,
  douyin_id_enabled: false,
  douyin_id_min_len: 9,
  video_date_enabled: false,
  video_date_min: '2026-01-01',
}

function normalizeProfileFilter(data?: Partial<ProfileFilterConfig>): ProfileFilterConfig {
  const pf = data ?? {}
  const num = (v: unknown, fallback: number): number => {
    const n = Number(v)
    return Number.isFinite(n) && n >= 0 ? Math.floor(n) : fallback
  }
  return {
    works_enabled: Boolean(pf.works_enabled),
    works_min: num(pf.works_min, DEFAULT_PROFILE_FILTER.works_min),
    following_enabled: Boolean(pf.following_enabled),
    following_min: num(pf.following_min, DEFAULT_PROFILE_FILTER.following_min),
    followers_enabled: Boolean(pf.followers_enabled),
    followers_min: num(pf.followers_min, DEFAULT_PROFILE_FILTER.followers_min),
    likes_enabled: Boolean(pf.likes_enabled),
    likes_min: num(pf.likes_min, DEFAULT_PROFILE_FILTER.likes_min),
    douyin_id_enabled: Boolean(pf.douyin_id_enabled),
    douyin_id_min_len: num(pf.douyin_id_min_len, DEFAULT_PROFILE_FILTER.douyin_id_min_len),
    video_date_enabled: Boolean(pf.video_date_enabled),
    video_date_min: /^\d{4}-\d{2}-\d{2}$/.test(String(pf.video_date_min ?? ''))
      ? String(pf.video_date_min)
      : DEFAULT_PROFILE_FILTER.video_date_min,
  }
}

const DEFAULT_DOUYIN: DouyinConfig = {
  message: '你好，方便聊聊吗？',
  search_keyword: '',
  daily_limit: 80,
  dedup_days: 7,
  max_iterations: 100,
  click_jitter: 0.2,
  click_delay: 0.5,
  front_throttle: 1,
  scroll_clicks: 3,
  users_per_video: 5,
  next_video_scroll_clicks: 1,
  cycle_enabled: true,
  cycle_min_seconds: 30,
  cycle_max_seconds: 40,
  wait: DEFAULT_WAIT,
  intent_keywords: ['怎么买', '多少钱', '想要', '联系', '价格', '微信'],
  exclude_intent_keywords: ['招聘', '兼职', '同行', '广告', '代发'],
  intent_match_mode: 'any',
  intent_semantic_match: true,
  video_keywords: [],
  video_exclude_keywords: [],
  video_match_mode: 'any',
  templates: [
    {
      name: '截流话术1',
      text: '{username}你好，看到你评论「{comment}」，我这边有同款，可以发你详细资料。',
    },
    {
      name: '截流话术2',
      text: '在{video}看到你的评论「{comment}」，需要的话我可以给你发一份介绍。',
    },
    {
      name: '截流话术3',
      text: '你好，刚好看到你在{video}的评论，有需要可以私信我发你详情。',
    },
  ],
  template_strategy: 'round_robin',
  profile_filter: DEFAULT_PROFILE_FILTER,
}

export const useConfigStore = defineStore('config', () => {
  // ----------------- state -----------------
  const config = ref<FullConfig | null>(null)
  const loading = ref(false)
  const saving = ref(false)
  const error = ref<string | null>(null)

  // ----------------- actions -----------------

  /** 补齐抖音配置缺失字段（尤其 wait / crop / 截流字段），避免模板里 undefined 绑定报错 */
  function normalizeDouyin(data: FullConfig): FullConfig {
    const d = (data.douyin ?? {}) as Partial<DouyinConfig>
    data.douyin = {
      ...DEFAULT_DOUYIN,
      ...d,
      wait: { ...DEFAULT_WAIT, ...(d.wait ?? {}) },
      intent_keywords: Array.isArray(d.intent_keywords)
        ? d.intent_keywords
        : DEFAULT_DOUYIN.intent_keywords.map((kw) => kw),
      exclude_intent_keywords: Array.isArray(d.exclude_intent_keywords)
        ? d.exclude_intent_keywords
        : DEFAULT_DOUYIN.exclude_intent_keywords.map((kw) => kw),
      intent_match_mode: d.intent_match_mode === 'all' ? 'all' : 'any',
      templates: Array.isArray(d.templates)
        ? d.templates.map((t) => ({
            name: String(t?.name ?? ''),
            text: String(t?.text ?? ''),
          }))
        : DEFAULT_DOUYIN.templates.map((t) => ({ ...t })),
      template_strategy: d.template_strategy === 'random' ? 'random' : 'round_robin',
      video_keywords: Array.isArray(d.video_keywords)
        ? d.video_keywords.map((kw) => String(kw))
        : DEFAULT_DOUYIN.video_keywords.map((kw) => kw),
      video_exclude_keywords: Array.isArray(d.video_exclude_keywords)
        ? d.video_exclude_keywords.map((kw) => String(kw))
        : DEFAULT_DOUYIN.video_exclude_keywords.map((kw) => kw),
      video_match_mode: d.video_match_mode === 'all' ? 'all' : 'any',
      intent_semantic_match: d.intent_semantic_match === undefined
        ? DEFAULT_DOUYIN.intent_semantic_match
        : Boolean(d.intent_semantic_match),
      search_keyword: typeof d.search_keyword === 'string'
        ? d.search_keyword
        : DEFAULT_DOUYIN.search_keyword,
      cycle_enabled: d.cycle_enabled === undefined
        ? DEFAULT_DOUYIN.cycle_enabled
        : Boolean(d.cycle_enabled),
      cycle_min_seconds: Math.max(1, numOr(d.cycle_min_seconds, DEFAULT_DOUYIN.cycle_min_seconds)),
      cycle_max_seconds: Math.max(1, numOr(d.cycle_max_seconds, DEFAULT_DOUYIN.cycle_max_seconds)),
      profile_filter: normalizeProfileFilter(d.profile_filter),
    }
    if (data.douyin.crop === undefined) {
      data.douyin.crop = {}
    }
    return data
  }

  async function loadConfig(): Promise<boolean> {
    loading.value = true
    try {
      const data = await configApi.getConfig()
      config.value = normalizeDouyin(data)
      error.value = null
      return true
    } catch (e) {
      error.value = (e as Error)?.message || '加载配置失败'
      return false
    } finally {
      loading.value = false
    }
  }

  async function saveCurrentConfig(): Promise<boolean> {
    if (!config.value) return false
    saving.value = true
    try {
      await configApi.saveConfig(config.value)
      return true
    } catch (e) {
      error.value = (e as Error)?.message || '保存配置失败'
      return false
    } finally {
      saving.value = false
    }
  }

  return {
    config,
    loading,
    saving,
    error,
    loadConfig,
    saveCurrentConfig,
  }
})
