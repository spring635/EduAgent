import { describe, expect, it } from 'vitest'
import { escapeHtml, escapeHtmlAttr, sanitizeSlideHtml } from './sanitize'

describe('escapeHtml / escapeHtmlAttr', () => {
  it('转义文本中的 5 个关键字符', () => {
    expect(escapeHtml(`<b class="x">&'</b>`)).toBe(
      '&lt;b class=&quot;x&quot;&gt;&amp;&#39;&lt;/b&gt;',
    )
  })

  it('转义属性值中的引号与 amp', () => {
    expect(escapeHtmlAttr(`a"b&c`)).toBe('a&quot;b&amp;c')
  })
})

describe('sanitizeSlideHtml', () => {
  it('保留结构化白名单标签与 class/data- 属性', () => {
    const html = '<div class="lesson-slide__columns" data-x="1"><h2>标题</h2><p>正文</p></div>'
    expect(sanitizeSlideHtml(html)).toBe(html)
  })

  it('移除脚本与其余事件/内联属性', () => {
    const html = '<p onclick="evil()">段落</p><script>alert(1)</script>'
    const out = sanitizeSlideHtml(html)
    expect(out).not.toContain('script')
    expect(out).not.toContain('onclick')
    expect(out).toContain('段落')
  })

  it('嵌套 section 一律降级为 div（reveal.js 会把 section 误当幻灯片）', () => {
    const html = '<section><p>第一段</p><section class="cols"><p>第二段</p></section></section>'
    const out = sanitizeSlideHtml(html)
    expect(out).not.toContain('<section')
    expect(out).not.toContain('</section')
    expect(out).toContain('<div>')
    expect(out).toContain('<div class="cols">')
    expect(out).toContain('第一段')
    expect(out).toContain('第二段')
  })

  it('section 降级保留原有属性与子节点顺序', () => {
    const html = '<section class="a" data-no="3"><ul><li>要点</li></ul>尾文本</section>'
    const out = sanitizeSlideHtml(html)
    expect(out).toBe('<div class="a" data-no="3"><ul><li>要点</li></ul>尾文本</div>')
  })
})
