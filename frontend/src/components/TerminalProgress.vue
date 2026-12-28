<script setup lang="ts">
import { computed, ref, watch, nextTick } from 'vue'
import { useTaskStore } from '@/stores/task'

const taskStore = useTaskStore()
const terminalRef = ref<HTMLElement | null>(null)

// 评论处理计划：识别后立即显示，运行过程实时更新状态
const planItems = computed(() => taskStore.plan)

const STATUS_META: Record<string, { icon: string; cls: string; label: string }> = {
  pending: { icon: '⏳', cls: 'st-pending', label: '待处理' },
  applying: { icon: '⏺', cls: 'st-applying', label: '处理中' },
  clicked: { icon: '⏺', cls: 'st-applying', label: '已点头像' },
  applied: { icon: '✓', cls: 'st-applied', label: '已私信' },
  sent: { icon: '✓', cls: 'st-applied', label: '已私信' },
  skipped: { icon: '⏭', cls: 'st-skipped', label: '跳过' },
  failed: { icon: '✗', cls: 'st-failed', label: '失败' },
}

function planMeta(status: string) {
  return STATUS_META[status] || STATUS_META.pending
}

// 监听 stepLog 变化，自动滚动到底部
watch(
  () => taskStore.stepLog.length,
  async () => {
    await nextTick()
    if (terminalRef.value) {
      terminalRef.value.scrollTop = terminalRef.value.scrollHeight
    }
  },
)
</script>

<template>
  <!-- 悬浮窗模式：填满整个小窗口，红点 = 停止任务 + 恢复窗口 -->
  <div v-if="taskStore.floating" class="terminal-floating">
    <div class="terminal-header">
      <span class="terminal-dot red clickable" @click="taskStore.stopAndExit()" title="停止任务并恢复窗口" />
      <span class="terminal-dot yellow" />
      <span class="terminal-dot green" />
      <span class="terminal-title">douyin-dm @ comments ~ %</span>
      <span class="terminal-status" v-if="taskStore.isRunning">
        <span class="blink">▋</span> RUNNING
      </span>
      <span class="terminal-status done" v-else-if="taskStore.isCompleted">DONE</span>
    </div>
    <!-- 本轮评论处理列表：识别后立即列出，状态实时刷新 -->
    <div v-if="planItems.length" class="plan-board">
      <div class="plan-head">本轮评论 {{ planItems.length }} 条</div>
      <div
        v-for="(p, i) in planItems"
        :key="`${p.username}-${i}`"
        class="plan-item"
        :class="planMeta(p.status).cls"
      >
        <span class="plan-icon">{{ planMeta(p.status).icon }}</span>
        <span class="plan-name" :title="p.username">{{ p.username }}</span>
        <span class="plan-status">{{ planMeta(p.status).label }}</span>
        <span class="plan-reason" v-if="p.status === 'skipped' || p.status === 'failed'">{{ p.reason }}</span>
      </div>
    </div>
    <div class="terminal-body" ref="terminalRef">
      <div
        v-for="(entry, idx) in taskStore.stepLog"
        :key="idx"
        class="terminal-line"
      >
        <span class="line-time">[{{ entry.time }}]</span>
        <span class="line-arrow">→</span>
        <span class="line-step">{{ entry.step }}</span>
      </div>
      <div class="terminal-cursor" v-if="taskStore.isRunning">
        <span class="blink">$</span> <span class="hint">waiting for next step...</span>
      </div>
      <div class="terminal-cursor" v-else>
        <span class="hint">点击红色按钮恢复完整窗口</span>
      </div>
    </div>
  </div>
</template>

<style scoped>
/* ===== 悬浮窗模式：填满整个小窗口 ===== */
.terminal-floating {
  position: fixed;
  top: 0;
  left: 0;
  width: 100vw;
  height: 100vh;
  z-index: 9999;
  background: #0d1117;
  border: none;
  border-radius: 0;
  overflow: hidden;
  font-family: 'Cascadia Code', 'Fira Code', 'Consolas', 'Courier New', monospace;
  font-size: 13px;
  line-height: 1.6;
  box-shadow: none;
  display: flex;
  flex-direction: column;
}

