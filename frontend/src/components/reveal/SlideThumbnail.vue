<script setup lang="ts">
import { computed } from 'vue'
import type { CourseSlide, CoursewareSlide } from '@/api/course'
import RevealSlideTemplates from './RevealSlideTemplates.vue'
import LegacySlideTemplate from './LegacySlideTemplate.vue'
import SlideFitBox from './SlideFitBox.vue'

/**
 * 幻灯片"活体"缩略图——目录悬停预览的缩小版模拟 PPT。
 *
 * 观看模式的幻灯片视觉本身是 Vue 组件（非图片），缩略图直接按小尺寸
 * 渲染同一模板组件：内层以 960×540 设计尺寸原样渲染（模板的 clamp()
 * 字号与真实画布一致），再 transform 等比缩小到 240×135 视口
 * （scale = 240 / 960 = 0.25，540 × 0.25 = 135，16:9 恰好容纳）。
 * 与真实画布的差异只有尺寸，模板样式调整时缩略图自动跟随，
 * 无需任何截图/存储链路。SlideFitBox 沿用真实画布的"缩小字体填充"语义。
 */
const props = defineProps<{
  /** structured：结构化课件（courseware ready）；legacy：course_slide 兜底渲染 */
  variant: 'structured' | 'legacy'
  slide: CoursewareSlide | CourseSlide
}>()

const structuredSlide = computed(() =>
  props.variant === 'structured' ? (props.slide as CoursewareSlide) : null,
)

const legacySlide = computed(() =>
  props.variant === 'legacy' ? (props.slide as CourseSlide) : null,
)

// 设计画布 960×540 → 视口 240×135（16:9），缩放系数 = 240 / 960 = 0.25。
// 以内联样式承载，保证视口/设计尺寸/缩放三者关系单点可测。
const DESIGN_WIDTH = 960
const DESIGN_HEIGHT = 540
const VIEWPORT_WIDTH = 240
const VIEWPORT_HEIGHT = 135

const viewportStyle = {
  width: `${VIEWPORT_WIDTH}px`,
  height: `${VIEWPORT_HEIGHT}px`,
}

const designStyle = {
  width: `${DESIGN_WIDTH}px`,
  height: `${DESIGN_HEIGHT}px`,
  transform: `scale(${VIEWPORT_WIDTH / DESIGN_WIDTH})`,
  transformOrigin: 'top left',
}
</script>

<template>
  <div
    class="slide-thumbnail"
    data-testid="slide-thumbnail"
    :data-variant="variant"
    :style="viewportStyle"
  >
    <div
      class="slide-thumbnail__design"
      :style="designStyle"
    >
      <SlideFitBox>
        <RevealSlideTemplates
          v-if="structuredSlide"
          :slide="structuredSlide"
        />
        <LegacySlideTemplate
          v-else-if="legacySlide"
          :slide="legacySlide"
        />
      </SlideFitBox>
    </div>
  </div>
</template>

<style scoped lang="scss">
.slide-thumbnail {
  position: relative;
  overflow: hidden;
  border-radius: 6px;
  background: #fff;
}
</style>
