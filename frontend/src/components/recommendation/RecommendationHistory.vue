<template>
  <section class="recommendation-history">
    <el-skeleton v-if="loading" :rows="4" animated />
    <p v-else-if="!events.length" class="recommendation-history__empty">尚无可显示的推荐动作历史。</p>
    <ol v-else>
      <li v-for="event in events" :key="event.id"><strong>{{ event.event_type }}</strong><span>{{ event.reason || '无额外原因' }}</span><time>{{ formatDate(event.created_at) }}</time></li>
    </ol>
  </section>
</template>

<script setup lang="ts">
import type { Task7DecisionEvent } from '@/api/learning'
defineProps<{ events: Task7DecisionEvent[]; loading?: boolean }>()
function formatDate(value: string) { const date = new Date(value); return Number.isNaN(date.getTime()) ? value : date.toLocaleString('zh-CN', { hour12: false }) }
</script>

<style scoped>
.recommendation-history__empty { margin: 0; color: #718096; font-size: 13px; }.recommendation-history ol { display: grid; gap: 10px; margin: 0; padding: 0; list-style: none; }.recommendation-history li { display: grid; gap: 4px; padding-left: 12px; border-left: 3px solid #9bc1ee; }.recommendation-history strong { color: #2c527d; font-size: 13px; }.recommendation-history span, .recommendation-history time { color: #718096; font-size: 12px; }
</style>
