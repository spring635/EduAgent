<template>
  <div ref="wrapRef" class="radar-wrap">
    <svg
      ref="svgRef"
      class="radar-svg"
      viewBox="0 0 360 360"
      role="img"
      :aria-label="ariaLabel"
      @pointerdown="onPointerMove"
      @pointermove="onPointerMove"
      @pointerleave="onPointerLeave"
      @pointercancel="onPointerLeave"
    >
      <defs>
        <linearGradient
          id="radarGradient"
          x1="0%"
          y1="0%"
          x2="100%"
          y2="100%"
        >
          <stop
            id="radarGradientStopA"
            offset="0%"
            stop-color="#0754fe"
            stop-opacity="0.18"
          />
          <stop
            id="radarGradientStopB"
            offset="100%"
            stop-color="#2a7cff"
            stop-opacity="0.10"
          />
        </linearGradient>
      </defs>

      <!-- 网格圈 -->
      <g
        fill="none"
        stroke="#dbe2ec"
        stroke-width="1"
      >
        <polygon
          v-for="(points, i) in gridPolygonPoints"
          :key="`grid-${i}`"
          class="radar-grid-line"
          :data-i="i"
          :points="points"
        />
      </g>

      <!-- 刻度（沿顶部轴标注 0-100，含 0 基准） -->
      <g text-anchor="end">
        <text
          v-for="tick in scaleTicks"
          :key="`tick-${tick.value}`"
          class="radar-tick"
          :x="CENTER - 8"
          :y="CENTER - MAX_RADIUS * tick.ratio + 3"
        >{{ tick.value }}</text>
      </g>

      <!-- 轴线 -->
      <g stroke="#dbe2ec" stroke-width="1">
        <line
          v-for="(end, i) in axisEnds"
          :key="`axis-${i}`"
          class="radar-axis"
          :data-i="i"
          :data-dim="dimensions[i]"
          x1="160"
          y1="160"
          :x2="end.x"
          :y2="end.y"
        />
      </g>

      <!-- 数据多边形 -->
      <polygon
        v-if="hasScores"
        ref="dataPolygonRef"
        class="radar-data-polygon"
        path-length="1"
        :points="dataPolygonPoints"
        fill="url(#radarGradient)"
        stroke="#0754fe"
        stroke-width="2"
        stroke-linejoin="round"
      />
      <polygon
        v-else
        class="radar-data-polygon radar-data-polygon--placeholder"
        path-length="1"
        :points="placeholderPolygonPoints"
        fill="none"
        stroke="#cbd5e1"
        stroke-width="1.5"
        stroke-dasharray="4 4"
      />

      <!-- 顶点 -->
      <g fill="#0754fe">
        <circle
          v-for="(v, i) in vertexPoints"
          :key="`vertex-${i}`"
          class="radar-vertex"
          :data-i="i"
          :data-dim="dimensions[i]"
          :cx="v.x"
          :cy="v.y"
          r="4"
        />
      </g>

      <!-- 维度标签 -->
      <g text-anchor="middle">
        <g
          v-for="(dim, i) in dimensions"
          :key="`label-${i}`"
          class="radar-label-group"
          :data-i="i"
          :data-dim="dim"
        >
          <text
            class="radar-label-name"
            :x="labelPositions[i].nameX"
            :y="labelPositions[i].nameY"
            fill="#0754fe"
            font-size="13"
            font-weight="600"
          >{{ dim }}</text>
          <text
            :ref="(el) => setScoreRef(el as SVGTextElement | null, i)"
            class="radar-label-score"
            :data-score="scores[i] ?? 0"
            :x="labelPositions[i].scoreX"
            :y="labelPositions[i].scoreY"
            fill="#64748b"
            font-size="11"
            font-weight="500"
          >0</text>
        </g>
      </g>
    </svg>

    <!-- 玻璃质感 Tooltip -->
    <div
      class="radar-tooltip"
      :class="{
        'is-visible': tooltipState.visible,
        'is-below': tooltipState.position === 'below',
      }"
      :style="{
        left: `${tooltipState.x}px`,
        top: `${tooltipState.y}px`,
      }"
      :hidden="!tooltipState.visible"
      role="tooltip"
    >
      <div class="radar-tooltip__name">{{ tooltipState.name }}</div>
      <div class="radar-tooltip__row">
        <span class="radar-tooltip__label">当前</span>
        <strong class="radar-tooltip__value">{{ tooltipState.score }}</strong>
        <span class="radar-tooltip__suffix">/ 100</span>
      </div>
      <div class="radar-tooltip__row">
        <span class="radar-tooltip__label">趋势</span>
        <span
          class="radar-tooltip__trend"
          :class="trendClass(tooltipState.trend)"
        >{{ trendText(tooltipState.trend) }}</span>
      </div>
      <div class="radar-tooltip__row">
        <span class="radar-tooltip__label">置信度</span>
        <span class="radar-tooltip__bar">
          <span
            class="radar-tooltip__bar-fill"
            :style="{ width: `${tooltipState.confidence}%` }"
          />
        </span>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'

