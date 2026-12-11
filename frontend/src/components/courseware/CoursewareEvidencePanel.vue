<template>
  <aside
    class="courseware-evidence"
    :class="`courseware-evidence--${statusTone}`"
    data-testid="courseware-evidence-panel"
    aria-labelledby="courseware-evidence-title"
  >
    <header class="courseware-evidence__header">
      <div>
        <p class="courseware-evidence__eyebrow">
          当前页证据
        </p>
        <h2 id="courseware-evidence-title">
          知识来源与覆盖情况
        </h2>
      </div>
      <span
        class="courseware-evidence__status"
        data-testid="courseware-evidence-slide-status"
      >
        {{ statusLabel }}
      </span>
    </header>

    <p
      class="courseware-evidence__description"
      role="status"
    >
      {{ statusDescription }}
    </p>

    <section
      v-if="verifiedCitations.length > 0"
      class="courseware-evidence__sources"
      aria-label="已核验知识来源"
    >
      <article
        v-for="(citation, index) in verifiedCitations"
        :key="`${citation.chunk_id}:${citation.chunk_version}`"
        class="courseware-evidence__source"
        data-testid="courseware-evidence-citation"
      >
        <div class="courseware-evidence__source-heading">
          <span>来源 {{ index + 1 }}</span>
          <strong>已核验</strong>
        </div>
        <h3>{{ citation.document_title }}</h3>
        <p class="courseware-evidence__section">
          {{ citation.heading }}
        </p>
        <blockquote>{{ citation.excerpt }}</blockquote>
        <p class="courseware-evidence__path">
          {{ citation.source_path }}
        </p>
      </article>
    </section>

    <section
      v-if="visibleMissingPoints.length > 0"
      class="courseware-evidence__missing"
      data-testid="courseware-evidence-missing-points"
      aria-label="缺少知识依据的要点"
    >
      <h3>仍需补充依据</h3>
      <ul>
        <li
          v-for="point in visibleMissingPoints"
          :key="point"
        >
          {{ point }}
        </li>
      </ul>
    </section>
  </aside>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import type {
  CoursewareEvidenceCitation,
  CoursewareEvidenceOverlay,
  CoursewareEvidenceStatus,
} from '@/api/course'

const props = defineProps<{
  evidence: CoursewareEvidenceOverlay
  slideId: string
}>()

const COVERAGE_STATUSES: ReadonlySet<CoursewareEvidenceStatus> = new Set([
  'supported',
  'partially_supported',
  'knowledge_insufficient',
])

const STATUS_LABELS: Record<CoursewareEvidenceStatus, string> = {
  supported: '证据已核验',
  partially_supported: '部分依据待补充',
  knowledge_insufficient: '知识依据不足',
  not_available: '本页暂无证据',
  unverified: '证据尚未核验',
  isolated: '历史证据已隔离',
  tampered: '证据完整性异常',
  missing: '证据记录缺失',
}

const STATUS_DESCRIPTIONS: Record<CoursewareEvidenceStatus, string> = {
  supported: '本页引用均来自已核验的知识库片段。',
  partially_supported: '本页已有可核验来源，但仍有知识点缺少依据。',
  knowledge_insufficient: '当前没有可展示的已核验引用，请留意下方仍需补充依据的知识点。',
  not_available: '当前页没有精确匹配到可展示的证据记录。',
  unverified: '证据尚未通过核验，引用与摘录已安全隐藏。',
  isolated: '历史证据已被隔离，不会展示或替换为其它来源。',
  tampered: '检测到证据完整性异常，引用、摘录和证据文本已安全隐藏。',
  missing: '课程要求的证据记录缺失，当前不会展示替代来源。',
}

const currentEvidence = computed(() => {
  if (!COVERAGE_STATUSES.has(props.evidence.status)) return null
  return props.evidence.slides.find((slide) => slide.slide_id === props.slideId) ?? null
})

const visibleStatus = computed<CoursewareEvidenceStatus>(() => {
  if (!COVERAGE_STATUSES.has(props.evidence.status)) return props.evidence.status
  return currentEvidence.value?.status ?? 'not_available'
})

const statusLabel = computed(() => STATUS_LABELS[visibleStatus.value])
const statusDescription = computed(() => STATUS_DESCRIPTIONS[visibleStatus.value])
const statusTone = computed(() => {
  if (visibleStatus.value === 'supported') return 'verified'
  if (
    visibleStatus.value === 'partially_supported'
    || visibleStatus.value === 'knowledge_insufficient'
  ) {
    return 'attention'
  }
  if (visibleStatus.value === 'tampered') return 'critical'
  return 'neutral'
})

