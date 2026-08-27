<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  Monitor,
  Setting,
  DataBoard,
  Document,
  Histogram,
  HomeFilled,
} from '@element-plus/icons-vue'
import { api } from '@/api/index'
import { useTaskStore } from '@/stores/task'
import TerminalProgress from '@/components/TerminalProgress.vue'

const route = useRoute()
const router = useRouter()
const taskStore = useTaskStore()

// default-active 用 fullPath（含 query），保证「投递配置」子菜单项能精确高亮
const activeMenu = computed(() => route.fullPath)
const appVersion = ref('')

onMounted(async () => {
  try {
    const data = await api.get<{ version: string }>('/health')
    appVersion.value = data.version
  } catch {
    appVersion.value = ''
  }
})

// 投递配置的子菜单（el-sub-menu 内嵌，与 Config.vue 折叠抽屉一一对应）
const configSections = [
  { sec: 'preset',    label: '预设方向' },
  { sec: 'keywords',  label: '关键词配置' },
  { sec: 'score',     label: '评分参数' },
  { sec: 'delivery',  label: '投递参数' },
  { sec: 'jobtype',   label: '职位类型' },
  { sec: 'city',      label: '期望城市' },
  { sec: 'salary',    label: '薪资过滤' },
]

const pageTitles = computed<Record<string, string>>(() => ({
  '/': '控制台',
  '/config': '投递配置',
  '/monitor': '实时监控',
  '/report': 'BI 报表',
  '/history': '投递历史',
  '/settings': '系统设置',
}))

const pageTitle = computed(() => {
  if (route.path === '/config') {
    const sec = route.query.sec as string | undefined
    const sub = configSections.find((s) => s.sec === sec)
    return sub ? `投递配置 · ${sub.label}` : '投递配置'
  }
  return pageTitles.value[route.path] ?? '控制台'
})

function handleSelect(index: string) {
  if (index !== route.fullPath) router.push(index)
}
</script>

<template>
  <!-- 悬浮窗模式：只显示终端组件，隐藏所有其他内容 -->
  <div v-if="taskStore.floating" class="floating-mode">
    <TerminalProgress />
  </div>

  <!-- 正常模式：完整布局 -->
  <el-container v-else class="main-layout">
    <el-aside width="220px" class="main-aside">
      <div class="logo">
        <span class="logo-text">Boss 自动投递</span>
        <span class="logo-sub" v-if="appVersion">v{{ appVersion }}</span>
      </div>
      <el-menu
        :default-active="activeMenu"
        :collapse="false"
        class="main-menu"
        background-color="#001529"
        text-color="#cfd3dc"
        active-text-color="#409eff"
        @select="handleSelect"
      >
        <el-menu-item-group title="总览">
          <el-menu-item index="/">
            <el-icon><HomeFilled /></el-icon>
            <span>控制台</span>
          </el-menu-item>
          <el-menu-item index="/monitor">
            <el-icon><Monitor /></el-icon>
            <span>实时监控</span>
          </el-menu-item>
        </el-menu-item-group>

        <el-menu-item-group title="投递管理">
          <el-sub-menu index="/config">
            <template #title>
              <el-icon><Setting /></el-icon>
              <span>投递配置</span>
            </template>
            <el-menu-item
              v-for="s in configSections"
              :key="s.sec"
              :index="`/config?sec=${s.sec}`"
            >
              {{ s.label }}
            </el-menu-item>
          </el-sub-menu>
          <el-menu-item index="/history">
            <el-icon><Document /></el-icon>
            <span>投递历史</span>
          </el-menu-item>
          <el-menu-item index="/report">
            <el-icon><Histogram /></el-icon>
            <span>BI 报表</span>
          </el-menu-item>
        </el-menu-item-group>

        <el-menu-item-group title="系统">
          <el-menu-item index="/settings">
            <el-icon><DataBoard /></el-icon>
            <span>系统设置</span>
          </el-menu-item>
        </el-menu-item-group>
      </el-menu>
    </el-aside>
    <el-container>
      <el-header class="main-header">
        <span class="page-title">{{ pageTitle }}</span>
      </el-header>
      <el-main class="main-content">
        <slot />
      </el-main>
    </el-container>
  </el-container>
</template>

<style scoped>
.floating-mode {
  height: 100vh;
  overflow: hidden;
}
.main-layout {
  height: 100vh;
}
.main-aside {
  background-color: #001529;
  color: #fff;
  display: flex;
  flex-direction: column;
}
.logo {
  height: 56px;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  border-bottom: 1px solid rgba(255, 255, 255, 0.08);
  gap: 2px;
}
.logo-text {
  font-size: 16px;
  font-weight: 600;
  color: #fff;
}
.logo-sub {
  font-size: 11px;
  color: #6e7681;
}
.main-menu {
  flex: 1;
  border-right: none;
}
/* el-sub-menu 深色主题覆盖（官方默认样式面向浅色） */
.main-menu :deep(.el-menu-item-group__title) {
  color: #6e7681;
  font-size: 12px;
  padding: 12px 0 4px 20px;
}
.main-menu :deep(.el-sub-menu .el-sub-menu__title) {
  background-color: #001529;
  color: #cfd3dc;
}
.main-menu :deep(.el-sub-menu .el-sub-menu__title:hover) {
  background-color: #16283f;
}
.main-menu :deep(.el-sub-menu .el-menu) {
  background-color: #000c17 !important;
}
.main-menu :deep(.el-sub-menu .el-menu .el-menu-item) {
  background-color: #000c17;
  min-width: auto;
  font-size: 13px;
}
.main-menu :deep(.el-sub-menu .el-menu .el-menu-item:hover) {
  background-color: #16283f;
}
.main-menu :deep(.el-sub-menu .el-menu .el-menu-item.is-active) {
  background-color: #409eff !important;
  color: #fff;
}
.main-header {
  background-color: #fff;
  border-bottom: 1px solid #ebeef5;
  display: flex;
  align-items: center;
  height: 56px;
  padding: 0 24px;
}
.page-title {
  font-size: 16px;
  font-weight: 600;
  color: #303133;
}
.main-content {
  background-color: var(--bg-color, #f5f7fa);
  padding: 20px;
  overflow-y: auto;
}
</style>
