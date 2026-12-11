<template>
  <section class="evidence-panel">
    <div class="section-heading">
      <p>证据投影</p><span>仅展示已持久化、安全字段</span>
    </div>
    <div class="evidence-grid">
      <article
        v-for="section in sections"
        :key="section.key"
        class="evidence-card"
      >
        <div class="card-head">
          <strong>{{ section.label }}</strong><AdminStatusTag :value="section.availability" />
        </div>
        <p
          v-if="section.reason"
          class="reason"
        >
          {{ section.reason }}
        </p>
        <ul v-if="section.items.length">
          <li
            v-for="item in section.items"
            :key="item"
          >
            {{ item }}
          </li>
        </ul>
        <p
          v-else
          class="empty-copy"
        >
          {{ section.availability === 'unavailable' ? '当前无可读取投影。' : '当前没有可安全展示的引用。' }}
        </p>
      </article>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import type { AdminEvidenceProjection } from '@/api/admin/types'
import AdminStatusTag from './AdminStatusTag.vue'

const props = defineProps<{ evidence?: AdminEvidenceProjection | null }>()
const sections = computed(() => {
  const retrieval = props.evidence?.retrieval
  const bundle = props.evidence?.knowledge_bundle
  const sidecar = props.evidence?.evidence_sidecar
  return [
    { key: 'retrieval', label: '检索候选', availability: retrieval?.availability || 'unavailable', reason: retrieval?.reason_code || '', items: retrieval?.data?.retrieved_chunks?.map((item) => item.chunk_id) || [] },
    { key: 'bundle', label: '知识包 used_chunks', availability: bundle?.availability || 'unavailable', reason: bundle?.reason_code || '', items: bundle?.data?.used_chunks?.map((item) => `${item.chunk_id}${item.verification_status ? ` · ${item.verification_status}` : ''}`) || [] },
    { key: 'sidecar', label: '证据 Sidecar', availability: sidecar?.availability || 'unavailable', reason: sidecar?.reason_code || '', items: sidecar?.data?.actual_used_refs || [] },
  ]
})
</script>

<style scoped lang="scss">
.evidence-panel { margin-top:20px; padding:18px; border:1px solid #dce6f1; border-radius:14px; background:#fff; }.section-heading { display:flex; justify-content:space-between; align-items:baseline; margin-bottom:14px; }.section-heading p { margin:0; color:#1c3551; font-weight:700; }.section-heading span { color:#7c8b9d; font-size:12px; }.evidence-grid { display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:12px; }.evidence-card { min-height:112px; padding:13px; border:1px solid #e3ebf3; background:#f9fbfd; }.card-head { display:flex; justify-content:space-between; align-items:center; gap:8px; }.card-head strong { color:#304963; font-size:13px; }.reason,.empty-copy { margin:10px 0 0; color:#78889a; font-size:12px; line-height:1.55; }.evidence-card ul { margin:10px 0 0; padding-left:17px; color:#4b6178; font-size:12px; line-height:1.65; }
</style>
