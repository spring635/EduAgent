/**
 * Lightweight HTML escaping for safe insertion of plain text into HTML context.
 * Escapes the 5 significant characters: & < > " '
 */
export function escapeHtml(value: string): string {
  return value
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;')
}

/**
 * Escape just the minimal set for attribute values (quotes + ampersand).
 */
export function escapeHtmlAttr(value: string): string {
  return value
    .replace(/&/g, '&amp;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;')
}

function isSafeSlideUrl(value: string, allowData: boolean) {
  if (!value) return false
  try {
    const url = new URL(value, window.location.origin)
    return ['http:', 'https:'].includes(url.protocol) || (allowData && url.protocol === 'data:')
  } catch {
    return false
  }
}

/**
 * Sanitize display-ready slide HTML (CourseSlide.content_html) before v-html
 * rendering. Keeps only structural/typographic tags and safe attributes.
 * Used by CourseSlides.
 */
export function sanitizeSlideHtml(value: string): string {
  const template = document.createElement('template')
  template.innerHTML = value
  const allowedTags = new Set([
    'SECTION', 'DIV', 'SPAN', 'H1', 'H2', 'H3', 'P', 'UL', 'OL', 'LI', 'STRONG', 'EM',
    'TABLE', 'THEAD', 'TBODY', 'TR', 'TH', 'TD', 'BLOCKQUOTE', 'CODE', 'PRE', 'BR', 'HR',
    'A', 'IMG',
  ])
  const dropWithContent = new Set(['SCRIPT', 'STYLE', 'IFRAME', 'OBJECT', 'EMBED', 'FORM'])

  template.content.querySelectorAll('*').forEach((element) => {
    if (!allowedTags.has(element.tagName)) {
      if (dropWithContent.has(element.tagName)) element.remove()
      else element.replaceWith(...element.childNodes)
      return
    }

    for (const attribute of [...element.attributes]) {
      const name = attribute.name.toLowerCase()
      const allowed = name === 'class'
        || name.startsWith('data-')
        || (element.tagName === 'A' && ['href', 'target', 'rel'].includes(name))
        || (element.tagName === 'IMG' && ['src', 'alt', 'title'].includes(name))
      if (!allowed || name.startsWith('on')) element.removeAttribute(attribute.name)
    }

    if (element instanceof HTMLAnchorElement) {
      if (!isSafeSlideUrl(element.href, false)) element.removeAttribute('href')
      if (element.target === '_blank') element.rel = 'noopener noreferrer'
    }
    if (element instanceof HTMLImageElement && !isSafeSlideUrl(element.src, true)) {
      element.removeAttribute('src')
    }
  })
  return template.innerHTML
}
