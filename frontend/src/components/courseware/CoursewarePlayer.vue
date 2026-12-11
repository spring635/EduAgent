<template>
  <section class="courseware-player" aria-label="课堂课件播放器">
    <header class="courseware-player__bar">
      <div class="courseware-player__identity">
        <p>{{ deck.title }}</p>
        <span
          class="courseware-player__source"
          :class="`courseware-player__source--${deck.generation_source}`"
          data-testid="courseware-source"
        >
          {{ sourceLabel }}
        </span>
        <span
          v-if="evidence"
          class="courseware-player__evidence"
          :class="`courseware-player__evidence--${evidence.status}`"
          data-testid="courseware-evidence-summary"
        >
          {{ evidenceStatusLabel }}
        </span>
        <span v-else-if="deck.evidence_chain_status === 'not_enabled'">知识证据链未启用</span>
        <span v-if="deck.fallback_used" class="courseware-player__fallback">已使用回退课件</span>
      </div>
      <strong class="courseware-player__counter">{{ currentIndex + 1 }} / {{ deck.slides.length }}</strong>
    </header>

    <ClassroomSlide
      :slide="displaySlide"
      :evidence-chain-status="deck.evidence_chain_status"
    />

    <footer class="courseware-player__controls">
      <button
        type="button"
        class="courseware-player__button"
        data-testid="courseware-prev"
        :disabled="currentIndex === 0"
        @click="goTo(currentIndex - 1)"
      >
        上一页
      </button>
      <button
        type="button"
        class="courseware-player__button"
        data-testid="courseware-notes-toggle"
        @click="notesVisible = !notesVisible"
      >
        {{ notesVisible ? '隐藏备注' : '演讲者备注' }}
      </button>
      <button
        type="button"
        class="courseware-player__button"
        data-testid="courseware-next"
        :disabled="currentIndex === deck.slides.length - 1"
        @click="goTo(currentIndex + 1)"
      >
        下一页
      </button>
    </footer>

    <CoursewareEvidencePanel
      v-if="evidence"
      :evidence="evidence"
      :slide-id="currentSlide.slide_id"
    />

    <aside v-if="notesVisible" class="courseware-player__notes">
      <h2>演讲者备注</h2>
      <p>{{ currentSlide.speaker_notes }}</p>
    </aside>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import type {
  CoursewareDeck,
  CoursewareEvidenceOverlay,
  CoursewareEvidenceStatus,
  CoursewareSlide,
} from '@/api/course'
import ClassroomSlide from './ClassroomSlide.vue'
import CoursewareEvidencePanel from './CoursewareEvidencePanel.vue'

const props = withDefaults(defineProps<{
  deck: CoursewareDeck
  initialSlideNo?: number
  evidence?: CoursewareEvidenceOverlay | null
}>(), {
  evidence: null,
})

const emit = defineEmits<{
  change: [slideNo: number]
}>()

const SOURCE_LABELS = {
  seed: '固定演示数据，不代表实时模型生成',
  rule_transform: '基于规则教学转换',
  derived_from_course: '基于已生成课程资源转换',
  fallback: '当前为回退内容',
  real_llm_generated: '模型直接生成课件',
} as const

const EVIDENCE_STATUS_LABELS: Record<CoursewareEvidenceStatus, string> = {
  supported: '证据链：已核验',
  partially_supported: '证据链：部分依据待补充',
  knowledge_insufficient: '证据链：知识依据不足',
  not_available: '证据链：暂无可用证据',
  unverified: '证据链：尚未核验',
  isolated: '证据链：历史证据已隔离',
  tampered: '证据链：完整性异常',
  missing: '证据链：记录缺失',
}

const currentIndex = ref(initialIndex())
const notesVisible = ref(false)

const currentSlide = computed(() => props.deck.slides[currentIndex.value] ?? props.deck.slides[0])
const displaySlide = computed<CoursewareSlide>(() => {
  if (!props.evidence) return currentSlide.value
  return { ...currentSlide.value, citations: [] }
})
const sourceLabel = computed(() => SOURCE_LABELS[props.deck.generation_source])
const evidenceStatusLabel = computed(() => (
  props.evidence ? EVIDENCE_STATUS_LABELS[props.evidence.status] : ''
))