/* ============================================================
   类型 & 默认值
   ============================================================ */
export interface DimensionMeta {
  /** 较上次评估的变化量（正为上升，负为下降） */
  trend?: number
  /** 测量置信度 0-100 */
  confidence?: number
}

const props = withDefaults(
  defineProps<{
    /** 维度名称列表（按角度顺时针） */
    dimensions?: string[]
    /** 各维度分值（与 dimensions 等长，0-100） */
    scores?: number[]
    /** 维度补充元数据（趋势 / 置信度） */
    meta?: Record<string, DimensionMeta>
    /** 无障碍标签 */
    ariaLabel?: string
  }>(),
  {
    dimensions: () => ['基础概念', '架构设计', '工程实践', '工具使用', '性能调优'],
    scores: () => [0, 0, 0, 0, 0],
    meta: () => ({}),
    ariaLabel: '能力雷达图',
  },
)

/* ============================================================
   几何计算
   ============================================================ */
const CENTER = 180
const MAX_RADIUS = 120
const LABEL_OFFSET = 26
/** 网格圈与刻度共用的半径比例（对应 0-100 分值） */
const GRID_RATIOS = [1, 0.75, 0.5, 0.25]

const numDims = computed(() => Math.max(1, props.dimensions.length))

const angles = computed(() =>
  Array.from({ length: numDims.value }, (_, i) =>
    ((-90 + i * (360 / numDims.value)) * Math.PI) / 180,
  ),
)

const vertexPoints = computed(() =>
  angles.value.map((angle) => ({
    x: CENTER + MAX_RADIUS * Math.cos(angle),
    y: CENTER + MAX_RADIUS * Math.sin(angle),
  })),
)

const axisEnds = computed(() => vertexPoints.value)

const labelPositions = computed(() =>
  vertexPoints.value.map((_, i) => {
    const labelR = MAX_RADIUS + LABEL_OFFSET
    const angle = angles.value[i]
    const cx = CENTER + labelR * Math.cos(angle)
    const cy = CENTER + labelR * Math.sin(angle)
    // 统一排布：所有维度均为名字在上、分数在下
    return {
      nameX: cx,
      nameY: cy,
      scoreX: cx,
      scoreY: cy + 16,
    }
  }),
)

const scaleTicks = computed(() => [
  ...GRID_RATIOS.map((ratio) => ({ ratio, value: Math.round(ratio * 100) })),
  { ratio: 0, value: 0 },
])

const gridPolygonPoints = computed(() => {
  return GRID_RATIOS.map((ratio) =>
    angles.value
      .map((angle) => {
        const x = CENTER + MAX_RADIUS * ratio * Math.cos(angle)
        const y = CENTER + MAX_RADIUS * ratio * Math.sin(angle)
        return `${x.toFixed(1)},${y.toFixed(1)}`
      })
      .join(' '),
  )
})

