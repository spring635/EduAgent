<script setup lang="ts">
import { computed } from 'vue'
import type { CourseSlide } from '@/api/course'

type LayoutType = 'cover' | 'content' | 'summary' | 'practice'

const LAYOUT_ALIAS: Record<string, LayoutType> = {
  cover: 'cover',
  content: 'content',
  summary: 'summary',
  practice: 'practice',
}
// 历史数据中可能出现的"扩展"layout（如 title_and_content / content_with_diagram
// / content_with_comparison / content_with_analogy / content_with_flow
// / p4rag_handout_v1__seed 等）在播放态统一收敛为 content；它们在 content_html
// 层面上都遵循相同的 <section><h2>...<ul>...</ul> 通用模板，所以渲染一致。
const EXTENDED_LAYOUT_FALLBACK: LayoutType = 'content'

const props = defineProps<{
  slide: CourseSlide
}>()

const layout = computed<LayoutType>(() => {
  const raw = props.slide.layout_type
  if (raw && LAYOUT_ALIAS[raw]) return LAYOUT_ALIAS[raw]
  return EXTENDED_LAYOUT_FALLBACK
})

const LAYOUT_LABEL: Record<LayoutType, string> = {
  cover: '课程目标',
  content: '本节内容',
  summary: '本节小结',
  practice: '动手实操',
}
const difficultyLabel = computed<string>(() => LAYOUT_LABEL[layout.value] ?? '本节内容')

interface StructuredSlide {
  isStructured: boolean
  isCover: boolean
  title: string
  bullets: string[]
  visualHint: string
  speakerNote: string
  sourceChapter: string
  /** 标题与列表/标注之间的额外段落（不包含 视觉提示/讲者备注/来源章节） */
  extraParagraphs: string[]
}

/** 真正结构化的内容：至少包含 h1/h2 + ul/ol，且没有 script/style/iframe 等危险标签。 */
const RICH_HTML_TAG = /<(h1|h2|h3|p|ul|ol|li|table|blockquote|section)\b/i

const hasRichHtml = computed(() => {
  const html = (props.slide.content_html || '').trim()
  if (!html) return false
  return RICH_HTML_TAG.test(html)
})

/**
 * 解析 fallback 课程普遍使用的"通用课件模板"：
 *   <section>
 *     <h1>封面标题</h1>     | <h2>章节标题</h2>
 *     <ul><li>要点…</li></ul>
 *     <p><strong>视觉提示：</strong>…</p>     （可选）
 *     <p><strong>讲者备注：</strong>…</p>     （可选）
 *     <p><small>来源章节：…</small></p>       （可选）
 *   </section>
 *
 * 通过结构化解析让所有 fallback 课程的所有章节页面都呈现一致的版式。
 * 解析过程只用最少的 DOM 工具，避免重型 DOMParser 在大批量幻灯片下拖慢首次渲染。
 */
const VISUAL_HINT_RE = /^视觉提示[：:]\s*/
const SPEAKER_NOTE_RE = /^讲者备注[：:]\s*/
const SOURCE_CHAPTER_RE = /^来源章节[：:]\s*/

