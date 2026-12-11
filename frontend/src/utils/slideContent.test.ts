import { describe, expect, it } from 'vitest'
import { normalizeReadingMarkdown, normalizeSlideLayout, parseLegacySlideContent } from '@/utils/slideContent'

describe('parseLegacySlideContent', () => {
  it('parses structured html: bullets + source chapter, drops creator metadata', () => {
    const html = `<section>
      <h2>RAG 流程是什么</h2>
      <ul><li>要点一</li><li>要点二</li></ul>
      <p><strong>视觉提示：</strong>用流程图呈现本页内容。</p>
      <p><strong>讲者备注：</strong>本页内容必须对应讲义中的小节。</p>
      <p><small>来源章节：环境搭建与 RAG 基础</small></p>
    </section>`
    const parsed = parseLegacySlideContent({ content_html: html, content_md: '## 不应使用' })
    expect(parsed.bullets).toEqual(['要点一', '要点二'])
    // 视觉提示/讲者备注是制作者私有信息，不得进入任何学员可见输出
    expect(parsed.sourceChapter).toBe('环境搭建与 RAG 基础')
    expect(parsed.subtitle).toBe('')
    expect(parsed.body).toEqual([])
    expect(parsed.richHtml).toBe('')
    const all = [parsed.subtitle, ...parsed.body, ...parsed.bullets].join(' ')
    expect(all).not.toContain('流程图')
    expect(all).not.toContain('讲义中的小节')
  })

  it('uses first non-metadata paragraph as subtitle and the rest as body', () => {
    const html = '<section><h1>为什么需要 RAG</h1><p>降低幻觉并提升可追溯性。</p><p>第二段说明。</p><ul><li>先检索</li></ul></section>'
    const parsed = parseLegacySlideContent({ content_html: html, content_md: '' })
    expect(parsed.subtitle).toBe('降低幻觉并提升可追溯性。')
    expect(parsed.body).toEqual(['第二段说明。'])
    expect(parsed.bullets).toEqual(['先检索'])
  })

  it('treats html without lists as rich html and strips leading headings', () => {
    const html = '<section><h1>RAG应用入门</h1><p>课程围绕...</p><table><tr><td>A</td></tr></table></section>'
    const parsed = parseLegacySlideContent({ content_html: html, content_md: '' })
    expect(parsed.richHtml).toContain('课程围绕')
    expect(parsed.richHtml).toContain('<table>')
    expect(parsed.richHtml).not.toContain('<h1')
    expect(parsed.bullets).toEqual([])
  })

  it('cleans markdown fallback: metadata lines, json codec lines, ordered lists', () => {
    const md = [
      '## 第一步：文档加载',
      '视觉提示：左侧显示多种文档格式图标。',
      '讲者备注：任何知识库都从数据开始。',
      '来源章节：核心实现：文档处理与向量检索',
      '知识来源：',
      '{"contract_version":"phase4.rag.v1"}',
      '["document_loading"]',
      '- 目标：将文档转换为纯文本',
      '1. 系统将查询转换为向量。',
      '正文段落。',
    ].join('\n')
    const parsed = parseLegacySlideContent({ content_html: '', content_md: md })
    expect(parsed.sourceChapter).toBe('核心实现：文档处理与向量检索')
    expect(parsed.bullets).toEqual(['目标：将文档转换为纯文本', '系统将查询转换为向量。'])
    expect(parsed.subtitle).toBe('正文段落。')
    expect(parsed.body).toEqual([])
    // JSON codec 行与制作者元数据行不得出现在任何输出中
    const all = [parsed.subtitle, ...parsed.body, ...parsed.bullets].join(' ')
    expect(all).not.toContain('contract_version')
    expect(all).not.toContain('document_loading')
    expect(all).not.toContain('文档格式图标')
    expect(all).not.toContain('知识库都从数据开始')
  })

  it('handles empty slide gracefully', () => {
    const parsed = parseLegacySlideContent({ content_html: '', content_md: '' })
    expect(parsed.bullets).toEqual([])
    expect(parsed.subtitle).toBe('')
    expect(parsed.richHtml).toBe('')
  })
})