const hasScores = computed(() => props.scores.some((s) => s > 0))

const dataPolygonPoints = computed(() => buildPolygonPoints(props.scores))

const placeholderPolygonPoints = computed(() =>
  buildPolygonPoints(props.scores.map(() => 60)),
)

function buildPolygonPoints(values: number[]): string {
  return angles.value
    .map((angle, i) => {
      const v = values[i] ?? 0
      const ratio = Math.max(0, Math.min(100, v)) / 100
      const x = CENTER + MAX_RADIUS * ratio * Math.cos(angle)
      const y = CENTER + MAX_RADIUS * ratio * Math.sin(angle)
      return `${x.toFixed(1)},${y.toFixed(1)}`
    })
    .join(' ')
}

/* ============================================================
   DOM 引用
   ============================================================ */
const wrapRef = ref<HTMLElement | null>(null)
const svgRef = ref<SVGSVGElement | null>(null)
const dataPolygonRef = ref<SVGPolygonElement | null>(null)
const scoreElements = ref<(SVGTextElement | null)[]>([])

function setScoreRef(el: SVGTextElement | null, i: number) {
  scoreElements.value[i] = el
}

/* ============================================================
   偏好设置
   ============================================================ */
const prefersReducedMotion = ref(false)
if (typeof window !== 'undefined' && typeof window.matchMedia === 'function') {
  // jsdom 及旧版 Safari 的 MediaQueryList 可能缺失或没有 addEventListener
  const mq = window.matchMedia('(prefers-reduced-motion: reduce)')
  if (mq) {
    prefersReducedMotion.value = Boolean(mq.matches)
    if (typeof mq.addEventListener === 'function') {
      mq.addEventListener('change', (e) => {
        prefersReducedMotion.value = e.matches
      })
    }
  }
}

/* ============================================================
   数字 count-up
   ============================================================ */
function animateNumber(
  el: SVGTextElement,
  target: number,
  duration: number,
  onUpdate?: (current: number) => void,
) {
  if (prefersReducedMotion.value) {
    el.textContent = String(target)
    onUpdate?.(target)
    return
  }
  const start = performance.now()
  const from = Number.parseFloat(el.textContent || '0') || 0
  function tick(now: number) {
    const t = Math.min(1, (now - start) / duration)
    const eased = 1 - Math.pow(1 - t, 3)
    const current = from + (target - from) * eased
    const rounded = Math.round(current)
    el.textContent = String(rounded)
    onUpdate?.(rounded)
    if (t < 1) requestAnimationFrame(tick)
  }
  requestAnimationFrame(tick)
}

function startCountUp() {
  if (prefersReducedMotion.value) {
    scoreElements.value.forEach((el, i) => {
      if (el) el.textContent = String(props.scores[i] ?? 0)
    })
    return
  }
  scoreElements.value.forEach((el, i) => {
    if (!el) return
    el.textContent = '0'
    setTimeout(() => {
      animateNumber(el, props.scores[i] ?? 0, 1200)
    }, 1000 + i * 80)
  })
}

/* ============================================================
   数据变化动画（外部 props 更新时）
   ============================================================ */
watch(
  () => props.scores,
  (newScores, oldScores) => {
    if (!oldScores || oldScores.length === 0) return
    // 数字 count-up
    newScores.forEach((score, i) => {
      const el = scoreElements.value[i]
      if (el && score !== oldScores[i]) {
        animateNumber(el, score, 1200)
      }
    })
    // 多边形插值
    if (dataPolygonRef.value) {
      animatePolygon(oldScores, newScores, 600)
    }
  },
  { deep: true },
)

