<template>
  <span
    class="status-tag"
    :class="tone"
  ><span
    class="dot"
    aria-hidden="true"
  />{{ label }}</span>
</template>

<script setup lang="ts">
import { computed } from 'vue'

const props = defineProps<{ value?: string | boolean | null; fallback?: string }>()
const text = computed(() => {
  if (props.value === true) return '是'
  if (props.value === false) return '否'
  return props.value ? String(props.value) : props.fallback || '不可用'
})
const label = computed(() => text.value.replace(/_/g, ' '))
const tone = computed(() => {
  const value = text.value.toLowerCase()
  if (/(fail|blocked|error|disabled|rejected|cancelled|不可用|失败|阻塞)/.test(value)) return 'danger'
  if (/(warn|partial|pending|running|unknown|warning|未验证|不完整)/.test(value)) return 'warning'
  if (/(pass|active|success|available|verified|completed|enabled|通过|可用)/.test(value)) return 'success'
  return 'neutral'
})
</script>

<style scoped lang="scss">
.status-tag { display:inline-flex; align-items:center; gap:6px; max-width:100%; padding:4px 8px; border:1px solid currentColor; border-radius:999px; font-size:12px; line-height:1; font-weight:650; white-space:nowrap; text-transform:none; }
.dot { width:6px; height:6px; flex:0 0 6px; border-radius:50%; background:currentColor; }
.success { color:#0a765a; background:#effaf5; }.warning { color:#9b6500; background:#fff8e7; }.danger { color:#b42318; background:#fff3f2; }.neutral { color:#526579; background:#f5f8fb; }
</style>
