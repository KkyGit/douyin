<script setup lang="ts">
import { Delete, Plus } from '@element-plus/icons-vue'
import type { Keyword } from '@/api/types'

const props = defineProps<{
  title: string
  mode: 'positive' | 'negative'
}>()

const model = defineModel<Keyword[]>({ required: true })

function addRow() {
  const defaultMode: NonNullable<Keyword['mode']> = props.mode === 'positive' ? 'boost' : 'penalty'
  const defaultWeight = props.mode === 'positive' ? 5 : -5
  model.value.push({ keyword: '', weight: defaultWeight, mode: defaultMode })
}

function removeRow(index: number) {
  model.value.splice(index, 1)
}
</script>

<template>
  <div class="keyword-editor">
    <el-table :data="model" border stripe>
      <el-table-column label="关键词" min-width="220">
        <template #default="{ row }">
          <el-input v-model="row.keyword" placeholder="输入关键词" clearable />
        </template>
      </el-table-column>
      <el-table-column label="权重" width="180" align="center">
        <template #default="{ row }">
          <el-input-number
            v-model="row.weight"
            :min="mode === 'negative' ? -20 : 1"
            :max="20"
            :step="1"
            :disabled="mode === 'negative' && row.mode === 'exclude'"
            controls-position="right"
          />
        </template>
      </el-table-column>
      <el-table-column v-if="mode === 'negative'" label="模式" width="170">
        <template #default="{ row }">
          <el-select v-model="row.mode" placeholder="选择模式">
            <el-option label="降权 (penalty)" value="penalty" />
            <el-option label="排除 (exclude)" value="exclude" />
          </el-select>
        </template>
      </el-table-column>
      <el-table-column label="操作" width="90" align="center">
        <template #default="{ $index }">
          <el-button
            type="danger"
            :icon="Delete"
            circle
            size="small"
            @click="removeRow($index)"
          />
        </template>
      </el-table-column>
      <template #empty>
        <el-empty description="暂无关键词，点击下方按钮添加" />
      </template>
    </el-table>
    <div class="add-row">
      <el-button type="primary" plain :icon="Plus" @click="addRow">添加关键词</el-button>
    </div>
  </div>
</template>

<style scoped>
.keyword-editor {
  width: 100%;
}
.add-row {
  margin-top: 12px;
}
</style>