function animatePolygon(
  fromScores: number[],
  toScores: number[],
  duration: number,
) {
  if (prefersReducedMotion.value) {
    if (dataPolygonRef.value) {
      dataPolygonRef.value.setAttribute('points', buildPolygonPoints(toScores))
    }
    return
  }
  const start = performance.now()
  function tick(now: number) {
    const t = Math.min(1, (now - start) / duration)
    const eased = 1 - Math.pow(1 - t, 3)
    const interpolated = toScores.map((to, i) => {
      const from = fromScores[i] ?? 0
      return from + (to - from) * eased
    })
    if (dataPolygonRef.value) {
      dataPolygonRef.value.setAttribute(
        'points',
        buildPolygonPoints(interpolated),
      )
    }
    if (t < 1) requestAnimationFrame(tick)
  }
  requestAnimationFrame(tick)
}

/* ============================================================
   Tooltip 状态 & 交互
   ============================================================ */
interface TooltipState {
  visible: boolean
  name: string
  score: number
  trend: number
  confidence: number
  x: number
  y: number
  position: 'above' | 'below'
}

const tooltipState = reactive<TooltipState>({
  visible: false,
  name: '',
  score: 0,
  trend: 0,
  confidence: 0,
  x: 0,
  y: 0,
  position: 'above',
})

function trendText(trend: number): string {
  if (trend > 0) return `↑ +${trend} 较上次评估`
  if (trend < 0) return `↓ ${trend} 较上次评估`
  return '— 与上次持平'
}

function trendClass(trend: number): string {
  if (trend > 0) return ''
  if (trend < 0) return 'is-down'
  return 'is-flat'
}

function positionTooltip(viewBoxX: number, viewBoxY: number) {
  if (!wrapRef.value || !svgRef.value) return
  const svgRect = svgRef.value.getBoundingClientRect()
  const wrapRect = wrapRef.value.getBoundingClientRect()
  const scale = svgRect.width / 360
  const x = viewBoxX * scale + (svgRect.left - wrapRect.left)
  const y = viewBoxY * scale + (svgRect.top - wrapRect.top)
  // 顶维度 (y 较小) tooltip 翻到顶点下方，避免被容器裁剪
  const position: 'above' | 'below' = viewBoxY < 130 ? 'below' : 'above'
  tooltipState.x = x
  tooltipState.y = y
  tooltipState.position = position
}

function onHover(dim: string, point: { x: number; y: number }) {
  const idx = props.dimensions.indexOf(dim)
  if (idx === -1) return
  const score = props.scores[idx] ?? 0
  const meta = props.meta?.[dim] ?? {}
  tooltipState.name = dim
  tooltipState.score = score
  tooltipState.trend = meta.trend ?? 0
  tooltipState.confidence = meta.confidence ?? 50
  positionTooltip(point.x, point.y)
  tooltipState.visible = true
  highlightDim(dim, true)
}

/* 整图热区：指针落在雷达盘面内（含轴线、顶点、标签及其间空白）时，
   按极角归入最近的维度扇区触发 Tooltip，不再依赖精确命中细线/圆点。
   命中半径覆盖到标签外缘，仅四角空白不触发。 */
const POINTER_HIT_RADIUS = MAX_RADIUS + LABEL_OFFSET + 30

const activeDim = ref<string | null>(null)

function onPointerMove(event: PointerEvent) {
  if (!svgRef.value) return
  const rect = svgRef.value.getBoundingClientRect()
  if (rect.width === 0 || rect.height === 0) return
  // client 坐标 → viewBox 坐标（360x360）
  const vx = ((event.clientX - rect.left) / rect.width) * 360
  const vy = ((event.clientY - rect.top) / rect.height) * 360
  const dx = vx - CENTER
  const dy = vy - CENTER
  if (Math.hypot(dx, dy) > POINTER_HIT_RADIUS) {
    onPointerLeave()
    return
  }
  const idx = nearestDimIndex(dx, dy)
  const dim = props.dimensions[idx]
  if (!dim || dim === activeDim.value) return
  if (activeDim.value) highlightDim(activeDim.value, false)
  activeDim.value = dim
  onHover(dim, vertexPoints.value[idx])
}

