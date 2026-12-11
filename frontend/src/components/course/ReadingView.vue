<template>
  <div class="reading-view" data-testid="reading-view">
    <main class="reading-view__content" ref="contentRef">
      <div v-if="!handout" class="reading-view__empty">
        <el-empty description="暂无讲义内容" />
      </div>
      <article
        v-else
        ref="articleRef"
        class="typora-content"
        v-html="renderedHtml"
      />
    </main>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ElEmpty } from 'element-plus'
import type { RagHandout } from '@/api/course'
import MarkdownIt from 'markdown-it'
import hljs from 'highlight.js'

const props = defineProps<{
  handout: RagHandout | null
  /** 当前应高亮的章节 ID（由父组件根据模式状态传入） */
  activeChapterId?: string | null
}>()

const emit = defineEmits<{
  'chapter-change': [chapterId: string | null]
}>()

const contentRef = ref<HTMLElement | null>(null)
const articleRef = ref<HTMLElement | null>(null)

/**
 * 把 handout 渲染为 HTML。
 * 设计要点：
 * 1. 章节标题用 markdown `## title`，再通过自定义 heading_open 渲染规则
 *    注入 `id` 和 `data-chapter-id`，避免被 markdown-it 的 `html: false` 转义。
 * 2. "学习目标"、"课堂例子" 等二级/三级标题不会被注入章节 ID，
 *    因为我们只对出现在第一个 `---` 分隔线之后的 h2 计数。
 */