describe('normalizeSlideLayout', () => {
  it('keeps known layouts and degrades extended/unknown layouts to content', () => {
    expect(normalizeSlideLayout('cover')).toBe('cover')
    expect(normalizeSlideLayout('summary')).toBe('summary')
    expect(normalizeSlideLayout('practice')).toBe('practice')
    expect(normalizeSlideLayout('content')).toBe('content')
    expect(normalizeSlideLayout('content_with_diagram')).toBe('content')
    expect(normalizeSlideLayout('title_and_content')).toBe('content')
    expect(normalizeSlideLayout('p4rag_handout_v1__seed')).toBe('content')
    expect(normalizeSlideLayout(undefined)).toBe('content')
  })
})

describe('normalizeReadingMarkdown', () => {
  it('converts embedded html documents to readable plain text', () => {
    const md = [
      '<html><head><title>x</title></head><body>',
      '<h1>接口规范</h1>',
      '<p>第一段<strong>强调</strong>内容。<br>换行后的文字。</p>',
      '<ul><li>要点一</li><li>要点二</li></ul>',
      '</body></html>',
    ].join('\n')
    const out = normalizeReadingMarkdown(md)
    expect(out).toContain('接口规范')
    expect(out).toContain('第一段强调内容。')
    expect(out).toContain('换行后的文字。')
    expect(out).toContain('要点一')
    expect(out).toContain('要点二')
    // 任何 HTML 标签都不得以字面形式残留
    expect(out).not.toMatch(/<[a-zA-Z/][^>]*>/)
  })

  it('keeps plain markdown lines untouched', () => {
    const md = '## 第一章\n\n正文段落，包含 `code` 与 **加粗**。\n\n- 列表项'
    expect(normalizeReadingMarkdown(md)).toBe(md)
  })

  it('preserves multi-line list structure (no list splitting / renumbering)', () => {
    const md = '步骤如下：\n\n1. 第一步\n2. 第二步\n3. 第三步\n\n- 要点甲\n- 要点乙'
    expect(normalizeReadingMarkdown(md)).toBe(md)
  })

  it('drops invisible subtrees like head/style from embedded html documents', () => {
    const out = normalizeReadingMarkdown(
      '<html><head><style>.x{color:red}</style><title>内部标题</title></head><body><p>可见正文</p></body></html>',
    )
    expect(out).toBe('可见正文')
    expect(out).not.toContain('color:red')
    expect(out).not.toContain('内部标题')
  })

  it('filters json codec lines and private metadata lines', () => {
    const md = [
      '## 小节',
      '{"contract_version":"phase4.rag.v1"}',
      '["document_loading"]',
      '视觉提示：用图表呈现',
      '讲者备注：语速放慢',
      '知识来源：doc-1',
      '来源章节：第一章 概述',
      '正文段落。',
    ].join('\n')
    const out = normalizeReadingMarkdown(md)
    expect(out).not.toContain('contract_version')
    expect(out).not.toContain('document_loading')
    expect(out).not.toContain('视觉提示')
    expect(out).not.toContain('讲者备注')
    expect(out).not.toContain('知识来源')
    // 来源章节是有意义的出处信息，保留
    expect(out).toContain('来源章节：第一章 概述')
    expect(out).toContain('## 小节')
    expect(out).toContain('正文段落。')
  })

  it('decodes html entities in embedded html fragments', () => {
    const out = normalizeReadingMarkdown('<p>Tom &amp; Jerry &lt;3</p>')
    expect(out).toBe('Tom & Jerry <3')
  })

  it('handles empty and whitespace-only input', () => {
    expect(normalizeReadingMarkdown('')).toBe('')
    expect(normalizeReadingMarkdown('   \n\n  ')).toBe('')
  })
})