function nearestDimIndex(dx: number, dy: number): number {
  // SVG y 轴向下，dim 0 位于正上方（-90°）；以相邻轴线夹角的平分线划分扇区
  const step = 360 / numDims.value
  const rel = ((Math.atan2(dy, dx) * 180) / Math.PI + 90 + 360) % 360
  return Math.round(rel / step) % numDims.value
}

function onPointerLeave() {
  if (!activeDim.value) return
  onLeave(activeDim.value)
  activeDim.value = null
}

function onLeave(dim: string) {
  tooltipState.visible = false
  highlightDim(dim, false)
}

function highlightDim(dim: string, on: boolean) {
  if (!wrapRef.value) return
  const sel = `.radar-vertex[data-dim="${dim}"], .radar-axis[data-dim="${dim}"], .radar-label-group[data-dim="${dim}"]`
  wrapRef.value.querySelectorAll(sel).forEach((el) => {
    el.classList.toggle('is-hovered', on)
  })
}

/* ============================================================
   挂载
   ============================================================ */
onMounted(() => {
  // 等一帧确保模板里的 ref 已就位
  requestAnimationFrame(() => {
    startCountUp()
  })
})

defineExpose({
  updateScores(newScores: number[]) {
    newScores.forEach((score, i) => {
      const el = scoreElements.value[i]
      if (el) animateNumber(el, score, 1200)
    })
    if (dataPolygonRef.value) {
      animatePolygon(props.scores, newScores, 600)
    }
  },
})
</script>

<style scoped lang="scss">
/* ============================================================
   容器
   ============================================================ */
.radar-wrap {
  position: relative;
  width: 100%;
}

.radar-svg {
  width: 100%;
  max-width: 400px;
  height: auto;
  display: block;
  margin: 0 auto;
  /* 垂直滚动交给浏览器，指针追踪仅响应水平位移/悬停 */
  touch-action: pan-y;
}

/* ============================================================
   A. 入场动画
   ============================================================ */
@keyframes radar-grid-fade {
  from { opacity: 0; transform: scale(0.85); }
  to   { opacity: 1; transform: scale(1); }
}

.radar-grid-line {
  transform-origin: 180px 180px;
  opacity: 0;
  animation: radar-grid-fade 0.45s ease-out forwards;
}

@keyframes radar-fade-in {
  from { opacity: 0; }
  to   { opacity: 1; }
}

.radar-tick {
  fill: #94a3b8;
  font-size: 10px;
  font-weight: 500;
  opacity: 0;
  animation: radar-fade-in 0.35s ease-out 0.45s forwards;
}
.radar-grid-line[data-i="0"] { animation-delay: 0.00s; }
.radar-grid-line[data-i="1"] { animation-delay: 0.08s; }
.radar-grid-line[data-i="2"] { animation-delay: 0.16s; }
.radar-grid-line[data-i="3"] { animation-delay: 0.24s; }

@keyframes radar-axis-draw {
  from { stroke-dashoffset: 120; }
  to   { stroke-dashoffset: 0; }
}

.radar-axis {
  stroke-dasharray: 120;
  stroke-dashoffset: 120;
  animation: radar-axis-draw 0.55s ease-out forwards;
  transition: stroke 0.2s ease, stroke-width 0.2s ease, opacity 0.2s ease;
}
.radar-axis[data-i="0"] { animation-delay: 0.30s; }
.radar-axis[data-i="1"] { animation-delay: 0.40s; }
.radar-axis[data-i="2"] { animation-delay: 0.50s; }
.radar-axis[data-i="3"] { animation-delay: 0.60s; }
.radar-axis[data-i="4"] { animation-delay: 0.70s; }

.radar-axis.is-hovered {
  stroke: #0754fe;
  stroke-width: 2.5;
  opacity: 1;
}

@keyframes radar-polygon-draw {
  from { stroke-dashoffset: 1; }
  to   { stroke-dashoffset: 0; }
}

@keyframes radar-polygon-fade {
  from { fill-opacity: 0; }
  to   { fill-opacity: 1; }
}