function parseStructured(html: string): StructuredSlide {
  const empty: StructuredSlide = {
    isStructured: false,
    isCover: false,
    title: '',
    bullets: [],
    visualHint: '',
    speakerNote: '',
    sourceChapter: '',
    extraParagraphs: [],
  }
  if (!html) return empty

  // 用临时 div 解析（jsdom 与浏览器都支持）。
  const container = document.createElement('div')
  container.innerHTML = html
  const section = container.querySelector('section') || container
  if (!section) return empty

  const headingEl = section.querySelector('h1, h2')
  if (!headingEl) return empty
  const title = (headingEl.textContent || '').trim()
  if (!title) return empty

  // 列表要点：合并 ul/ol 的 li。heading 与列表之间允许夹 <p>，但这些 <p> 不应被当作"额外段落"。
  const listEls = Array.from(section.querySelectorAll('ul, ol'))
  const bullets: string[] = []
  for (const list of listEls) {
    for (const li of Array.from(list.children)) {
      if (li.tagName.toLowerCase() !== 'li') continue
      const text = (li.textContent || '').replace(/\s+/g, ' ').trim()
      if (text) bullets.push(text)
    }
  }
  if (bullets.length === 0) return empty

  // 标注段落：识别 <strong>视觉提示：</strong> / <strong>讲者备注：</strong> / <small>来源章节：</small>
  // 三种真实数据形态都覆盖：
  //   1) <p><strong>视觉提示：</strong>正文</p>  → strong 仅含标签，正文是兄弟文本
  //   2) <p><small>来源章节：X</small></p>       → small 同时含标签与值
  //   3) <p><small>来源章节：</small>X</p>       → small 仅含标签，X 是兄弟文本
  let visualHint = ''
  let speakerNote = ''
  let sourceChapter = ''
  const seenNotes = new WeakSet<HTMLElement>()

  for (const p of Array.from(section.querySelectorAll('p'))) {
    const strong = p.querySelector('strong')
    const small = p.querySelector('small')
    const strongText = (strong?.textContent || '').trim()
    const smallText = (small?.textContent || '').trim()
    const pText = (p.textContent || '').trim()

    if (strong && VISUAL_HINT_RE.test(strongText)) {
      // 优先取 strong 之后的兄弟文本
      visualHint = pText.startsWith(strongText)
        ? pText.slice(strongText.length).trim()
        : strongText.replace(VISUAL_HINT_RE, '').trim()
      seenNotes.add(p)
      continue
    }
    if (strong && SPEAKER_NOTE_RE.test(strongText)) {
      speakerNote = pText.startsWith(strongText)
        ? pText.slice(strongText.length).trim()
        : strongText.replace(SPEAKER_NOTE_RE, '').trim()
      seenNotes.add(p)
      continue
    }
    if (small && SOURCE_CHAPTER_RE.test(smallText)) {
      // 来源章节的值可能在 small 内，也可能在 small 外的兄弟文本中
      sourceChapter = smallText.replace(SOURCE_CHAPTER_RE, '').trim()
        || (pText.startsWith(smallText) ? pText.slice(smallText.length).trim() : '')
      seenNotes.add(p)
      continue
    }
  }

  // 收集 heading 与 list 之间、且不在任何 list 内的额外段落
  const extraParagraphs: string[] = []
  for (const p of Array.from(section.querySelectorAll('p'))) {
    if (seenNotes.has(p)) continue
    if (p.querySelector('ul, ol')) continue
    const text = (p.textContent || '').replace(/\s+/g, ' ').trim()
    if (text) extraParagraphs.push(text)
  }

  return {
    isStructured: true,
    isCover: headingEl.tagName.toLowerCase() === 'h1',
    title,
    bullets,
    visualHint,
    speakerNote,
    sourceChapter,
    extraParagraphs,
  }
}

const structured = computed<StructuredSlide>(() => {
  return parseStructured(props.slide.content_html || '')
})

interface ParsedContent {
  subtitle: string
  bullets: string[]
  body: string[]
}

/**
 * Markdown 兜底分支：当 content_html 没有可识别的结构时，从 content_md 解析出
 * 标题/要点/正文，保持与历史一致的版式。
 */
