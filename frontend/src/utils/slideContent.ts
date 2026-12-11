import { sanitizeSlideHtml } from '@/utils/sanitize'

/**
 * 课件页（CourseSlide）内容统一解析器。
 *
 * 背景：course_slide 的 content_md 存在三个课程家族，格式互不统一——
 * 1. 旧种子课程：纯文本单行；
 * 2. 标准生成课程：Markdown，且混入制作者元数据行
 *    （视觉提示 / 讲者备注 / 来源章节 / 知识来源），这些不是学员内容；
 * 3. Phase 4 RAG 课程：存储 codec（"## 小节" + JSON payload 行），根本不是展示数据。
 *
 * content_html 才是统一的展示层（CourseSlides 已按此共识实现）。
 * 本解析器因此优先解析 content_html，仅在 HTML 缺失时清洗 content_md 兜底，
 * 保证任何历史数据在 legacy 播放器中都能一致渲染。
 */

export interface LegacySlideContent {
  /** 副标题（cover）/ 摘要（content）：第一段非元数据正文 */
  subtitle: string
  /** 要点列表 */
  bullets: string[]
  /** 去掉标题、要点与元数据后的剩余正文段落 */
  body: string[]
  /** 来源章节（页脚展示） */
  sourceChapter: string
  /**
   * 非结构化富文本 HTML（已消毒、已剥除自带 h1/h2 避免与外层标题重复）。
   * 非空时模板应走 v-html 原样渲染分支。
   */
  richHtml: string
}

/** 制作者元数据行标签（标准生成课程家族混入的非学员内容） */
const META_LABEL_RE = /^(视觉提示|讲者备注|来源章节|知识来源)\s*[:：]\s*/

/** 判断一行是否为制作者元数据行。供只做逐行清洗的消费方（如沉浸式阅读页）复用。 */
export function isSlideMetadataLine(line: string): boolean {
  return META_LABEL_RE.test(line.trim())
}

function emptyContent(): LegacySlideContent {
  return {
    subtitle: '',
    bullets: [],
    body: [],
    sourceChapter: '',
    richHtml: '',
  }
}

/**
 * 按元数据标签分流一段文本；返回 true 表示该段已被消费（不应进入正文）。
 * 视觉提示 / 讲者备注 / 知识来源是制作者私有信息，与学习内容无关，直接丢弃；
 * 仅来源章节（有意义的出处）保留到 out.sourceChapter。
 */
function routeMetaText(text: string, out: LegacySlideContent): boolean {
  const match = text.match(META_LABEL_RE)
  if (!match) return false
  if (match[1] === '来源章节') out.sourceChapter = out.sourceChapter || text.slice(match[0].length).trim()
  return true
}

function normalizeText(value: string): string {
  return value.replace(/\s+/g, ' ').trim()
}

/** content_md 中的存储 codec 行（JSON payload / JSON 字符串字面量）不是展示内容 */
function isJsonCodecLine(line: string): boolean {
  if (!line.startsWith('{') && !line.startsWith('[') && !line.startsWith('"')) return false
  try {
    JSON.parse(line)
    return true
  } catch {
    return false
  }
}

/**
 * 从结构化展示 HTML（h1/h2 + ul/ol + p + 元数据段落）提取内容。
 * 返回 null 表示 HTML 不是结构化模板（调用方应走 rich 或 markdown 分支）。
 */
function parseStructuredHtml(container: HTMLElement, out: LegacySlideContent): LegacySlideContent | null {
  const list = container.querySelector('ul, ol')
  if (!list) return null

  for (const li of Array.from(list.querySelectorAll('li'))) {
    const text = normalizeText(li.textContent ?? '')
    if (text) out.bullets.push(text)
  }

  const paragraphs: string[] = []
  for (const element of Array.from(container.querySelectorAll('p'))) {
    const text = normalizeText(element.textContent ?? '')
    if (!text) continue
    if (routeMetaText(text, out)) continue
    // <small> 段落视为来源标注（部分课程家族不用"来源章节："前缀）
    if (element.querySelector('small')) {
      out.sourceChapter = out.sourceChapter || text.replace(META_LABEL_RE, '')
      continue
    }
    paragraphs.push(text)
  }

  // 独立 <small>（不在 <p> 内）也视为来源标注
  if (!out.sourceChapter) {
    const small = container.querySelector('small')
    const text = normalizeText(small?.textContent ?? '')
    if (text) out.sourceChapter = text.replace(META_LABEL_RE, '')
  }

  out.subtitle = paragraphs[0] ?? ''
  out.body = paragraphs.slice(1)
  return out
}

