<template>
  <div class="reveal-player" ref="containerRef" data-testid="reveal-player">
    <div class="reveal">
      <div class="slides">
        <section
          v-for="slide in slides"
          :key="slide.slide_id"
          :data-slide-no="slide.slide_no"
          class="rv-section"
        >
          <RevealSlideTemplates :slide="slide" />
        </section>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import type { CoursewareSlide } from '@/api/course'
import RevealSlideTemplates from './RevealSlideTemplates.vue'
import Reveal from 'reveal.js'
import 'reveal.js/reveal.css'

type RevealApi = InstanceType<typeof Reveal>

const props = withDefaults(defineProps<{
  slides: CoursewareSlide[]
  initialSlideNo?: number
}>(), {
  initialSlideNo: undefined,
})

const emit = defineEmits<{
  change: [slideNo: number]
  ready: []
}>()

const containerRef = ref<HTMLDivElement | null>(null)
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
    // Jump to initial slide
    if (initialIndex > 0) {
      revealInstance?.slide(initialIndex)
    }
    emit('ready')
  })

  // Listen for slide changes (无论来自键盘/手势还是程序化跳转，都应通知父组件)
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

// Public methods
function goTo(index: number) {
  if (revealInstance) {
    revealInstance.slide(index)
  }
}

function goToSlideNo(slideNo: number) {
  const idx = getSlideIndexByNo(slideNo)
  goTo(idx)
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

function toggleOverview() {
  if (revealInstance) {
    revealInstance.toggleOverview()
  }
}

function enterFullscreen() {
  const deck = containerRef.value?.querySelector('.reveal') as HTMLElement | null
  if (deck && typeof (deck as any).requestFullscreen === 'function') {
    void (deck as any).requestFullscreen()
  }
}

// Expose methods via defineExpose
defineExpose({
  goTo,
  goToSlideNo,
  next,
  prev,
  getCurrentIndex,
  toggleOverview,
  enterFullscreen,
  getReveal: () => revealInstance,
})

// Watch slides changes (for dynamic updates)
// 当 slides 数量变化时，Reveal.js 不会自动重新扫描 DOM，
// 必须销毁并重新初始化，否则新加进来的 <section> 不会被识别，
// 表现就是"部分章节的页面未被渲染"。
watch(() => props.slides.length, (newLen, oldLen) => {
  if (newLen === oldLen) return
  if (newLen === 0) return
  // 记录当前 slide_no，重新初始化后跳回去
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

watch(() => props.initialSlideNo, (newNo) => {
  if (revealInstance && newNo != null) {
    goToSlideNo(newNo)
  }
})

onMounted(() => {
  // Delay init slightly to ensure DOM is ready
  requestAnimationFrame(() => {
    initReveal()
  })
})

onBeforeUnmount(() => {
  destroyReveal()
})
</script>

<style scoped lang="scss">
.reveal-player {
  width: 100%;
  height: 100%;
  min-height: 0;
  position: relative;
  overflow: hidden;
  border-radius: 12px;
  background: #fff;
  box-shadow: 0 4px 24px rgba(0, 0, 0, 0.08);
}

.reveal-player :deep(.reveal) {
  width: 100%;
  height: 100%;
  position: relative;
  overflow: hidden;
  font-size: inherit;
  color: inherit;
}

.reveal-player :deep(.reveal .slides) {
  text-align: left;
}

.reveal-player :deep(.reveal .slides section) {
  width: 100%;
  height: 100%;
}

.reveal-player :deep(.reveal .slides section .rv-slide) {
  width: 100%;
  height: 100%;
}

.reveal-player :deep(.reveal .controls),
.reveal-player :deep(.reveal .progress) {
  display: none;
}
</style>
