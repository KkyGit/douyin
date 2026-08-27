<script setup lang="ts">
import { ref, onMounted } from 'vue'
import MainLayout from '@/layouts/MainLayout.vue'
import OnboardingGuide from '@/components/OnboardingGuide.vue'
import StartupNotice from '@/components/StartupNotice.vue'
import { getCalibrateStatus } from '@/api/calibrate'

const showGuide = ref(false)
const showStartupNotice = ref(false)

onMounted(async () => {
  // 应用启动时弹出浏览器检测与登录提示
  showStartupNotice.value = true

  // 检查是否已校准
  const localStatus = localStorage.getItem('boss_auto_calibrated')
  if (localStatus === 'true') return // 已通过前端校准

  // 检查后端是否已有校准配置
  try {
    const status = await getCalibrateStatus()
    if (status.calibrated) {
      localStorage.setItem('boss_auto_calibrated', 'true')
      return
    }
  } catch {
    // 后端未启动或不可达，不弹引导
    return
  }

  // 未校准 + 用户未跳过 → 弹出引导
  if (localStatus !== 'skip') {
    showGuide.value = true
  }
})
</script>

<template>
  <MainLayout>
    <router-view />
  </MainLayout>
  <StartupNotice v-model="showStartupNotice" />
  <OnboardingGuide v-model="showGuide" />
</template>