.radar-data-polygon {
  stroke-dasharray: 1;
  stroke-dashoffset: 1;
  fill-opacity: 0;
  animation:
    radar-polygon-draw 1.05s ease-out 0.75s forwards,
    radar-polygon-fade 0.55s ease-out 1.55s forwards;
  transition: filter 0.25s ease;
}

@keyframes radar-vertex-pop {
  0%   { r: 0; opacity: 0; }
  70%  { r: 6; opacity: 1; }
  100% { r: 4; opacity: 1; }
}

.radar-vertex {
  opacity: 0;
  transition: r 0.2s ease, filter 0.2s ease;
}
.radar-vertex[data-i="0"] { animation: radar-vertex-pop 0.45s cubic-bezier(0.34, 1.56, 0.64, 1) 1.00s forwards; }
.radar-vertex[data-i="1"] { animation: radar-vertex-pop 0.45s cubic-bezier(0.34, 1.56, 0.64, 1) 1.10s forwards; }
.radar-vertex[data-i="2"] { animation: radar-vertex-pop 0.45s cubic-bezier(0.34, 1.56, 0.64, 1) 1.20s forwards; }
.radar-vertex[data-i="3"] { animation: radar-vertex-pop 0.45s cubic-bezier(0.34, 1.56, 0.64, 1) 1.30s forwards; }
.radar-vertex[data-i="4"] { animation: radar-vertex-pop 0.45s cubic-bezier(0.34, 1.56, 0.64, 1) 1.40s forwards; }

.radar-vertex.is-hovered {
  r: 7;
  filter: drop-shadow(0 0 6px rgba(7, 84, 246, 0.7));
}

.radar-label-group {
  opacity: 0;
  animation: radar-grid-fade 0.35s ease-out forwards;
  transition: opacity 0.2s ease;
}
.radar-label-group[data-i="0"] { animation-delay: 1.20s; }
.radar-label-group[data-i="1"] { animation-delay: 1.30s; }
.radar-label-group[data-i="2"] { animation-delay: 1.40s; }
.radar-label-group[data-i="3"] { animation-delay: 1.50s; }
.radar-label-group[data-i="4"] { animation-delay: 1.60s; }

.radar-label-group.is-hovered .radar-label-name {
  fill: #0648e8;
  font-weight: 700;
}

/* ============================================================
   B. 持续微动效
   ============================================================ */
@keyframes radar-vertex-breathe {
  0%, 100% { r: 4; }
  50%      { r: 5.4; }
}

.radar-vertex {
  animation:
    radar-vertex-pop 0.45s cubic-bezier(0.34, 1.56, 0.64, 1) forwards,
    radar-vertex-breathe 2.6s ease-in-out infinite;
}
.radar-vertex[data-i="0"] { animation-delay: 1.00s, 1.90s; }
.radar-vertex[data-i="1"] { animation-delay: 1.10s, 2.05s; }
.radar-vertex[data-i="2"] { animation-delay: 1.20s, 2.20s; }
.radar-vertex[data-i="3"] { animation-delay: 1.30s, 2.35s; }
.radar-vertex[data-i="4"] { animation-delay: 1.40s, 2.50s; }

