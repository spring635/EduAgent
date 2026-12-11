<template><div class="wrong-answer-filters"><el-input-number :model-value="courseId" :min="1" placeholder="课程 ID" @update:model-value="$emit('update:courseId', $event || undefined)" /><el-input :model-value="knowledgeTag" placeholder="知识点标签" clearable @update:model-value="$emit('update:knowledgeTag', $event)" /><el-select :model-value="status" clearable placeholder="全部状态" @update:model-value="$emit('update:status', $event)"><el-option label="未复习" value="unreviewed" /><el-option label="复习中" value="reviewing" /><el-option label="已掌握" value="mastered" /></el-select><el-button @click="$emit('filter')">筛选</el-button></div></template>
<script setup lang="ts">
import type { WrongAnswer } from '@/api/learning'
defineProps<{ courseId?: number; knowledgeTag: string; status?: WrongAnswer['status'] }>()
defineEmits<{
  (event: 'update:courseId', value: number | undefined): void
  (event: 'update:knowledgeTag', value: string): void
  (event: 'update:status', value: WrongAnswer['status'] | undefined): void
  (event: 'filter'): void
}>()
</script>
<style scoped>.wrong-answer-filters { display:flex; flex-wrap:wrap; gap:10px; }.wrong-answer-filters :deep(.el-input),.wrong-answer-filters :deep(.el-input-number),.wrong-answer-filters :deep(.el-select) { width:180px; }</style>
