<template>
  <div class="fallback-reveal-player" ref="containerRef" data-testid="fallback-reveal-player">
    <div class="reveal">
      <div class="slides">
        <section
          v-for="slide in slides"
          :key="slide.slide_no"
          :data-slide-no="slide.slide_no"
          class="fb-section"
          :class="`fb-section--${slide.layout_type || 'content'}`"
        >
          <LegacySlideTemplate :slide="slide" />
        </section>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import type { CourseSlide } from '@/api/course'
import Reveal from 'reveal.js'
import 'reveal.js/reveal.css'
import LegacySlideTemplate from './LegacySlideTemplate.vue'

type RevealApi = InstanceType<typeof Reveal>

const props = withDefaults(defineProps<{
  slides: CourseSlide[]
  initialSlideNo?: number
}>(), {
  initialSlideNo: undefined,
})

const emit = defineEmits<{
  change: [slideNo: number]
  ready: []
}>()

const containerRef = ref<HTMLElement | null>(null)
let revealInstance: RevealApi | null = null

function getSlideIndexByNo(slideNo: number): number {
  const idx = props.slides.findIndex((s) => s.slide_no === slideNo)
  return idx >= 0 ? idx : 0
}

function initReveal() {
  if (!containerRef.value) return

  const initialIndex = props.initialSlideNo
    ? getSlideIndexByNo(props.initialSlideNo)
    : 0

  revealInstance = new Reveal(containerRef.value.querySelector('.reveal') as HTMLElement, {
    controls: false,
    progress: false,
    slideNumber: false,
    hash: false,
    history: false,
    keyboard: true,
    touch: true,
    overview: false,
    center: false,
    transition: 'slide',
    transitionSpeed: 'default',
    backgroundTransition: 'fade',
    loop: false,
    rtl: false,
    navigationMode: 'default',
    fragments: true,
    fragmentInURL: false,
    embedded: false,
    help: false,
    showNotes: false,
    autoPlayMedia: false,
    autoSlide: 0,
    autoSlideStoppable: true,
    mouseWheel: false,
    rollingLinks: false,
    previewLinks: false,
    viewDistance: 3,
    mobileViewDistance: 2,
    display: 'flex',
    width: '100%',
    height: '100%',
    margin: 0,
    minScale: 0.5,
    maxScale: 2,
    startOnReadyState: 'interactive',
  } as any)

  revealInstance.initialize().then(() => {
    if (initialIndex > 0) {
      revealInstance?.slide(initialIndex)
    }
    emit('ready')
  })

  ;(revealInstance as any).on('slidechanged', (event: { currentSlide: HTMLElement }) => {
    const slideNo = Number(event.currentSlide.dataset.slideNo)
    if (Number.isFinite(slideNo)) {
      emit('change', slideNo)
    }
  })
}

function destroyReveal() {
  if (revealInstance) {
    revealInstance.destroy()
    revealInstance = null
  }
}

function goToSlideNo(slideNo: number) {
  const idx = getSlideIndexByNo(slideNo)
  if (revealInstance) {
    revealInstance.slide(idx)
  }
}

function next() {
  if (revealInstance) {
    revealInstance.right()
  }
}

function prev() {
  if (revealInstance) {
    revealInstance.left()
  }
}

function getCurrentIndex(): number {
  return revealInstance?.getIndices().h ?? 0
}

function enterFullscreen() {
  const deck = containerRef.value?.querySelector('.reveal') as HTMLElement | null
  if (deck && typeof (deck as any).requestFullscreen === 'function') {
    void (deck as any).requestFullscreen()
  }
}

defineExpose({
  goToSlideNo,
  next,
  prev,
  getCurrentIndex,
  enterFullscreen,
  getReveal: () => revealInstance,
})

watch(() => props.initialSlideNo, (newNo) => {
  if (revealInstance && newNo != null) {
    goToSlideNo(newNo)
  }
})

// 当 slides 数量变化时，Reveal.js 不会自动重新扫描 DOM，
// 必须销毁并重新初始化，否则新加进来的 <section> 不会被识别。
watch(() => props.slides.length, (newLen, oldLen) => {
  if (newLen === oldLen) return
  if (newLen === 0) return
  const currentSlideNo = revealInstance?.getIndices
    ? (() => {
        try {
          const indices = revealInstance.getIndices()
          return props.slides[indices.h]?.slide_no
        } catch {
          return undefined
        }
      })()
    : undefined
  destroyReveal()
  requestAnimationFrame(() => {
    initReveal()
    if (currentSlideNo != null) {
      requestAnimationFrame(() => goToSlideNo(currentSlideNo))
    }
  })
})

onMounted(() => {
  requestAnimationFrame(() => {
    initReveal()
  })
})

onBeforeUnmount(() => {
  destroyReveal()
})
</script>

<style scoped lang="scss">
.fallback-reveal-player {
  width: 100%;
  height: 100%;
  min-height: 0;
  position: relative;
  overflow: hidden;
  border-radius: 12px;
  background: #fff;
  box-shadow: 0 4px 24px rgba(0, 0, 0, 0.08);
}

.fallback-reveal-player :deep(.reveal) {
  width: 100%;
  height: 100%;
  position: relative;
  overflow: hidden;
  font-size: inherit;
  color: inherit;
}

.fallback-reveal-player :deep(.reveal .slides) {
  text-align: left;
}

.fallback-reveal-player :deep(.reveal .slides section) {
  /* 让 LegacySlideTemplate 自行控制宽高；reveal.js 仍负责定位与切换 */
  width: 100%;
  height: 100%;
}

.fallback-reveal-player :deep(.reveal .controls),
.fallback-reveal-player :deep(.reveal .progress) {
  display: none;
}
</style>
