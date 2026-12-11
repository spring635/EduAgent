<template>
  <article class="citation-card">
    <header><strong>{{ citation.source_label || citation.document_title }}</strong><span v-if="citation.heading">{{ citation.heading }}</span></header>
    <p>{{ citation.excerpt }}</p>
    <footer v-if="citation.knowledge_base_version">知识库版本：{{ citation.knowledge_base_version }}</footer>
  </article>
</template>

<script setup lang="ts">
import type { TutorCitation } from '@/api/tutor'
defineProps<{ citation: TutorCitation }>()
</script>

<style scoped>
.citation-card { padding: 11px; border: 1px solid #dce8f4; border-radius: 9px; background: #fff; }
.citation-card header { display: flex; flex-wrap: wrap; gap: 6px 10px; color: #1b477a; font-size: 13px; }
.citation-card header span, .citation-card footer { color: #75839a; font-size: 12px; }
.citation-card p { margin: 7px 0; color: #536379; font-size: 13px; line-height: 1.6; white-space: pre-wrap; }
</style>