.terminal-floating .terminal-body {
  flex: 1;
  max-height: none;
  overflow-y: auto;
}

/* ===== 本轮评论处理列表 ===== */
.plan-board {
  flex-shrink: 0;
  max-height: 40vh;
  overflow-y: auto;
  padding: 6px 12px 8px;
  background: #0a0e14;
  border-bottom: 1px solid #30363d;
}

.plan-board::-webkit-scrollbar {
  width: 6px;
}

.plan-board::-webkit-scrollbar-thumb {
  background: #30363d;
  border-radius: 3px;
}

.plan-head {
  color: #58a6ff;
  font-size: 12px;
  font-weight: 600;
  padding-bottom: 4px;
}

.plan-item {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 1px 0;
  font-size: 12px;
  line-height: 1.5;
}

.plan-icon {
  flex-shrink: 0;
  width: 14px;
  text-align: center;
}

.plan-name {
  color: #c9d1d9;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  flex: 1;
  min-width: 0;
}

.plan-status {
  flex-shrink: 0;
  color: #8b949e;
  font-size: 11px;
}

.plan-reason {
  flex-shrink: 0;
  color: #6e7681;
  font-size: 11px;
  max-width: 110px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

/* 状态着色 */
.plan-item.st-applying .plan-icon { color: #ffbd2e; }
.plan-item.st-applying .plan-name { color: #ffbd2e; }
.plan-item.st-applied .plan-icon { color: #27c93f; }
.plan-item.st-applied .plan-name { color: #7ee787; }
.plan-item.st-skipped { opacity: 0.6; }
.plan-item.st-failed .plan-icon { color: #ff5f56; }
.plan-item.st-failed .plan-name { color: #ff8b88; }

.terminal-header {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 8px 12px;
  background: #161b22;
  border-bottom: 1px solid #30363d;
}

.terminal-dot {
  width: 12px;
  height: 12px;
  border-radius: 50%;
  display: inline-block;
  flex-shrink: 0;
}

.terminal-dot.red { background: #ff5f56; }
.terminal-dot.yellow { background: #ffbd2e; }
.terminal-dot.green { background: #27c93f; }

.terminal-dot.clickable {
  cursor: pointer;
  transition: filter 0.15s;
}

.terminal-dot.clickable:hover {
  filter: brightness(1.3);
}

.terminal-title {
  margin-left: 8px;
  color: #8b949e;
  font-size: 12px;
}

.terminal-status {
  margin-left: auto;
  color: #27c93f;
  font-weight: 600;
  font-size: 12px;
}

.terminal-status.done {
  color: #8b949e;
}

.terminal-body {
  padding: 12px 16px;
  max-height: 200px;
  overflow-y: auto;
  color: #c9d1d9;
}

.terminal-body::-webkit-scrollbar {
  width: 6px;
}

.terminal-body::-webkit-scrollbar-track {
  background: #0d1117;
}

.terminal-body::-webkit-scrollbar-thumb {
  background: #30363d;
  border-radius: 3px;
}

.terminal-line {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 2px 0;
}

.line-time {
  color: #6e7681;
  flex-shrink: 0;
}

.line-arrow {
  color: #58a6ff;
  flex-shrink: 0;
}

.line-step {
  color: #7ee787;
  word-break: break-all;
}

.terminal-cursor {
  padding-top: 4px;
  color: #58a6ff;
}

.terminal-cursor .hint {
  color: #6e7681;
  font-style: italic;
}

.blink {
  animation: blink 1s step-end infinite;
}

@keyframes blink {
  0%, 50% { opacity: 1; }
  51%, 100% { opacity: 0; }
}
</style>