const parsed = computed<ParsedContent>(() => {
  const raw = (props.slide.content_md || props.slide.content_html || '').replace(/<[^>]+>/g, ' ').trim()
  if (!raw) return { subtitle: '', bullets: [], body: [] }

  const lines = raw.split(/\n+/).map((line) => line.trim()).filter(Boolean)
  const bullets: string[] = []
  const body: string[] = []
  let subtitle = ''

  for (const line of lines) {
    if (/^#{1,6}\s+/.test(line)) continue
    if (/^[-*_]{3,}$/.test(line)) continue
    if (/^[-*+]\s+/.test(line)) {
      bullets.push(line.replace(/^[-*+]\s+/, '').trim())
      continue
    }
    if (!subtitle) subtitle = line
    else body.push(line)
  }

  if (bullets.length === 0 && body.length === 0 && subtitle) {
    const chunks = subtitle
      .split(/(?<=[。！？!?])\s*|\n+/)
      .map((chunk) => chunk.trim())
      .filter((chunk) => chunk && chunk.length > 1)
    if (chunks.length > 1) bullets.push(...chunks)
    else body.push(subtitle)
    if (chunks.length > 1) subtitle = ''
    else subtitle = ''
  } else if (bullets.length === 0 && body.length > 0) {
    subtitle = body[0]
    body.splice(0, 1)
  }

  // 超长 bullet 按句子再切分，避免单条撑破排版
  const expanded: string[] = []
  for (const bullet of bullets) {
    if (bullet.length > 90 && /[。；;]/.test(bullet)) {
      const parts = bullet.split(/(?<=[。；;])\s*/).map((p) => p.trim()).filter(Boolean)
      if (parts.length > 1) { expanded.push(...parts); continue }
    }
    expanded.push(bullet)
  }

  return { subtitle, bullets: expanded, body }
})

const BULLET_MAX_INLINE_LENGTH = 60
const BULLET_SPLIT_SENTENCES = 2

function splitBullet(bullet: string): string[] {
  const text = bullet.trim()
  if (!text) return []
  if (text.length <= BULLET_MAX_INLINE_LENGTH) return [text]
  const matches = text.match(/[^。！？!?；;]+[。！？!?；;]?/g) || [text]
  const lines: string[] = []
  let buffer = ''
  let segmentIndex = 0
  for (const segment of matches) {
    if (!segment) { segmentIndex += 1; continue }
    if (buffer.length === 0) buffer = segment
    else if (buffer.length + segment.length > BULLET_MAX_INLINE_LENGTH) {
      lines.push(buffer)
      buffer = segment
    } else buffer += segment
    segmentIndex += 1
    if (lines.length >= BULLET_SPLIT_SENTENCES) {
      const rest = [buffer, ...matches.slice(segmentIndex)].join('')
      lines.push(rest)
      buffer = ''
      break
    }
  }
  if (buffer) lines.push(buffer)
  return lines.length > 0 ? lines : [text]
}

const bulletsAsLines = computed<string[]>(() => parsed.value.bullets.flatMap(splitBullet))

/** 结构化分支下的要点行（统一按句子切分） */
const structuredBulletsAsLines = computed<string[]>(() =>
  structured.value.bullets.flatMap(splitBullet),
)

/** 富 HTML 兜底：直接 v-html，但套上 markdown 分支的视觉风格。 */
const richHtml = computed(() => {
  const html = props.slide.content_html || ''
  if (!html) return ''
  // 去掉首个 <h1>/<h2>：外层已用 slide.title 作为标题，重复的 heading 会造成双渲染。
  // 真实 fallback 课程 content_html 都是 <section><h1|h2>...</h1|h2>...</section> 这种结构。
  return html.replace(/<(h1|h2)\b[^>]*>[\s\S]*?<\/\1>/, '')
})

const renderMode = computed<'structured' | 'rich' | 'markdown'>(() => {
  if (structured.value.isStructured) return 'structured'
  if (hasRichHtml.value) return 'rich'
  return 'markdown'
})
</script>

<template>
  <div class="rv-slide" :class="`rv-slide--${layout}`">
    <!--
      三大渲染分支（renderMode 决定）：
      1) structured: 通用课件模板（h1/h2 + ul + 视觉提示/讲者备注/来源章节）→ 字段化版式
      2) rich:      其他富 HTML（无结构化字段）→ 用 markdown 分支的版式展示 v-html
      3) markdown:  纯文本/无 HTML → 历史 markdown 解析分支
    -->
    <div class="rv-slide__meta">
      <span class="rv-slide__page">第 {{ slide.slide_no }} 页</span>
      <span class="rv-slide__difficulty">{{ difficultyLabel }}</span>
    </div>

    <template v-if="renderMode === 'structured'">
      <h1 v-if="layout === 'cover'" class="rv-slide__title">{{ slide.title || structured.title }}</h1>
      <h2 v-else class="rv-slide__heading">{{ slide.title || structured.title }}</h2>

      <p
        v-if="structured.extraParagraphs.length"
        class="rv-slide__subheading"
      >
        {{ structured.extraParagraphs[0] }}
      </p>

      <ul
        v-if="layout === 'cover' && structuredBulletsAsLines.length"
        class="rv-slide__cover-points"
      >
        <li
          v-for="(point, idx) in structuredBulletsAsLines"
          :key="`cover-${idx}`"
          class="rv-slide__cover-point"
        >
          <span class="rv-slide__cover-dot" />
          <span>{{ point }}</span>
        </li>
      </ul>

      <ul
        v-else-if="structuredBulletsAsLines.length"
        class="rv-slide__points"
      >
        <li
          v-for="(point, idx) in structuredBulletsAsLines"
          :key="`point-${idx}`"
        >
          <span class="rv-slide__point-bullet" />
          <span>{{ point }}</span>
        </li>
      </ul>

      <footer v-if="structured.sourceChapter" class="rv-slide__source">
        <span class="rv-slide__source-label">来源章节</span>
        <span>{{ structured.sourceChapter }}</span>
      </footer>
    </template>

    <template v-else-if="renderMode === 'rich'">
      <!--
        富 HTML 兜底：仅显示 slide.title + 原始 content_html，
        避免与解析后的标题/要点/正文产生重复渲染。
        .rv-slide__raw 内部用 :deep() 限定 h1/h2/p/ul/li 的样式与 markdown 分支一致。
      -->
      <h1 v-if="layout === 'cover'" class="rv-slide__title">{{ slide.title }}</h1>
      <h2 v-else class="rv-slide__heading">{{ slide.title }}</h2>

      <div
        class="rv-slide__raw"
        :class="{ 'rv-slide__raw--cover': layout === 'cover' }"
        v-html="richHtml"
      />
    </template>

    <template v-else>
      <p
        v-if="layout === 'cover' && parsed.subtitle"
        class="rv-slide__subtitle"
      >
        {{ parsed.subtitle }}
      </p>
      <h1
        v-else-if="layout === 'cover'"
        class="rv-slide__title"
      >
        {{ slide.title }}
      </h1>

      <h2
        v-if="layout !== 'cover'"
        class="rv-slide__heading"
      >
        {{ slide.title }}
      </h2>
      <p
        v-if="layout !== 'cover' && parsed.subtitle"
        class="rv-slide__subheading"
      >
        {{ parsed.subtitle }}
      </p>

      <ul
        v-if="layout === 'cover' && bulletsAsLines.length"
        class="rv-slide__cover-points"
      >
        <li
          v-for="(point, idx) in bulletsAsLines"
          :key="`cover-${idx}`"
          class="rv-slide__cover-point"
        >
          <span class="rv-slide__cover-dot" />
          <span>{{ point }}</span>
        </li>
      </ul>

      <ul
        v-else-if="['content', 'summary', 'practice'].includes(layout) && bulletsAsLines.length"
        class="rv-slide__points"
      >
        <li
          v-for="(point, idx) in bulletsAsLines"
          :key="`point-${idx}`"
        >
          <span class="rv-slide__point-bullet" />
          <span>{{ point }}</span>
        </li>
      </ul>

      <div
        v-if="layout !== 'cover' && parsed.body.length"
        class="rv-slide__body"
      >
        <p
          v-for="(paragraph, idx) in parsed.body"
          :key="`body-${idx}`"
        >
          {{ paragraph }}
        </p>
      </div>

      <aside
        v-if="layout === 'summary'"
        class="rv-slide__example"
      >
        <span class="rv-slide__example-label">本节回顾</span>
        <p>{{ parsed.bullets[parsed.bullets.length - 1] || parsed.subtitle || '请结合前面的要点继续学习。' }}</p>
      </aside>

      <aside
        v-else-if="layout === 'practice' && parsed.bullets.length"
        class="rv-slide__example"
      >
        <span class="rv-slide__example-label">行动清单</span>
        <p>请按上述 {{ parsed.bullets.length }} 个步骤完成实操，并把产出沉淀到课程作业中。</p>
      </aside>
    </template>
  </div>
