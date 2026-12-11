import type { CoursewareSlide, CoursewareDeck } from '@/api/course'
import { escapeHtml } from './sanitize'

/**
 * Build a standalone, self-contained Reveal.js HTML presentation file.
 * The file can be opened directly in any browser - no build step or server required.
 *
 * Uses CDN links for Reveal.js core + theme CSS + JS to keep the file lightweight.
 */
export function buildStandaloneRevealHtml(deck: CoursewareDeck, courseTitle: string): string {
  const slidesHtml = deck.slides.map((slide) => renderSlideHtml(slide)).join('\n')

  return `<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>${escapeHtml(courseTitle)} - 演示文稿</title>
  <link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/reveal.js@5/dist/reset.css" />
  <link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/reveal.js@5/dist/reveal.css" />
  <link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/reveal.js@5/dist/theme/white.css" />
  <style>
    :root {
      --rv-ink: #0f1a2c;
      --rv-muted: #53657f;
      --rv-accent: #2563eb;
      --rv-accent-soft: rgba(37, 99, 235, 0.1);
      --rv-accent-warm: #d97706;
      --rv-border: rgba(148, 163, 184, 0.25);
      --rv-bg-soft: #f8fafc;
    }
    .reveal .slides section {
      padding: 0 !important;
      text-align: left !important;
    }
    .rv-slide {
      width: 100%;
      height: 100%;
      padding: 48px 56px;
      color: var(--rv-ink);
      font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', 'PingFang SC', 'Microsoft YaHei', sans-serif;
      line-height: 1.6;
      display: flex;
      flex-direction: column;
      box-sizing: border-box;
    }
    .rv-slide__meta { display: flex; align-items: center; gap: 12px; margin-bottom: 24px; color: var(--rv-muted); font-size: 13px; }
    .rv-slide__page { padding: 4px 10px; border: 1px solid var(--rv-border); border-radius: 20px; font-weight: 500; font-variant-numeric: tabular-nums; }
    .rv-slide__difficulty { padding: 4px 10px; background: var(--rv-accent-soft); color: var(--rv-accent); border-radius: 20px; font-weight: 600; font-size: 12px; }
    .rv-slide__eyebrow { margin: 0 0 12px; color: var(--rv-accent); font-size: 15px; font-weight: 600; }
    .rv-slide__heading { margin: 0 0 24px; font-size: 36px; font-weight: 700; line-height: 1.3; }
    .rv-slide__subheading { margin: -12px 0 20px; color: var(--rv-muted); font-size: 15px; }
    .rv-slide__points { list-style: none; padding: 0; margin: 0; display: flex; flex-direction: column; gap: 14px; flex: 1; }
    .rv-slide__points li { display: flex; align-items: flex-start; gap: 12px; font-size: 20px; line-height: 1.6; }
    .rv-slide__point-bullet { flex-shrink: 0; width: 8px; height: 8px; margin-top: 9px; background: var(--rv-accent); border-radius: 50%; }
    .rv-slide__example { margin-top: auto; padding: 14px 18px; background: linear-gradient(135deg, #fef3c7 0%, #fde68a 100%); border-left: 4px solid var(--rv-accent-warm); border-radius: 8px; }
    .rv-slide__example-label { display: inline-block; margin-bottom: 4px; color: #92400e; font-size: 12px; font-weight: 700; letter-spacing: 0.5px; text-transform: uppercase; }
    .rv-slide__example p { margin: 0; color: #78350f; font-size: 16px; line-height: 1.6; }
    /* Cover */
    .rv-slide--cover { justify-content: center; text-align: center; background: linear-gradient(135deg, #eff6ff 0%, #f0fdfa 50%, #fef3c7 100%); }
    .rv-slide--cover .rv-slide__meta { justify-content: center; margin-bottom: 32px; }
    .rv-slide--cover .rv-slide__subtitle { margin: 0 0 16px; color: var(--rv-accent); font-size: 18px; font-weight: 600; }
    .rv-slide--cover .rv-slide__title { margin: 0 0 36px; font-size: 56px; font-weight: 800; line-height: 1.15; letter-spacing: -1px; background: linear-gradient(135deg, #1e3a5f 0%, #2563eb 100%); -webkit-background-clip: text; -webkit-text-fill-color: transparent; background-clip: text; }
    .rv-slide__cover-points { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; max-width: 700px; margin: 0 auto; }
    .rv-slide__cover-point { display: flex; align-items: flex-start; gap: 10px; padding: 12px 16px; background: rgba(255, 255, 255, 0.7); border-radius: 10px; text-align: left; font-size: 15px; line-height: 1.5; }
    .rv-slide__cover-dot { flex-shrink: 0; width: 8px; height: 8px; margin-top: 7px; background: var(--rv-accent); border-radius: 50%; }
    /* Objectives */
    .rv-slide__objectives-list { list-style: none; padding: 0; margin: 0; display: flex; flex-direction: column; gap: 16px; flex: 1; }
    .rv-slide__objective-num { flex-shrink: 0; width: 32px; height: 32px; display: flex; align-items: center; justify-content: center; background: var(--rv-accent); color: #fff; border-radius: 50%; font-weight: 700; font-size: 14px; }
    .rv-slide--objectives .rv-slide__objectives-list li { display: flex; align-items: center; gap: 16px; padding: 14px 18px; background: var(--rv-bg-soft); border-radius: 10px; font-size: 18px; }
    /* Comparison */
    .rv-slide__comparison-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 24px; flex: 1; }
    .rv-slide__comparison-col { padding: 20px; background: var(--rv-bg-soft); border-radius: 12px; }
    .rv-slide__comparison-col h3 { margin: 0 0 14px; font-size: 17px; color: var(--rv-accent); }
    .rv-slide__comparison-col ul { margin: 0; padding-left: 20px; display: flex; flex-direction: column; gap: 10px; font-size: 15px; line-height: 1.6; }
    /* Summary */
    .rv-slide--summary .rv-slide__summary-list { display: flex; flex-direction: column; gap: 14px; flex: 1; }
    .rv-slide__summary-item { display: flex; align-items: flex-start; gap: 16px; padding: 14px 18px; background: var(--rv-accent-soft); border-radius: 10px; }
    .rv-slide__summary-num { flex-shrink: 0; font-size: 22px; font-weight: 800; color: var(--rv-accent); font-variant-numeric: tabular-nums; line-height: 1.2; }
    .rv-slide__summary-item p { margin: 0; font-size: 17px; line-height: 1.6; }
    /* Practice */
    .rv-slide--practice .rv-slide__practice-steps { display: flex; flex-direction: column; gap: 12px; flex: 1; }
    .rv-slide__practice-step { display: flex; align-items: center; gap: 14px; padding: 12px 16px; background: var(--rv-bg-soft); border-radius: 8px; font-size: 17px; }
    .rv-slide__step-num { flex-shrink: 0; width: 28px; height: 28px; display: flex; align-items: center; justify-content: center; background: var(--rv-accent-warm); color: #fff; border-radius: 6px; font-weight: 700; font-size: 13px; }
    /* Scenario */
    .rv-slide__scenario-desc { margin: 0 0 18px; padding: 16px 20px; background: var(--rv-accent-soft); border-left: 4px solid var(--rv-accent); border-radius: 6px; font-size: 16px; line-height: 1.7; }
    /* Process */
    .rv-slide__process-flow { display: flex; flex-direction: column; gap: 8px; flex: 1; justify-content: center; }
    .rv-slide__process-node { display: flex; align-items: center; gap: 16px; position: relative; }
    .rv-slide__process-dot { flex-shrink: 0; width: 36px; height: 36px; display: flex; align-items: center; justify-content: center; background: var(--rv-accent); color: #fff; border-radius: 50%; font-weight: 700; font-size: 15px; }
    .rv-slide__process-text { flex: 1; padding: 12px 16px; background: var(--rv-bg-soft); border-radius: 8px; font-size: 17px; }
  </style>
</head>
<body>
  <div class="reveal">
    <div class="slides">
${slidesHtml}
    </div>
  </div>
  <script src="https://cdn.jsdelivr.net/npm/reveal.js@5/dist/reveal.js"><\/script>
  <script>
    Reveal.initialize({
      controls: true,
      progress: true,
      slideNumber: 'c/t',
      hash: true,
      center: false,
      transition: 'slide',
      transitionSpeed: 'default',
      backgroundTransition: 'fade',
      mouseWheel: true,
      help: true,
      showNotes: false,
      width: 1280,
      height: 720,
      margin: 0.05,
      minScale: 0.2,
      maxScale: 2.0,
    });
  <\/script>
</body>
</html>`
}