const renderedHtml = computed(() => {
  if (!props.handout) return ''

  const handout = props.handout
  const chapterIds = handout.chapters.map((c) => c.chapter_id)
  const parts: string[] = []

  // ===== 标题区 =====
  parts.push(`# ${handout.title}`)
  if (handout.summary) {
    parts.push(`> ${handout.summary}`)
  }
  if (handout.learning_objectives?.length) {
    parts.push('## 学习目标')
    handout.learning_objectives.forEach((obj) => {
      parts.push(`- ${obj}`)
    })
  }
  parts.push('---')

  // ===== 章节正文 =====
  handout.chapters.forEach((chapter) => {
    parts.push(`## ${chapter.title}`)

    if (chapter.learning_objectives?.length) {
      parts.push('**学习目标：**')
      chapter.learning_objectives.forEach((obj) => {
        parts.push(`- ${obj}`)
      })
      parts.push('')
    }

    if (chapter.explanation) {
      parts.push(chapter.explanation)
      parts.push('')
    }

    if (chapter.knowledge_tags?.length) {
      parts.push(`<span class="md-tags">${chapter.knowledge_tags.map((t) => `\`${t}\``).join(' ')}</span>`)
      parts.push('')
    }

    if (chapter.worked_example) {
      parts.push('### 课堂例子')
      parts.push(`> ${chapter.worked_example.replace(/\n/g, '\n> ')}`)
      parts.push('')
    }

    if (chapter.common_misunderstandings?.length) {
      parts.push('### 常见误区')
      chapter.common_misunderstandings.forEach((m) => {
        parts.push(`- ⚠️ ${m}`)
      })
      parts.push('')
    }

    if (chapter.checkpoint) {
      parts.push('### 本节检测')
      parts.push(`<div class="md-checkpoint">${chapter.checkpoint}</div>`)
      parts.push('')
    }

    parts.push('---')
  })

  // 渲染：先按通用 markdown-it 走一遍，再用正则给"第一个 hr 之后"出现的 h2
  // 按 chapter 顺序注入 id 和 data-chapter-id。这样避免覆盖 heading_open 规则
  // 引起的渲染兼容性问题，同时仍能保证阅读视图与课件目录 1:1 对齐。
  //
  // html:true —— 允许构造的 <span class="md-tags">、<div class="md-checkpoint">
  // 等结构化片段被渲染为真实 DOM，而不是被转义为可见的尖括号文本；
  // 上述片段的标签和 class 都是静态常量（不含用户输入），开启 html 是安全的。
  const localMd = new MarkdownIt({
    html: true,
    linkify: true,
    typographer: false,
    highlight(str: string, lang: string): string {
      if (lang && hljs.getLanguage(lang)) {
        try {
          const result = hljs.highlight(str, { language: lang, ignoreIllegals: true })
          return `<pre class="hljs"><code class="language-${lang}">${result.value}</code></pre>`
        } catch {
          // fall through
        }
      }
      return `<pre class="hljs"><code>${MarkdownIt().utils.escapeHtml(str)}</code></pre>`
    },
  })

  const rawHtml = localMd.render(parts.join('\n'))

  // 找到第一个 <hr> 标签的位置，从那之后的所有 <h2> 依次对应 chapterIds
  const hrMatch = rawHtml.match(/<hr\s*\/?>/)
  if (!hrMatch || hrMatch.index === undefined) {
    return rawHtml
  }
  const afterHrOffset = hrMatch.index + hrMatch[0].length
  const before = rawHtml.slice(0, afterHrOffset)
  const after = rawHtml.slice(afterHrOffset)

  let chapterIdx = 0
  // 匹配开标签：<h2>（不区分大小写、可能有属性），仅对"第一个 hr 之后"的 h2 做替换
  const injected = after.replace(/<h2(\s[^>]*)?>/gi, (match) => {
    if (chapterIdx >= chapterIds.length) return match
    const chapterId = chapterIds[chapterIdx]
    chapterIdx += 1
    return `<h2 id="chapter-${chapterId}" data-chapter-id="${chapterId}">`
  })

  return before + injected
})

function scrollToChapter(chapterId: string) {
  if (!articleRef.value) return
  const target = articleRef.value.querySelector(
    `[data-chapter-id="${chapterId}"]`,
  ) as HTMLElement | null
  if (target) {
    const offset = 24
    const contentEl = contentRef.value
    if (contentEl) {
      const top = target.offsetTop - offset
      contentEl.scrollTo({ top, behavior: 'smooth' })
    }
  }
}

// 暴露给父组件：跳转到指定章节
defineExpose({
  scrollToChapter,
})

// === 滚动观察：把当前可见章节同步给父组件 ===
let scrollObserver: IntersectionObserver | null = null

function setupScrollObserver() {
  if (!articleRef.value || typeof IntersectionObserver === 'undefined') return

  scrollObserver = new IntersectionObserver(
    (entries) => {
      let mostVisible: string | null = null
      let maxRatio = 0
      entries.forEach((entry) => {
        if (entry.isIntersecting && entry.intersectionRatio > maxRatio) {
          maxRatio = entry.intersectionRatio
          const id = (entry.target as HTMLElement).dataset.chapterId
          if (id) mostVisible = id
        }
      })
      if (mostVisible) {
        emit('chapter-change', mostVisible)
      }
    },
    {
      root: contentRef.value,
      rootMargin: '-20% 0px -60% 0px',
      threshold: [0, 0.25, 0.5, 0.75, 1],
    },
  )

  const headings = articleRef.value.querySelectorAll('[data-chapter-id]')
  headings.forEach((h) => scrollObserver?.observe(h))
}

function teardownScrollObserver() {
  if (scrollObserver) {
    scrollObserver.disconnect()
    scrollObserver = null
  }
}

watch(
  () => props.handout,
  async () => {
    teardownScrollObserver()
    await nextTick()
    setupScrollObserver()
  },
  { immediate: true },
)

onMounted(() => {
  setupScrollObserver()
})

onBeforeUnmount(() => {
  teardownScrollObserver()
})
</script>

<style scoped lang="scss">
.reading-view {
  display: flex;
  height: 100%;
  min-height: 0;
  overflow: hidden;
  background: #fff;
  border-radius: 12px;
  box-shadow: 0 2px 12px rgba(0, 0, 0, 0.06);
}

.reading-view__content {
  flex: 1;
  min-width: 0;
  min-height: 0;
  overflow-y: auto;
  scrollbar-width: thin;
  scrollbar-color: var(--ea-border) transparent;
}

.reading-view__content::-webkit-scrollbar {
  width: 8px;
}

.reading-view__content::-webkit-scrollbar-track {
  background: transparent;
}

.reading-view__content::-webkit-scrollbar-thumb {
  background: var(--ea-border);
  border-radius: 4px;
}

.reading-view__empty {
  display: flex;
  align-items: center;
  justify-content: center;
  height: 100%;
}

/* ===== Typora-style Markdown ===== */
.typora-content {
  max-width: 780px;
  margin: 0 auto;
  padding: 48px 56px;
  color: #262626;
  font-size: 15px;
  line-height: 1.8;
  word-wrap: break-word;
  font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', 'PingFang SC',
    'Hiragino Sans GB', 'Microsoft YaHei', 'Helvetica Neue', Helvetica, Arial,
    sans-serif;
}

.typora-content :deep(h1) {
  margin: 0 0 24px;
  padding-bottom: 12px;
  font-size: 28px;
  font-weight: 700;
  line-height: 1.3;
  border-bottom: 1px solid #e8e8e8;
  color: #1a1a1a;
}

.typora-content :deep(h2) {
  margin: 40px 0 18px;
  font-size: 22px;
  font-weight: 700;
  line-height: 1.4;
  color: #1a1a1a;
  scroll-margin-top: 24px;
}

.typora-content :deep(h3) {
  margin: 28px 0 14px;
  font-size: 17px;
  font-weight: 650;
  line-height: 1.5;
  color: #262626;
}

.typora-content :deep(p) {
  margin: 0 0 16px;
  line-height: 1.85;
}

.typora-content :deep(ul),
.typora-content :deep(ol) {
  margin: 0 0 16px;
  padding-left: 24px;
}

.typora-content :deep(li) {
  margin: 6px 0;
  line-height: 1.8;
}

.typora-content :deep(li::marker) {
  color: var(--ea-primary);
}

.typora-content :deep(blockquote) {
  margin: 16px 0;
  padding: 12px 20px;
  border-left: 4px solid var(--ea-primary);
  background: #f0f7ff;
  color: #334155;
  border-radius: 0 8px 8px 0;
}

.typora-content :deep(blockquote p) {
  margin: 0;
}

.typora-content :deep(code) {
  padding: 2px 6px;
  background: #f1f5f9;
  border-radius: 4px;
  font-family: 'SF Mono', Monaco, 'Cascadia Code', Consolas, 'Courier New', monospace;
  font-size: 13px;
  color: #e11d48;
}

.typora-content :deep(pre code) {
  padding: 0;
  background: transparent;
  color: inherit;
  font-size: 13px;
}

.typora-content :deep(pre.hljs) {
  margin: 16px 0;
  padding: 16px 20px;
  overflow-x: auto;
  background: #1e293b;
  border-radius: 8px;
  line-height: 1.6;
}

.typora-content :deep(hr) {
  margin: 32px 0;
  border: none;
  border-top: 1px solid #e8e8e8;
}

.typora-content :deep(strong) {
  font-weight: 650;
  color: #1a1a1a;
}

.typora-content :deep(a) {
  color: var(--ea-primary);
  text-decoration: none;
  border-bottom: 1px solid transparent;
  transition: border-color 0.2s;
}

.typora-content :deep(a:hover) {
  border-bottom-color: var(--ea-primary);
}

.typora-content :deep(.md-tags) {
  display: inline-block;
  margin: 8px 0 16px;
}

.typora-content :deep(.md-tags code) {
  margin-right: 6px;
  background: var(--ea-primary-soft-2);
  color: var(--ea-primary);
}

.typora-content :deep(.md-checkpoint) {
  padding: 14px 18px;
  background: #fef3c7;
  border-left: 4px solid #f59e0b;
  border-radius: 0 8px 8px 0;
  color: #78350f;
}
</style>