</template>

<style scoped lang="scss">
.rv-slide {
  --rv-ink: #0f1a2c;
  --rv-muted: #53657f;
  --rv-accent: #2563eb;
  --rv-accent-soft: rgba(37, 99, 235, 0.1);
  --rv-accent-warm: #d97706;
  --rv-border: rgba(148, 163, 184, 0.25);
  --rv-bg-soft: #f8fafc;

  width: 100%;
  height: 100%;
  padding: 32px 40px;
  color: var(--rv-ink);
  font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', 'PingFang SC', 'Microsoft YaHei', sans-serif;
  line-height: 1.55;
  display: flex;
  flex-direction: column;
  box-sizing: border-box;
  overflow: hidden;
  min-height: 0;
}

.rv-slide__meta {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 18px;
  color: var(--rv-muted);
  font-size: 13px;
}

.rv-slide__page {
  padding: 4px 10px;
  border: 1px solid var(--rv-border);
  border-radius: 20px;
  font-weight: 500;
  font-variant-numeric: tabular-nums;
}

.rv-slide__difficulty {
  padding: 4px 10px;
  background: var(--rv-accent-soft);
  color: var(--rv-accent);
  border-radius: 20px;
  font-weight: 600;
  font-size: 12px;
}

.rv-slide__subtitle {
  margin: 0 0 16px;
  color: var(--rv-accent);
  font-size: 18px;
  font-weight: 600;
}