@keyframes radar-gradient-shift {
  0%, 100% { stop-color: #0754fe; stop-opacity: 0.18; }
  50%      { stop-color: #2a7cff; stop-opacity: 0.26; }
}

#radarGradientStopA {
  animation: radar-gradient-shift 4.5s ease-in-out infinite;
}

@keyframes radar-stroke-glow {
  0%, 100% { filter: drop-shadow(0 0 0px rgba(7, 84, 246, 0)); }
  50%      { filter: drop-shadow(0 0 3px rgba(7, 84, 246, 0.35)); }
}

.radar-data-polygon {
  animation:
    radar-polygon-draw 1.05s ease-out 0.75s forwards,
    radar-polygon-fade 0.55s ease-out 1.55s forwards,
    radar-stroke-glow 3.6s ease-in-out 2.1s infinite;
}

/* ============================================================
   C. Tooltip（玻璃质感）
   ============================================================ */
.radar-tooltip {
  position: absolute;
  z-index: 20;
  min-width: 184px;
  padding: 12px 14px;
  pointer-events: none;
  color: var(--ea-text-primary);
  background: rgba(255, 255, 255, 0.78);
  border: 1px solid rgba(255, 255, 255, 0.6);
  border-radius: 12px;
  box-shadow:
    0 12px 32px rgba(7, 84, 246, 0.14),
    0 2px 8px rgba(15, 23, 42, 0.05),
    inset 0 1px 0 rgba(255, 255, 255, 0.7);
  backdrop-filter: blur(14px) saturate(180%);
  -webkit-backdrop-filter: blur(14px) saturate(180%);
  transform: translate(-50%, calc(-100% - 14px));
  opacity: 0;
  transition: opacity 0.18s ease, transform 0.18s ease;
}

.radar-tooltip[hidden] { display: none; }

.radar-tooltip.is-visible {
  opacity: 1;
  transform: translate(-50%, calc(-100% - 18px));
}

.radar-tooltip.is-below {
  transform: translate(-50%, 14px);
}
.radar-tooltip.is-below.is-visible {
  transform: translate(-50%, 18px);
}

.radar-tooltip::after {
  position: absolute;
  bottom: -6px;
  left: 50%;
  width: 12px;
  height: 12px;
  content: '';
  transform: translateX(-50%) rotate(45deg);
  background: rgba(255, 255, 255, 0.78);
  border-right: 1px solid rgba(7, 84, 246, 0.1);
  border-bottom: 1px solid rgba(7, 84, 246, 0.1);
  backdrop-filter: blur(14px) saturate(180%);
  -webkit-backdrop-filter: blur(14px) saturate(180%);
}

.radar-tooltip.is-below::after {
  top: -6px;
  bottom: auto;
  border-top: 1px solid rgba(7, 84, 246, 0.1);
  border-left: 1px solid rgba(7, 84, 246, 0.1);
  border-right: none;
  border-bottom: none;
}

.radar-tooltip__name {
  margin-bottom: 8px;
  color: var(--ea-text-primary);
  font-size: 13px;
  font-weight: 700;
  letter-spacing: 0.02em;
}

.radar-tooltip__row {
  display: flex;
  gap: 8px;
  align-items: center;
  color: var(--ea-text-secondary);
  font-size: 12px;
  line-height: 1.6;
}

.radar-tooltip__row + .radar-tooltip__row { margin-top: 4px; }

.radar-tooltip__label {
  min-width: 38px;
  color: var(--ea-text-tertiary);
}

.radar-tooltip__value {
  color: var(--ea-primary);
  font-size: 14px;
  font-weight: 700;
}

.radar-tooltip__suffix {
  color: var(--ea-text-tertiary);
}

.radar-tooltip__trend {
  color: #16a34a;
  font-weight: 600;
}

.radar-tooltip__trend.is-down { color: #dc2626; }
.radar-tooltip__trend.is-flat { color: var(--ea-text-tertiary); }

.radar-tooltip__bar {
  display: inline-block;
  flex: 1;
  height: 5px;
  overflow: hidden;
  border-radius: 999px;
  background: rgba(7, 84, 246, 0.08);
}

.radar-tooltip__bar-fill {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: linear-gradient(90deg, #6b9afe, #2a7cff);
  transition: width 0.3s ease;
}

/* ============================================================
   减少动效偏好
   ============================================================ */
@media (prefers-reduced-motion: reduce) {
  .radar-grid-line,
  .radar-axis,
  .radar-tick,
  .radar-data-polygon,
  .radar-vertex,
  .radar-label-group {
    animation: none !important;
    opacity: 1 !important;
    transform: none !important;
    stroke-dashoffset: 0 !important;
    fill-opacity: 1 !important;
  }
  #radarGradientStopA { animation: none !important; }
}
</style>