const verifiedCitations = computed<CoursewareEvidenceCitation[]>(() => {
  if (
    visibleStatus.value !== 'supported'
    && visibleStatus.value !== 'partially_supported'
  ) {
    return []
  }
  return (currentEvidence.value?.citations ?? []).filter(
    (citation) => citation.verification_status === 'verified',
  )
})

const visibleMissingPoints = computed(() => {
  if (
    visibleStatus.value !== 'partially_supported'
    && visibleStatus.value !== 'knowledge_insufficient'
  ) {
    return []
  }
  return currentEvidence.value?.missing_points ?? []
})
</script>

<style scoped lang="scss">
.courseware-evidence {
  --evidence-accent: #416177;
  --evidence-soft: rgba(65, 97, 119, 0.1);
  --evidence-border: rgba(65, 97, 119, 0.25);

  display: grid;
  gap: 14px;
  padding: 18px;
  border: 1px solid var(--evidence-border);
  border-left: 4px solid var(--evidence-accent);
  border-radius: 8px;
  background: rgba(255, 255, 255, 0.94);
  box-shadow: var(--shadow-user-card);
}

.courseware-evidence--verified {
  --evidence-accent: #167565;
  --evidence-soft: rgba(22, 117, 101, 0.1);
  --evidence-border: rgba(22, 117, 101, 0.24);
}

.courseware-evidence--attention {
  --evidence-accent: #9a651c;
  --evidence-soft: rgba(194, 135, 47, 0.13);
  --evidence-border: rgba(154, 101, 28, 0.25);
}

.courseware-evidence--critical {
  --evidence-accent: #a33f3f;
  --evidence-soft: rgba(163, 63, 63, 0.1);
  --evidence-border: rgba(163, 63, 63, 0.25);
}

.courseware-evidence__header,
.courseware-evidence__source-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
}

.courseware-evidence__eyebrow {
  margin: 0 0 3px;
  color: var(--evidence-accent);
  font-size: 12px;
  font-weight: 800;
  letter-spacing: 0.1em;
}

.courseware-evidence__header h2 {
  margin: 0;
  color: #17324d;
  font-size: 17px;
}

.courseware-evidence__status {
  flex: 0 0 auto;
  padding: 6px 11px;
  border: 1px solid var(--evidence-border);
  border-radius: 999px;
  background: var(--evidence-soft);
  color: var(--evidence-accent);
  font-size: 13px;
  font-weight: 800;
}

.courseware-evidence__description {
  margin: 0;
  color: var(--text-secondary);
  line-height: 1.65;
}

.courseware-evidence__sources {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.courseware-evidence__source {
  min-width: 0;
  padding: 14px;
  border: 1px solid rgba(221, 231, 248, 0.96);
  border-radius: 8px;
  background: #f9fbfd;
}

.courseware-evidence__source-heading span,
.courseware-evidence__source-heading strong {
  color: #5d7084;
  font-size: 12px;
}

.courseware-evidence__source-heading strong {
  color: #167565;
}

.courseware-evidence__source h3 {
  margin: 10px 0 2px;
  color: #17324d;
  font-size: 15px;
  line-height: 1.45;
}

.courseware-evidence__section,
.courseware-evidence__path {
  margin: 0;
  color: #5d7084;
  font-size: 13px;
}

.courseware-evidence__source blockquote {
  margin: 12px 0;
  padding-left: 12px;
  border-left: 3px solid rgba(31, 111, 139, 0.28);
  color: #2e4055;
  font-size: 14px;
  line-height: 1.65;
}

.courseware-evidence__path {
  overflow-wrap: anywhere;
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
}

.courseware-evidence__missing {
  padding: 13px 14px;
  border: 1px solid rgba(154, 101, 28, 0.2);
  border-radius: 8px;
  background: rgba(255, 248, 235, 0.72);
}

.courseware-evidence__missing h3 {
  margin: 0 0 7px;
  color: #7a551d;
  font-size: 14px;
}

.courseware-evidence__missing ul {
  display: grid;
  gap: 5px;
  margin: 0;
  padding-left: 20px;
  color: #5c4b32;
  line-height: 1.55;
}

@media (max-width: 720px) {
  .courseware-evidence__header {
    align-items: flex-start;
    flex-direction: column;
  }

  .courseware-evidence__sources {
    grid-template-columns: 1fr;
  }
}
</style>
