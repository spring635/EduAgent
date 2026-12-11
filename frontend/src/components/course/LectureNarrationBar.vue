<template>
  <div class="lecture-bar" data-testid="lecture-narration-bar">
    <!-- AI Assistant avatar -->
    <button
      type="button"
      class="lecture-bar__assistant"
      :class="{ 'is-active': tutorOpen }"
      @click="$emit('toggle-tutor')"
      aria-label="打开 AI 助教"
    >
      <div class="lecture-bar__avatar">
        <svg viewBox="0 0 48 48" fill="none" xmlns="http://www.w3.org/2000/svg">
          <rect width="48" height="48" rx="14" fill="url(#assistantGrad)" />
          <ellipse cx="24" cy="20" rx="10" ry="9" fill="#fff" opacity="0.9" />
          <circle cx="20" cy="19" r="1.8" fill="#334155" />
          <circle cx="28" cy="19" r="1.8" fill="#334155" />
          <path d="M20.5 24 Q24 26.5 27.5 24" stroke="#334155" stroke-width="1.5" fill="none" stroke-linecap="round" />
          <rect x="14" y="31" width="20" height="8" rx="3" fill="#fff" opacity="0.85" />
          <rect x="16" y="33" width="4" height="3" rx="1" fill="#64748b" />
          <rect x="22" y="33" width="6" height="3" rx="1" fill="#64748b" />
          <defs>
            <linearGradient id="assistantGrad" x1="0" y1="0" x2="48" y2="48" gradientUnits="userSpaceOnUse">
              <stop stop-color="#6366f1" />
              <stop offset="1" stop-color="#8b5cf6" />
            </linearGradient>
          </defs>
        </svg>
      </div>
      <span class="lecture-bar__assistant-label">AI 助教</span>
    </button>

    <!-- Narration text area -->
    <div class="lecture-bar__content">
      <div v-if="!text" class="lecture-bar__empty">
        <span>暂无讲解内容</span>
      </div>
      <div
        v-else
        ref="textContainerRef"
        class="lecture-bar__text"
        :class="{ 'is-sentence-mode': isPlaying }"
      >
        <template v-if="isPlaying && sentences.length > 0">
          <span
            v-for="sentence in sentences"
            :key="sentence"
            class="lecture-bar__sentence"
            :class="{ 'is-current': isCurrentSentence(sentence), 'is-past': isPastSentence(sentence) }"
          >{{ sentence }}</span>
        </template>
        <template v-else>
          <p>{{ text }}</p>
        </template>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'

const props = withDefaults(defineProps<{
  /** Speaker notes / narration text */
  text: string
  /** Whether audio is currently playing (drives sentence highlighting) */
  isPlaying?: boolean
  /** Current audio playback position in seconds */
  currentTime?: number
  /** Total audio duration in seconds */
  duration?: number
  /** Whether AI tutor panel is open (controls avatar active state) */
  tutorOpen?: boolean
}>(), {
  text: '',
  isPlaying: false,
  currentTime: 0,
  duration: 0,
  tutorOpen: false,
})

defineEmits<{
  'toggle-tutor': []
}>()

const textContainerRef = ref<HTMLDivElement | null>(null)

// Split Chinese text into sentences
const sentences = computed<string[]>(() => {
  if (!props.text) return []
  // Split on Chinese sentence-ending punctuation + English equivalents
  const raw = props.text.split(/(?<=[。！？.!?;；])/g).filter((s) => s.trim().length > 0)
  return raw
})

// Estimate current sentence index based on audio progress
const currentSentenceIndex = computed(() => {
  if (!props.isPlaying || props.duration === 0 || sentences.value.length === 0) return 0
  const progress = props.currentTime / props.duration
  const estimated = Math.floor(progress * sentences.value.length)
  return Math.min(estimated, sentences.value.length - 1)
})

function isCurrentSentence(sentence: string): boolean {
  return sentences.value[currentSentenceIndex.value] === sentence
}

function isPastSentence(sentence: string): boolean {
  const currentIdx = currentSentenceIndex.value
  const sentIdx = sentences.value.indexOf(sentence)
  return sentIdx >= 0 && sentIdx < currentIdx
}

// Auto-scroll to keep current sentence visible
watch(currentSentenceIndex, async () => {
  if (!props.isPlaying || !textContainerRef.value) return
  await nextTick()
  const container = textContainerRef.value
  const currentEl = container.querySelector('.lecture-bar__sentence.is-current') as HTMLElement | null
  if (currentEl) {
    const containerRect = container.getBoundingClientRect()
    const elRect = currentEl.getBoundingClientRect()
    if (elRect.top < containerRect.top || elRect.bottom > containerRect.bottom) {
      currentEl.scrollIntoView({ behavior: 'smooth', block: 'center' })
    }
  }
})
</script>

<style scoped lang="scss">
.lecture-bar {
  display: flex;
  align-items: stretch;
  gap: 16px;
  width: 100%;
  min-height: 120px;
  max-height: 160px;
  padding: 12px 20px;
  border-top: 1px solid var(--ea-border);
  background: linear-gradient(to bottom, #fff 0%, #f8fafc 100%);
}

.lecture-bar__assistant {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
  padding: 4px 12px;
  border: none;
  background: none;
  cursor: pointer;
  transition: transform 0.2s;
}

.lecture-bar__assistant:hover {
  transform: translateY(-2px);
}

.lecture-bar__assistant.is-active .lecture-bar__avatar {
  box-shadow: 0 0 0 3px var(--ea-primary-soft-2), 0 4px 12px rgba(99, 102, 241, 0.3);
}

.lecture-bar__avatar {
  width: 48px;
  height: 48px;
  border-radius: 14px;
  overflow: hidden;
  box-shadow: 0 2px 8px rgba(0, 0, 0, 0.1);
}

.lecture-bar__avatar svg {
  width: 100%;
  height: 100%;
  display: block;
}

.lecture-bar__assistant-label {
  font-size: 11px;
  font-weight: 600;
  color: var(--ea-text-secondary);
}

.lecture-bar__content {
  flex: 1;
  min-width: 0;
  position: relative;
}

.lecture-bar__empty {
  display: flex;
  align-items: center;
  justify-content: center;
  height: 100%;
  color: var(--ea-text-tertiary);
  font-size: 13px;
}

.lecture-bar__text {
  height: 100%;
  overflow-y: auto;
  padding: 8px 16px;
  background: #fff;
  border: 1px solid var(--ea-border-light);
  border-radius: 12px;
  line-height: 1.8;
  font-size: 14px;
  color: var(--ea-text-primary);
  scrollbar-width: thin;
  scrollbar-color: var(--ea-border) transparent;
}

.lecture-bar__text::-webkit-scrollbar {
  width: 6px;
}

.lecture-bar__text::-webkit-scrollbar-track {
  background: transparent;
}

.lecture-bar__text::-webkit-scrollbar-thumb {
  background: var(--ea-border);
  border-radius: 3px;
}

.lecture-bar__text p {
  margin: 0;
  line-height: 1.8;
}

/* Sentence mode (during audio playback) */
.lecture-bar__sentence {
  display: inline;
  padding: 2px 0;
  color: var(--ea-text-secondary);
  transition: color 0.3s;
}

.lecture-bar__sentence.is-past {
  color: var(--ea-text-tertiary);
}

.lecture-bar__sentence.is-current {
  color: var(--ea-primary);
  font-weight: 600;
  background: var(--ea-primary-soft-2);
  border-radius: 4px;
  padding: 2px 6px;
  margin: 0 2px;
}
</style>