/**
 * 清洗 content_md 兜底分支：过滤标题、分隔线、元数据行与 JSON codec 行，
 * 支持无序（- * +）与有序（1. / 1、）列表。
 */
function parseMarkdownFallback(contentMd: string, out: LegacySlideContent): LegacySlideContent {
  const lines = contentMd.split(/\n+/).map((line) => line.trim()).filter(Boolean)
  const paragraphs: string[] = []

  for (const line of lines) {
    if (/^#{1,6}\s+/.test(line)) continue // 标题与 slide.title 重复
    if (/^[-*_]{3,}$/.test(line)) continue // 分隔线
    if (isJsonCodecLine(line)) continue // Phase 4 RAG 存储 codec，非展示内容
    if (routeMetaText(line, out)) continue

    const unordered = line.match(/^[-*+]\s+/)
    if (unordered) {
      const text = line.slice(unordered[0].length).trim()
      if (text) out.bullets.push(text)
      continue
    }
    const ordered = line.match(/^\d+[.、]\s+/)
    if (ordered) {
      const text = line.slice(ordered[0].length).trim()
      if (text) out.bullets.push(text)
      continue
    }
    paragraphs.push(line)
  }

  out.subtitle = paragraphs[0] ?? ''
  out.body = paragraphs.slice(1)
  return out
}

/**
 * 富文本分支：HTML 不是结构化模板（无列表）时原样渲染，
 * 但剥除自带的 h1/h2 —— 外层模板已用 slide.title 作标题，避免双标题。
 */
function buildRichHtml(container: HTMLElement): string {
  container.querySelectorAll('h1, h2').forEach((heading) => heading.remove())
  return container.innerHTML.trim()
}

/**
 * 解析课件页内容。优先级：
 * 1. content_html 结构化模板（含列表）→ 要点 + 元数据区块；
 * 2. content_html 非结构化富文本 → richHtml 原样渲染（剥 h1/h2）；
 * 3. content_md → 清洗后的 markdown 兜底。
 */
export function parseLegacySlideContent(slide: {
  content_md?: string | null
  content_html?: string | null
}): LegacySlideContent {
  const out = emptyContent()

  const rawHtml = (slide.content_html ?? '').trim()
  if (rawHtml) {
    const template = document.createElement('template')
    template.innerHTML = sanitizeSlideHtml(rawHtml)
    const container = document.createElement('div')
    container.appendChild(template.content.cloneNode(true))

    const structured = parseStructuredHtml(container, out)
    if (structured) return structured

    const richHtml = buildRichHtml(container)
    if (richHtml) {
      out.richHtml = richHtml
      return out
    }
    // HTML 消毒后为空 → 继续尝试 content_md
  }

  const contentMd = (slide.content_md ?? '').trim()
  if (contentMd) return parseMarkdownFallback(contentMd, out)

  return out
}

/** 课件 layout_type 到模板视觉布局的映射。未知与扩展布局统一降级为 content。 */
export type LegacySlideLayout = 'cover' | 'content' | 'summary' | 'practice'

const LAYOUT_ALIAS: Record<string, LegacySlideLayout> = {
  cover: 'cover',
  summary: 'summary',
  practice: 'practice',
}

export function normalizeSlideLayout(layoutType?: string | null): LegacySlideLayout {
  const raw = (layoutType ?? '').trim()
  if (LAYOUT_ALIAS[raw]) return LAYOUT_ALIAS[raw]
  // content / content_with_* / title_and_content 等扩展布局统一按内容页渲染
  return 'content'
}

/**
 * 阅读视图文本清洗。
 *
 * 背景：讲义正文（fallback 聚合的 content_md、后端 RAG 讲义的自由文本字段）
 * 中可能混入 HTML 片段（部分课程家族会在 md 里内嵌整段 HTML 示例文档），
 * 而阅读视图的 markdown 渲染器 html:false 会把标签转义成字面文本直接暴露给学员。
 *
 * 处理规则：
 * 1. HTML 片段 → 可读纯文本：块级标签转为段落分隔，内联标签剥壳，实体自然解码；
 * 2. 过滤 Phase 4 RAG 存储 codec 行（JSON payload）；
 * 3. 过滤制作者私有元数据行（视觉提示/讲者备注/知识来源）；
 *    来源章节保留——阅读视图中是有意义的出处信息。
 *
 * 结构保留：清洗按"段落"进行——段内换行（列表行、代码块的连续行）原样保留，
 * 仅段落边界输出空行。否则多行列表会被拆成多个独立列表，有序列表会重复编号。
 */
const READING_PRIVATE_META_RE = /^(视觉提示|讲者备注|知识来源)\s*[:：]/

/** 块级标签集合：转文本时视为段落边界 */
const READING_BLOCK_TAGS = new Set([
  'ADDRESS', 'ARTICLE', 'ASIDE', 'BLOCKQUOTE', 'DETAILS', 'DIV', 'DL', 'DT', 'DD',
  'FIELDSET', 'FIGCAPTION', 'FIGURE', 'FOOTER', 'FORM', 'H1', 'H2', 'H3', 'H4', 'H5', 'H6',
  'HEADER', 'HR', 'LI', 'MAIN', 'NAV', 'OL', 'P', 'PRE', 'SECTION', 'TABLE', 'THEAD',
  'TBODY', 'TFOOT', 'TR', 'TD', 'TH', 'UL',
])

/** 不可见标签：连同子树整体丢弃（如内嵌 HTML 文档的 head/样式） */
const READING_SKIP_TAGS = new Set([
  'HEAD', 'META', 'LINK', 'TITLE', 'SCRIPT', 'STYLE', 'NOSCRIPT', 'TEMPLATE',
])

/** 逐行清洗并保留段落结构：非空行按原顺序聚合，空行还原为段落分隔 */
function cleanReadingLines(text: string): string {
  const paragraphs: string[] = []
  let current: string[] = []
  const flush = () => {
    if (current.length) paragraphs.push(current.join('\n'))
    current = []
  }
  for (const line of text.split('\n')) {
    const trimmed = line.trim()
    if (!trimmed) {
      flush()
      continue
    }
    if (isJsonCodecLine(trimmed)) continue
    if (READING_PRIVATE_META_RE.test(trimmed)) continue
    current.push(trimmed)
  }
  flush()
  return paragraphs.join('\n\n')
}

export function normalizeReadingMarkdown(value: string): string {
  const raw = value ?? ''
  if (!raw) return ''

  const template = document.createElement('template')
  template.innerHTML = raw
  let text = raw
  if (template.content.querySelector('*')) {
    const chunks: string[] = []
    const walk = (node: Node) => {
      if (node.nodeType === Node.TEXT_NODE) {
        chunks.push(node.textContent ?? '')
        return
      }
      if (node.nodeType !== Node.ELEMENT_NODE) return
      const element = node as Element
      if (READING_SKIP_TAGS.has(element.tagName)) return
      if (element.tagName === 'BR') {
        chunks.push('\n')
        return
      }
      const isBlock = READING_BLOCK_TAGS.has(element.tagName)
      if (isBlock) chunks.push('\n\n')
      element.childNodes.forEach(walk)
      if (isBlock) chunks.push('\n\n')
    }
    template.content.childNodes.forEach(walk)
    text = chunks.join('')
  }

  return cleanReadingLines(text)
}
