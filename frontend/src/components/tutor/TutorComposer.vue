<template>
  <form class="composer" @submit.prevent="submit">
    <el-input
      v-model="question"
      type="textarea"
      :autosize="{ minRows: 3, maxRows: 6 }"
      :maxlength="2000"
      show-word-limit
      :disabled="disabled"
      placeholder="例如：当前章节中的检索与生成分别解决什么问题？"
    />
    <div class="composer__footer">
      <span>回答会显示知识依据、来源和执行状态。</span>
      <el-button type="primary" native-type="submit" :loading="sending" :disabled="disabled || !question.trim()">发送问题</el-button>
    </div>
  </form>
</template>

<script setup lang="ts">
import { ref } from 'vue'

const props = defineProps<{ disabled?: boolean; sending?: boolean }>()
const emit = defineEmits<{ send: [question: string] }>()
const question = ref('')

function submit() {
  const value = question.value.trim()
  if (!value || props.disabled || props.sending) return
  emit('send', value)
  question.value = ''
}
</script>

<style scoped>
.composer { display: grid; gap: 10px; }
.composer__footer { display: flex; align-items: center; justify-content: space-between; gap: 12px; color: #718096; font-size: 12px; }
@media (max-width: 640px) { .composer__footer { align-items: flex-end; flex-direction: column; } }
</style>