function renderSlideHtml(slide: CoursewareSlide): string {
  const layout = slide.layout_hint
  const title = escapeHtml(slide.title)
  const subtitle = escapeHtml(slide.subtitle)
  const slideNo = slide.slide_no
  const difficulty = escapeHtml(getDifficultyLabel(slide.difficulty_marker))
  const example = slide.example ? escapeHtml(slide.example) : ''
  const points = slide.key_points.map((p) => escapeHtml(p))

  const metaHtml = `
    <div class="rv-slide__meta">
      <span class="rv-slide__page">第 ${slideNo} 页</span>
      <span class="rv-slide__difficulty">${difficulty}</span>
    </div>`

  const exampleHtml = example
    ? `<aside class="rv-slide__example">
        <span class="rv-slide__example-label">课堂例子</span>
        <p>${example}</p>
      </aside>`
    : ''

  // Cover
  if (layout === 'cover') {
    const coverPoints = points.map((p) => `
      <div class="rv-slide__cover-point">
        <span class="rv-slide__cover-dot"></span>
        <span>${p}</span>
      </div>`).join('')
    return `      <section class="rv-slide rv-slide--cover">
        ${metaHtml}
        <p class="rv-slide__subtitle">${subtitle}</p>
        <h1 class="rv-slide__title">${title}</h1>
        <div class="rv-slide__cover-points">${coverPoints}</div>
        ${exampleHtml}
      </section>`
  }

  // Objectives
  if (layout === 'objectives') {
    const objectivesItems = points.map((p, i) => `
      <li>
        <span class="rv-slide__objective-num">${i + 1}</span>
        <span>${p}</span>
      </li>`).join('')
    return `      <section class="rv-slide rv-slide--objectives">
        ${metaHtml}
        <p class="rv-slide__eyebrow">${subtitle}</p>
        <h2 class="rv-slide__heading">${title}</h2>
        <ul class="rv-slide__objectives-list">${objectivesItems}</ul>
      </section>`
  }

  // Comparison
  if (layout === 'comparison') {
    const half = Math.ceil(points.length / 2)
    const leftPoints = points.slice(0, half).map((p) => `<li>${p}</li>`).join('')
    const rightPoints = points.slice(half).map((p) => `<li>${p}</li>`).join('')
    return `      <section class="rv-slide rv-slide--comparison">
        ${metaHtml}
        <h2 class="rv-slide__heading">${title}</h2>
        <p class="rv-slide__subheading">${subtitle}</p>
        <div class="rv-slide__comparison-grid">
          <div class="rv-slide__comparison-col">
            <h3>要点</h3>
            <ul>${leftPoints}</ul>
          </div>
          <div class="rv-slide__comparison-col rv-slide__comparison-col--alt">
            <h3>说明</h3>
            <ul>${rightPoints}</ul>
          </div>
        </div>
      </section>`
  }

  // Summary
  if (layout === 'summary') {
    const summaryItems = points.map((p, i) => `
      <div class="rv-slide__summary-item">
        <span class="rv-slide__summary-num">${String(i + 1).padStart(2, '0')}</span>
        <p>${p}</p>
      </div>`).join('')
    return `      <section class="rv-slide rv-slide--summary">
        ${metaHtml}
        <p class="rv-slide__eyebrow">本章总结</p>
        <h2 class="rv-slide__heading">${title}</h2>
        <div class="rv-slide__summary-list">${summaryItems}</div>
      </section>`
  }

  // Practice
  if (layout === 'practice') {
    const steps = points.map((p, i) => `
      <div class="rv-slide__practice-step">
        <span class="rv-slide__step-num">${i + 1}</span>
        <span>${p}</span>
      </div>`).join('')
    return `      <section class="rv-slide rv-slide--practice">
        ${metaHtml}
        <p class="rv-slide__eyebrow">动手实践</p>
        <h2 class="rv-slide__heading">${title}</h2>
        <p class="rv-slide__subheading">${subtitle}</p>
        <div class="rv-slide__practice-steps">${steps}</div>
        ${exampleHtml}
      </section>`
  }

  // Scenario
  if (layout === 'scenario') {
    const pointsHtml = points.map((p) => `<li><span class="rv-slide__point-bullet"></span><span>${p}</span></li>`).join('')
    return `      <section class="rv-slide rv-slide--scenario">
        ${metaHtml}
        <p class="rv-slide__eyebrow">场景引入</p>
        <h2 class="rv-slide__heading">${title}</h2>
        <div class="rv-slide__scenario-content">
          <p class="rv-slide__scenario-desc">${subtitle}</p>
          <ul class="rv-slide__points">${pointsHtml}</ul>
        </div>
        ${exampleHtml}
      </section>`
  }

  // Process / Troubleshooting
  if (layout === 'process' || layout === 'troubleshooting') {
    const eyebrow = layout === 'troubleshooting' ? '问题排查' : '核心流程'
    const nodes = points.map((p, i) => `
      <div class="rv-slide__process-node">
        <span class="rv-slide__process-dot">${i + 1}</span>
        <span class="rv-slide__process-text">${p}</span>
      </div>`).join('')
    return `      <section class="rv-slide rv-slide--process">
        ${metaHtml}
        <p class="rv-slide__eyebrow">${eyebrow}</p>
        <h2 class="rv-slide__heading">${title}</h2>
        <div class="rv-slide__process-flow">${nodes}</div>
      </section>`
  }

  // Default / concept
  const pointsHtml = points.map((p) => `<li><span class="rv-slide__point-bullet"></span><span>${p}</span></li>`).join('')
  return `      <section class="rv-slide rv-slide--default">
        ${metaHtml}
        <p class="rv-slide__eyebrow">${subtitle}</p>
        <h2 class="rv-slide__heading">${title}</h2>
        <ul class="rv-slide__points">${pointsHtml}</ul>
        ${exampleHtml}
      </section>`
}

function getDifficultyLabel(marker: string): string {
  const map: Record<string, string> = {
    foundational: '基础',
    intermediate: '中级',
    advanced: '进阶',
  }
  return map[marker] || marker
}

/**
 * Trigger download of a standalone Reveal.js HTML presentation.
 */
export function downloadRevealHtml(deck: CoursewareDeck, courseTitle: string): void {
  const html = buildStandaloneRevealHtml(deck, courseTitle)
  const blob = new Blob([html], { type: 'text/html;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  const safeTitle = courseTitle.replace(/[\\/:*?"<>|]/g, '_').slice(0, 80)
  anchor.download = `${safeTitle}-演示文稿.html`
  document.body.appendChild(anchor)
  anchor.click()
  anchor.remove()
  URL.revokeObjectURL(url)
}