.rv-slide__title {
  margin: 0 0 28px;
  font-size: clamp(28px, 4.6vw, 52px);
  font-weight: 800;
  line-height: 1.15;
  letter-spacing: -1px;
  background: linear-gradient(135deg, #1e3a5f 0%, #2563eb 100%);
  -webkit-background-clip: text;
  -webkit-text-fill-color: transparent;
  background-clip: text;
}

.rv-slide__heading {
  margin: 0 0 18px;
  font-size: clamp(22px, 2.6vw, 34px);
  font-weight: 700;
  line-height: 1.3;
  letter-spacing: -0.5px;
  color: var(--rv-ink);
  overflow-wrap: anywhere;
}

.rv-slide__subheading {
  margin: 0 0 18px;
  color: var(--rv-muted);
  font-size: clamp(13px, 1.4vw, 16px);
  line-height: 1.7;
  overflow-wrap: anywhere;
}

.rv-slide__points {
  margin: 0;
  padding: 0;
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 12px;
  flex: 1;
  min-height: 0;
  overflow: hidden;
}

.rv-slide__points li {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  font-size: clamp(14px, 1.4vw, 18px);
  line-height: 1.6;
  color: var(--rv-ink);
  overflow-wrap: anywhere;
}

.rv-slide__point-bullet {
  flex-shrink: 0;
  width: 8px;
  height: 8px;
  margin-top: 9px;
  background: var(--rv-accent);
  border-radius: 50%;
}

.rv-slide__body {
  margin-top: 18px;
  color: var(--rv-muted);
  font-size: clamp(13px, 1.3vw, 16px);
  line-height: 1.7;
  min-height: 0;
  overflow: hidden;
}

.rv-slide__body p {
  margin: 0 0 8px;
}

.rv-slide__cover-points {
  margin: 0;
  padding: 0;
  list-style: none;
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 14px;
  max-width: 760px;
  margin: 0 auto;
}

.rv-slide__cover-point {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 12px 16px;
  background: rgba(255, 255, 255, 0.7);
  backdrop-filter: blur(4px);
  border: 1px solid var(--rv-border);
  border-radius: 10px;
  text-align: left;
  font-size: clamp(13px, 1.3vw, 16px);
  line-height: 1.55;
  min-height: 0;
  overflow: hidden;
  color: var(--rv-ink);
}

.rv-slide__cover-dot {
  flex-shrink: 0;
  width: 8px;
  height: 8px;
  margin-top: 7px;
  background: var(--rv-accent);
  border-radius: 50%;
}

.rv-slide__example {
  margin-top: 16px;
  padding: 12px 16px;
  background: linear-gradient(135deg, #fef3c7 0%, #fde68a 100%);
  border-left: 4px solid var(--rv-accent-warm);
  border-radius: 8px;
  flex-shrink: 0;
}

.rv-slide__example--hint {
  background: linear-gradient(135deg, #eff6ff 0%, #dbeafe 100%);
  border-left-color: var(--rv-accent);
}

.rv-slide__example--note {
  background: linear-gradient(135deg, #f0fdf4 0%, #dcfce7 100%);
  border-left-color: #16a34a;
}

.rv-slide__example-label {
  display: inline-block;
  margin-bottom: 4px;
  color: #92400e;
  font-size: 12px;
  font-weight: 700;
  letter-spacing: 0.5px;
  text-transform: uppercase;
}

.rv-slide__example--hint .rv-slide__example-label {
  color: var(--rv-accent);
}

.rv-slide__example--note .rv-slide__example-label {
  color: #15803d;
}

.rv-slide__example p {
  margin: 0;
  color: #78350f;
  font-size: 14px;
  line-height: 1.55;
}

.rv-slide__example--hint p {
  color: #1e3a5f;
}

.rv-slide__example--note p {
  color: #14532d;
}

.rv-slide__source {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  margin-top: 16px;
  padding: 6px 12px;
  align-self: flex-start;
  color: var(--rv-muted);
  font-size: 12px;
  background: var(--rv-bg-soft);
  border-radius: 999px;
  flex-shrink: 0;
}

.rv-slide__source-label {
  font-weight: 600;
  color: var(--rv-accent);
}

/* rich-html 兜底分支：限制 v-html 内容不超过可视区，且字体大小合理 */
.rv-slide__raw {
  margin-top: 16px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  color: var(--rv-ink);
  font-size: clamp(13px, 1.3vw, 16px);
  line-height: 1.7;
  min-height: 0;
  overflow: hidden;
}

/*
 * 注：首个子元素的 h1/h2 已被 richHtml 计算属性剥离（外层 slide.title 已作为标题），
 * 因此这里不再需要 :deep 选择器去隐藏。
 */

.rv-slide__raw :deep(h1),
.rv-slide__raw :deep(h2),
.rv-slide__raw :deep(h3) {
  margin: 0 0 8px;
  font-weight: 700;
  line-height: 1.3;
  color: var(--rv-ink);
  overflow-wrap: anywhere;
}

.rv-slide__raw :deep(h1) {
  font-size: clamp(22px, 2.6vw, 32px);
}

.rv-slide__raw :deep(h2) {
  font-size: clamp(18px, 2vw, 26px);
}

.rv-slide__raw :deep(h3) {
  font-size: clamp(15px, 1.6vw, 20px);
}

.rv-slide__raw :deep(p) {
  margin: 0 0 6px;
}

.rv-slide__raw :deep(ul),
.rv-slide__raw :deep(ol) {
  margin: 0 0 6px;
  padding-left: 22px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.rv-slide__raw :deep(li) {
  overflow-wrap: anywhere;
}

/* ===== Cover ===== */
.rv-slide--cover {
  justify-content: center;
  text-align: center;
  background: linear-gradient(135deg, #eff6ff 0%, #f0fdfa 50%, #fef3c7 100%);
}

.rv-slide--cover .rv-slide__meta {
  justify-content: center;
  margin-bottom: 24px;
}

/* ===== Summary ===== */
.rv-slide--summary {
  background: linear-gradient(135deg, #f0f9ff 0%, #e0f2fe 100%);
}

/* ===== Practice ===== */
.rv-slide--practice {
  background: linear-gradient(135deg, #fff7ed 0%, #ffedd5 100%);
}
</style>
