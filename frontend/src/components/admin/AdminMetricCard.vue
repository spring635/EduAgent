<template>
  <article
    class="metric-card"
    :class="{ unavailable: metric.availability === 'unavailable' }"
  >
    <p>{{ metric.label }}</p>
    <strong>{{ value }}</strong>
    <span
      v-if="metric.unit"
      class="unit"
    >{{ metric.unit }}</span>
    <small v-if="metric.reason_code">{{ metric.reason_code }}</small>
  </article>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import type { AdminMetric } from '@/api/admin/types'

const props = defineProps<{ metric: AdminMetric }>()
const value = computed(() => props.metric.value === null || props.metric.value === undefined ? '—' : String(props.metric.value))
</script>

<style scoped lang="scss">
.metric-card { min-height:122px; padding:18px; border:1px solid #dce6f1; border-radius:14px; background:#fff; box-shadow:0 8px 24px rgba(28,56,93,.045); position:relative; overflow:hidden; }
.metric-card::before { content:''; position:absolute; top:0; left:0; width:42px; height:3px; background:#0058be; }.metric-card.unavailable::before { background:#8d9bad; }
p { margin:0 0 15px; color:#617289; font-size:13px; }.metric-card strong { color:#112946; font-size:28px; letter-spacing:-.04em; }.unit { margin-left:5px; color:#738297; font-size:12px; }.metric-card small { display:block; margin-top:7px; color:#8a6d2a; font-size:11px; }
</style>
