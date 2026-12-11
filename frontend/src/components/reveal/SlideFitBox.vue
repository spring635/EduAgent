<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'

/**
 * 幻灯片内容自适应容器——模拟真实 PPT 的"缩小字体填充"语义。
 *
 * 定位：观看模式的画布是模拟的真实 PPT，内容超框时不应出现滚动条
 * （播放器画布本身 overflow: hidden），而应把内容整体等比缩小到
 * 全部可见；内容未超框时原样展示，不放大。
 *
 * 用法：包裹每张幻灯片的内容组件（两个播放器的 section 内各一个实例）。
 */
const boxRef = ref<HTMLDivElement | null>(null)
const innerRef = ref<HTMLDivElement | null>(null)

let observer: ResizeObserver | null = null

/**
 * scale 判定阈值：内容只溢出亚像素级别时视为未溢出，
 * 避免 ResizeObserver 抖动导致的 scale 反复横跳。
 */
const FIT_EPSILON = 1 - 1e-3

function fitToBox() {
  const box = boxRef.value
  const inner = innerRef.value
  if (!box || !inner) return
  // 画布尚未布局（如 reveal 隐藏远页 display:none）时保持现状，
  // 待 RO 在画布获得尺寸后重新触发。
  const boxWidth = box.clientWidth
  const boxHeight = box.clientHeight
  if (!boxWidth || !boxHeight) return
  const contentWidth = inner.scrollWidth
  const contentHeight = inner.scrollHeight
  if (!contentWidth || !contentHeight) return
  const scale = Math.min(1, boxWidth / contentWidth, boxHeight / contentHeight)
  if (scale < FIT_EPSILON) {
    // 内容超框时 inner 盒仍占满画布，溢出部分单向下/右延伸——内容中心
    // 偏离盒中心，仅 scale 会让缩放后的内容底部越出画布。先缩放再平移
    // （CSS transform 自右向左生效），把缩放后的内容中心对回盒中心，
    // 等价于 PPT"缩小字体填充"后的居中排版。
    const tx = ((boxWidth - contentWidth) / 2) * scale
    const ty = ((boxHeight - contentHeight) / 2) * scale
    inner.style.transform = `translate(${tx}px, ${ty}px) scale(${scale})`
  } else {
    inner.style.transform = ''
  }
}

onMounted(() => {
  fitToBox()
  if (typeof ResizeObserver === 'undefined') return
  observer = new ResizeObserver(() => fitToBox())
  // 只观察画布：内容增长由翻页（section 显示/隐藏引起尺寸变化）与
  // 画布尺寸变化（目录折叠、全屏、窗口缩放）触发重算。
  observer.observe(boxRef.value!)
})

onBeforeUnmount(() => {
  observer?.disconnect()
  observer = null
})

defineExpose({
  /** 手动触发一次重算（供播放器在翻页/初始化后调用） */
  refit: fitToBox,
})
</script>

<template>
  <div
    ref="boxRef"
    class="slide-fit-box"
  >
    <div
      ref="innerRef"
      class="slide-fit-box__inner"
    >
      <slot />
    </div>
  </div>
</template>

<style scoped lang="scss">
.slide-fit-box {
  width: 100%;
  height: 100%;
  overflow: hidden;
}

.slide-fit-box__inner {
  width: 100%;
  height: 100%;
  // 从中心收缩：与 PowerPoint"缩小字体填充"的视觉行为一致
  transform-origin: center center;
}
</style>
