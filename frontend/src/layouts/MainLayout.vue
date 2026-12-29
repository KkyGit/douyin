<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  Monitor,
  Setting,
  Document,
  Histogram,
  HomeFilled,
  Tickets,
} from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import { User } from '@element-plus/icons-vue'
import { useAccountStore } from '@/stores/account'
import { useSystemStore } from '@/stores/system'
import { useTaskStore } from '@/stores/task'
import TerminalProgress from '@/components/TerminalProgress.vue'

const route = useRoute()
const router = useRouter()
const accountStore = useAccountStore()
const systemStore = useSystemStore()
const taskStore = useTaskStore()

const activeMenu = computed(() => route.path)
const accountInputRef = ref<{ focus?: () => void; select?: () => void } | null>(null)
const accountInput = ref(accountStore.account)

watch(
  () => accountStore.selectRequest,
  () => {
    accountInputRef.value?.focus?.()
    accountInputRef.value?.select?.()
  },
)

watch(
  () => accountStore.account,
  (value) => {
    accountInput.value = value
  },
)

onMounted(() => {
  systemStore.loadSystemInfo()
})

const pageTitles = computed<Record<string, string>>(() => ({
  '/': '控制台',
  '/config': '运行配置',
  '/monitor': '实时监控',
  '/logs': '实时日志',
  '/report': '数据报表',
  '/history': '私信历史',
  '/settings': '系统设置',
}))

const pageTitle = computed(() => pageTitles.value[route.path] ?? '控制台')

function handleSelect(index: string) {
  if (index !== route.path) router.push(index)
}

function commitAccount() {
  const value = accountInput.value.trim()
  if (!value) {
    if (accountStore.account) accountStore.clearAccount()
    return
  }
  if (value === accountStore.account) return
  if (accountStore.switchAccount(value)) {
    ElMessage.success(`已切换至 ${accountStore.account}`)
  }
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
        <span class="logo-text">抖音评论私信</span>
        <span class="logo-sub" v-if="systemStore.version">v{{ systemStore.version }}</span>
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
          <el-menu-item index="/logs">
            <el-icon><Tickets /></el-icon>
            <span>实时日志</span>
          </el-menu-item>
        </el-menu-item-group>

        <el-menu-item-group title="抖音管理">
          <el-menu-item index="/config">
            <el-icon><Setting /></el-icon>
            <span>运行配置</span>
          </el-menu-item>
          <el-menu-item index="/history">
            <el-icon><Document /></el-icon>
            <span>私信历史</span>
          </el-menu-item>
          <el-menu-item index="/report">
            <el-icon><Histogram /></el-icon>
            <span>数据报表</span>
          </el-menu-item>
        </el-menu-item-group>

        <!-- 系统设置菜单暂时隐藏，路由与页面保留，后续可恢复 -->
      </el-menu>
    </el-aside>
    <el-container>
      <el-header class="main-header">
        <div class="header-left">
          <span class="page-title">{{ pageTitle }}</span>
          <el-tag size="small" :type="systemStore.role === 'host' ? 'success' : 'info'">
            {{ systemStore.role === 'host' ? '主机汇总' : '从机视图' }}
          </el-tag>
        </div>
        <div class="header-account">
          <span class="header-account__label">当前账号</span>
          <el-input
            ref="accountInputRef"
            v-model="accountInput"
            :prefix-icon="User"
            placeholder="输入当前账号，回车生效"
            size="small"
            class="header-account__select"
            @keyup.enter="commitAccount"
            @blur="commitAccount"
          />
        </div>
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
.main-menu :deep(.el-menu-item-group__title) {
  color: #6e7681;
  font-size: 12px;
  padding: 12px 0 4px 20px;
}
.main-header {
  background-color: #fff;
  border-bottom: 1px solid #ebeef5;
  display: flex;
  align-items: center;
  justify-content: space-between;
  height: 56px;
  padding: 0 24px;
}
.header-left {
  display: flex;
  align-items: center;
  gap: 10px;
}
.page-title {
  font-size: 16px;
  font-weight: 600;
  color: #303133;
}
.header-account {
  display: flex;
  align-items: center;
  gap: 8px;
}
.header-account__label {
  font-size: 13px;
  color: #909399;
}
.header-account__select {
  width: 220px;
}
.main-content {
  background-color: var(--bg-color, #f5f7fa);
  padding: 20px;
  overflow-y: auto;
}
</style>
