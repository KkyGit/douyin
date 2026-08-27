<script setup lang="ts">
import { computed } from 'vue'
import type { Component } from 'vue'

interface Props {
  title: string
  value: number | string
  icon?: Component
  color?: string
  suffix?: string
  loading?: boolean
}

const props = withDefaults(defineProps<Props>(), {
  color: '#409eff',
  suffix: '',
  loading: false,
})

const isZero = computed(() => {
  const v = props.value
  if (typeof v === 'number') return v === 0
  return v === '0' || v === ''
})

const displayValue = computed(() => {
  if (typeof props.value === 'number') return props.value.toLocaleString()
  return props.value
})

const iconBg = computed(() => props.color + '20')
</script>

<template>
  <el-card shadow="hover" class="stat-card">
    <el-skeleton :loading="loading" animated :rows="2">
      <div class="stat-card__inner">
        <div class="stat-card__left">
          <div class="stat-card__title">{{ title }}</div>
          <div
            class="stat-card__value"
            :class="{ 'is-zero': isZero }"
            :style="{ color: isZero ? undefined : color }"
          >
            {{ displayValue }}<span v-if="suffix" class="stat-card__suffix">{{ suffix }}</span>
          </div>
        </div>
        <div
          v-if="icon"
          class="stat-card__icon"
          :style="{ backgroundColor: iconBg, color }"
        >
          <el-icon :size="26"><component :is="icon" /></el-icon>
        </div>
      </div>
    </el-skeleton>
  </el-card>
</template>

<style scoped>
.stat-card {
  height: 100%;
}
.stat-card__inner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
.stat-card__left {
  flex: 1;
  min-width: 0;
}
.stat-card__title {
  font-size: 14px;
  color: #909399;
  margin-bottom: 8px;
  line-height: 1.4;
}
.stat-card__value {
  font-size: 28px;
  font-weight: 700;
  line-height: 1.2;
  word-break: break-all;
}
.stat-card__value.is-zero {
  color: #c0c4cc !important;
}
.stat-card__suffix {
  font-size: 14px;
  font-weight: 400;
  margin-left: 4px;
  color: #909399;
}
.stat-card__icon {
  width: 56px;
  height: 56px;
  border-radius: 50%;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}
</style>