watch(() => props.deck, () => {
  currentIndex.value = initialIndex()
  notesVisible.value = false
})

function initialIndex() {
  const index = props.deck.slides.findIndex((slide) => slide.slide_no === props.initialSlideNo)
  return index >= 0 ? index : 0
}

function goTo(nextIndex: number) {
  if (nextIndex < 0 || nextIndex >= props.deck.slides.length || nextIndex === currentIndex.value) {
    return
  }
  currentIndex.value = nextIndex
  notesVisible.value = false
  emit('change', currentSlide.value.slide_no)
}

function handleKeydown(event: KeyboardEvent) {
  if (event.key === 'ArrowLeft') {
    goTo(currentIndex.value - 1)
  }
  if (event.key === 'ArrowRight') {
    goTo(currentIndex.value + 1)
  }
}

onMounted(() => {
  window.addEventListener('keydown', handleKeydown)
})

onUnmounted(() => {
  window.removeEventListener('keydown', handleKeydown)
})

defineExpose({ goTo })
</script>

<style scoped lang="scss">
.courseware-player {
  display: grid;
  gap: 16px;
  width: min(100%, 860px);
  margin-inline: auto;
  color: var(--text-primary);
}

.courseware-player__bar,
.courseware-player__controls,
.courseware-player__notes {
  border: 1px solid rgba(221, 231, 248, 0.92);
  border-radius: 8px;
  background: rgba(255, 255, 255, 0.92);
  box-shadow: var(--shadow-user-card);
}

.courseware-player__bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 14px 16px;
}

.courseware-player__identity {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.courseware-player__identity p {
  flex-basis: 100%;
  margin: 0 0 2px;
  font-size: 16px;
  font-weight: 800;
}

.courseware-player__identity span,
.courseware-player__counter {
  padding: 5px 10px;
  border-radius: 999px;
  background: rgba(31, 111, 139, 0.12);
  color: #24546a;
  font-size: 13px;
  font-weight: 800;
}

.courseware-player__identity .courseware-player__fallback {
  background: rgba(194, 135, 47, 0.16);
  color: #7a551d;
}

.courseware-player__identity .courseware-player__evidence--supported {
  background: rgba(22, 117, 101, 0.12);
  color: #166658;
}

.courseware-player__identity .courseware-player__evidence--partially_supported,
.courseware-player__identity .courseware-player__evidence--knowledge_insufficient {
  background: rgba(194, 135, 47, 0.16);
  color: #7a551d;
}

.courseware-player__identity .courseware-player__evidence--tampered {
  background: rgba(163, 63, 63, 0.12);
  color: #913838;
}

.courseware-player__identity .courseware-player__source--seed,
.courseware-player__identity .courseware-player__source--fallback {
  background: rgba(194, 135, 47, 0.16);
  color: #7a551d;
}

.courseware-player__counter {
  flex: 0 0 auto;
  background: #17324d;
  color: #fff;
}

.courseware-player__controls {
  display: flex;
  justify-content: center;
  gap: 12px;
  padding: 12px;
}

.courseware-player__button {
  min-width: 104px;
  padding: 10px 14px;
  border: 1px solid rgba(31, 111, 139, 0.22);
  border-radius: 8px;
  background: #fff;
  color: #24546a;
  font-weight: 800;
  cursor: pointer;
}

.courseware-player__button:not(:disabled):hover {
  background: rgba(31, 111, 139, 0.1);
}

.courseware-player__button:disabled {
  color: var(--text-disabled);
  cursor: not-allowed;
  opacity: 0.6;
}

.courseware-player__notes {
  padding: 14px 16px;
}

.courseware-player__notes h2 {
  margin: 0 0 8px;
  color: #17324d;
  font-size: 15px;
}

.courseware-player__notes p {
  margin: 0;
  color: var(--text-secondary);
  line-height: 1.7;
}

@media (max-width: 720px) {
  .courseware-player__bar,
  .courseware-player__controls {
    align-items: stretch;
    flex-direction: column;
  }

  .courseware-player__button {
    width: 100%;
  }
}
</style>
