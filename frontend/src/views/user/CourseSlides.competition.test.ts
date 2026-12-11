import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type {
  CourseSlidesResponse,
  CoursewareDeck,
  CoursewareEvidenceOverlay,
  CoursewareSlide,
} from '@/api/course'
import type { ContentBlocksResponse } from '@/api/typedBlock'
import CourseSlides from './CourseSlides.vue'

const mocks = vi.hoisted(() => ({
  getCourseSlides: vi.fn(),
  updateCourseProgress: vi.fn(),
  getCourseContentBlocks: vi.fn(),
  push: vi.fn(),
  ensureValidSession: vi.fn(),
}))

vi.mock('vue-router', async (importOriginal) => ({
  ...(await importOriginal<typeof import('vue-router')>()),
  useRoute: () => ({ params: { courseId: '7' } }),
  useRouter: () => ({ push: mocks.push, back: vi.fn() }),
}))

vi.mock('@/stores/user', () => ({
  useUserStore: () => ({ ensureValidSession: mocks.ensureValidSession }),
}))

vi.mock('@/api/course', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/course')>()),
  courseApi: { getCourseSlides: mocks.getCourseSlides },
}))

vi.mock('@/api/learning', () => ({
  learningApi: { updateCourseProgress: mocks.updateCourseProgress },
}))

vi.mock('@/api/typedBlock', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/typedBlock')>()),
  getCourseContentBlocks: mocks.getCourseContentBlocks,
}))

vi.mock('@/components/courseware', () => ({
  CoursewarePlayer: {
    name: 'CoursewarePlayer',
    props: ['deck', 'evidence', 'initialSlideNo'],
    emits: ['change'],
    template: `
      <section data-testid="courseware-player">
        <span>{{ deck.slides.length }} pages</span>
        <span data-testid="player-evidence-status">{{ evidence?.status ?? 'none' }}</span>
        <span>initial {{ initialSlideNo }}</span>
        <button data-testid="emit-slide-2" @click="$emit('change', 2)">go 2</button>
        <button data-testid="emit-slide-3" @click="$emit('change', 3)">go 3</button>
      </section>
    `,
  },
  TypedBlockRenderer: {
    name: 'TypedBlockRenderer',
    props: ['projection'],
    template: '<article data-testid="typed-block-renderer">{{ projection.block.block_id }}</article>',
  },
}))

// Mock new Reveal.js and reading components that require real DOM / external libraries
vi.mock('@/components/reveal/RevealPlayer.vue', () => ({
  default: {
    name: 'RevealPlayer',
    props: ['slides', 'initialSlideNo'],
    emits: ['change', 'ready'],
    template: `
      <div data-testid="courseware-player">
        <span>{{ slides.length }} pages</span>
        <span data-testid="player-evidence-status">none</span>
        <span>initial {{ initialSlideNo }}</span>
        <button data-testid="emit-slide-2" @click="$emit('change', 2)">go 2</button>
        <button data-testid="emit-slide-3" @click="$emit('change', 3)">go 3</button>
      </div>
    `,
  },
}))

vi.mock('@/components/reveal/FallbackRevealPlayer.vue', () => ({
  default: {
    name: 'FallbackRevealPlayer',
    props: ['slides', 'initialSlideNo'],
    emits: ['change', 'ready'],
    template: `
      <div data-testid="fallback-reveal-player">
        <div v-for="slide in slides" :key="slide.slide_no" :data-slide-no="slide.slide_no" v-html="slide.content_html"></div>
        <button data-testid="emit-slide-2" @click="$emit('change', 2)">go 2</button>
      </div>
    `,
  },
}))

vi.mock('@/components/course/ReadingView.vue', () => ({
  default: {
    name: 'ReadingView',
    props: ['handout'],
    template: '<div data-testid="reading-view">Reading View</div>',
  },
}))

vi.mock('@/components/course/LectureNarrationBar.vue', () => ({
  default: {
    name: 'LectureNarrationBar',
    props: ['text', 'isPlaying', 'currentTime', 'duration', 'tutorOpen'],
    emits: ['toggle-tutor'],
    template: '<div data-testid="lecture-bar">Lecture Bar</div>',
  },
}))

vi.mock('@/components/course/SlideTutorPanel.vue', () => ({
  default: {
    name: 'SlideTutorPanel',
    props: ['modelValue', 'courseId', 'currentSlideNo', 'currentSlideId', 'slideTitle'],
    template: '<div data-testid="slide-tutor-panel" v-if="modelValue">Tutor Panel</div>',
  },
}))

const commonStubs = {
  PageHeader: {
    props: ['title', 'subtitle'],
    template: '<header><h1>{{ title }}</h1><p>{{ subtitle }}</p><slot name="actions" /></header>',
  },
  ContentCard: { template: '<section><slot /><slot name="footer" /></section>' },
  ActionButton: {
    props: ['disabled', 'loading'],
    template: '<button :disabled="disabled || loading"><slot /></button>',
  },
  StatusTag: { props: ['label'], template: '<span>{{ label }}</span>' },
  EmptyState: {
    props: ['title', 'description'],
    template: '<section><h2>{{ title }}</h2><p>{{ description }}</p><slot name="action" /></section>',
  },
}

function slide(index: number): CoursewareSlide {
  return {
    slide_id: `courseware-slide-${String(index).padStart(2, '0')}`,
    slide_no: index,
    teaching_objective: `完成第 ${index} 页教学目标`,
    title: `课堂页 ${index}`,
    subtitle: '结构化 RAG 课堂课件',
    key_points: ['先检索', '再生成'],
    example: null,
    speaker_notes: `第 ${index} 页备注`,
    layout_hint: index === 1 ? 'cover' : index === 14 ? 'summary' : 'concept',
    knowledge_tags: ['rag_overview'],
    citations: [],
    difficulty_marker: 'foundational',
  }
}

function deck(): CoursewareDeck {
  return {
    contract_version: 'phase5.courseware.v1',
    learner_profile_id: 'backend_developer',
    title: '后端开发者 RAG 课堂课件',
    generation_source: 'rule_transform',
    upstream_resource_source: 'rule_fallback',
    fallback_used: false,
    evidence_chain_status: 'not_enabled',
    slides: Array.from({ length: 14 }, (_, index) => slide(index + 1)),
  }
}

function evidence(): CoursewareEvidenceOverlay {
  return {
    contract_version: 'phase5.courseware-evidence.v1',
    status: 'supported',
    slides: [
      {
        slide_id: 'courseware-slide-01',
        status: 'supported',
        citations: [
          {
            chunk_id: 'knowledge://rag-guide/chunk-001',
            chunk_version: 'a'.repeat(64),
            document_title: 'RAG 工程实践指南',
            heading: '检索链路',
            heading_path: ['RAG 工程实践指南', '检索链路'],
            source_path: 'rag/rag-engineering-guide.md',
            excerpt: '已核验引用。',
            parser_version: 'markdown-parser.v1',
            source_version: '2026-07-18',
            content_sha256: 'b'.repeat(64),
            verification_status: 'verified',
          },
        ],
        missing_points: [],
      },
    ],
    missing_points: [],
  }
}

function readyResult(): CourseSlidesResponse {
  return {
    course_id: 7,
    contract_version: 'phase4.rag.v1',
    learner_segment: 'backend_developer',
    resource_source: 'rule_fallback',
    current_slide_no: 1,
    progress: 0,
    courseware_status: 'ready',
    courseware_error: null,
    courseware: deck(),
    courseware_evidence: evidence(),
    slides: [],
  }
}

function typedBlocksResponse(overrides: Partial<ContentBlocksResponse> = {}): ContentBlocksResponse {
  return {
    contract_version: 'typed.block.read.v1',
    course_id: 7,
    data_scope: 'formal',
    blocks: [],
    required_goals: [],
    goals_covered: true,
    goal_blockers: [],
    course_publishable: false,
    course_publish_blockers: ['formal content is not publishable'],
    ...overrides,
  }
}

function legacyResult(): CourseSlidesResponse {
  return {
    course_id: 7,
    contract_version: 'unversioned',
    learner_segment: null,
    resource_source: 'unknown',
    current_slide_no: 1,
    progress: 0,
    courseware_status: 'fallback',
    courseware_error: null,
    courseware: null,
    courseware_evidence: null,
    slides: [
      {
        slide_no: 1,
        title: '旧版讲义页',
        content_html: '<p>Legacy HTML Content</p>',
        layout_type: 'content',
        used_chunk_ids: [],
      },
    ],
  }
}

function mountPage() {
  return mount(CourseSlides, {
    global: {
      stubs: {
        ...commonStubs,
        ElSkeleton: { template: '<div />' },
      },
    },
  })
}

function deferred() {
  let resolve!: () => void
  let reject!: (error: Error) => void
  const promise = new Promise<void>((resolvePromise, rejectPromise) => {
    resolve = resolvePromise
    reject = rejectPromise
  })
  return { promise, resolve, reject }
}

describe('CourseSlides phase 5 courseware playback', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mocks.ensureValidSession.mockReturnValue(true)
    mocks.updateCourseProgress.mockResolvedValue(null)
    mocks.getCourseContentBlocks.mockResolvedValue(typedBlocksResponse())
  })

  it('shows a classroom loading skeleton while the API is pending', async () => {
    mocks.getCourseSlides.mockReturnValue(new Promise(() => undefined))
    const wrapper = mountPage()
    await flushPromises()

    expect(wrapper.text()).toContain('课堂舞台加载中')
  })

  it('renders strict courseware and syncs 14-page progress from player changes', async () => {
    mocks.getCourseSlides.mockResolvedValue(readyResult())
    const wrapper = mountPage()
    await flushPromises()

    expect(wrapper.find('[data-testid="courseware-player"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('14 pages')
    expect(mocks.getCourseContentBlocks).toHaveBeenCalledWith(7, 'formal')
    expect(wrapper.find('[data-testid="export-dropdown-btn"]').exists()).toBe(true)
    expect(wrapper.get('[data-testid="export-dropdown-btn"]').text()).toContain('下载 PPT')

    await wrapper.get('[data-testid="emit-slide-2"]').trigger('click')
    expect(mocks.updateCourseProgress).toHaveBeenCalledWith(7, {
      progress: 14,
      current_slide_no: 2,
      status: 'learning',
    })
  })

  it('serializes rapid page changes so the latest page is saved last', async () => {
    const oldRequest = deferred()
    const latestRequest = deferred()
    mocks.getCourseSlides.mockResolvedValue(readyResult())
    mocks.updateCourseProgress
      .mockImplementationOnce(() => oldRequest.promise)
      .mockImplementationOnce(() => latestRequest.promise)
    const wrapper = mountPage()
    await flushPromises()

    await wrapper.get('[data-testid="emit-slide-2"]').trigger('click')
    await wrapper.get('[data-testid="emit-slide-3"]').trigger('click')

    expect(mocks.updateCourseProgress).toHaveBeenCalledTimes(1)
    expect(mocks.updateCourseProgress).toHaveBeenNthCalledWith(1, 7, {
      progress: 14,
      current_slide_no: 2,
      status: 'learning',
    })

    oldRequest.resolve()
    await flushPromises()

    expect(mocks.updateCourseProgress).toHaveBeenCalledTimes(2)
    expect(mocks.updateCourseProgress).toHaveBeenLastCalledWith(7, {
      progress: 21,
      current_slide_no: 3,
      status: 'learning',
    })

    latestRequest.resolve()
    await flushPromises()
    expect(wrapper.find('[data-testid="courseware-sync-error"]').exists()).toBe(false)
  })

  it('keeps ready courseware visible when the latest progress sync fails', async () => {
    mocks.getCourseSlides.mockResolvedValue(readyResult())
    mocks.updateCourseProgress.mockRejectedValue(new Error('network down'))
    const wrapper = mountPage()
    await flushPromises()

    await wrapper.get('[data-testid="emit-slide-2"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-testid="courseware-player"]').exists()).toBe(true)
    expect(wrapper.get('[data-testid="courseware-sync-error"]').text()).toContain(
      '学习进度同步失败，当前页面仍可继续浏览。',
    )
  })

  it('keeps legacy html behind an explicit fallback state', async () => {
    mocks.getCourseSlides.mockResolvedValue(legacyResult())
    const wrapper = mountPage()
    await flushPromises()

    expect(wrapper.html()).toContain('Legacy HTML Content')
  })

  it('sanitizes legacy html before rendering fallback slides', async () => {
    mocks.getCourseSlides.mockResolvedValue({
      ...legacyResult(),
      slides: [
        {
          ...legacyResult().slides[0],
          content_html:
            '<p onclick="alert(1)">Legacy HTML Content</p><script>alert(1)</script><a href="javascript:alert(1)">bad link</a>',
        },
      ],
    })
    const wrapper = mountPage()
    await flushPromises()

    expect(wrapper.html()).toContain('Legacy HTML Content')
    expect(wrapper.html()).not.toContain('onclick')
    expect(wrapper.html()).not.toContain('<script')
    expect(wrapper.html()).not.toContain('javascript:alert')
  })

  it('falls back to the legacy player when structured courseware is unavailable but legacy slides exist', async () => {
    mocks.getCourseSlides.mockResolvedValue({
      ...legacyResult(),
      courseware_status: 'unavailable',
      courseware_error: 'courseware_contract_invalid',
    })
    const wrapper = mountPage()
    await flushPromises()

    // unavailable 只表示结构化投影失败；legacy 页面本身是可渲染数据，
    // 应回退 legacy 播放器而不是落入"暂无课件内容"空态。
    expect(wrapper.text()).not.toContain('结构化课件暂不可用')
    expect(wrapper.find('[data-testid="fallback-reveal-player"]').exists()).toBe(true)
    expect(wrapper.html()).toContain('Legacy HTML Content')
  })

  it('shows unavailable state only when no renderable slides exist', async () => {
    mocks.getCourseSlides.mockResolvedValue({
      ...legacyResult(),
      courseware_status: 'unavailable',
      courseware_error: 'courseware_contract_invalid',
      slides: [],
    })
    const wrapper = mountPage()
    await flushPromises()

    expect(wrapper.text()).toContain('结构化课件暂不可用')
    expect(wrapper.find('[data-testid="fallback-reveal-player"]').exists()).toBe(false)
  })

  it('retries after an API error', async () => {
    mocks.getCourseSlides
      .mockRejectedValueOnce(new Error('network down'))
      .mockResolvedValueOnce(readyResult())
    const wrapper = mountPage()
    await flushPromises()

    expect(wrapper.text()).toContain('课件加载失败，请稍后重试。')
    expect(wrapper.text()).not.toContain('network down')
    await wrapper.get('[data-testid="retry-courseware"]').trigger('click')
    await flushPromises()

    expect(mocks.getCourseSlides).toHaveBeenCalledTimes(2)
    expect(wrapper.find('[data-testid="courseware-player"]').exists()).toBe(true)
  })
  it('loads formal Typed Blocks and their course blockers even when the legacy player request fails', async () => {
    mocks.getCourseSlides.mockRejectedValue(new Error('legacy player unavailable'))
    mocks.getCourseContentBlocks.mockResolvedValue(typedBlocksResponse({
      course_publish_blockers: ['required assessment pending'],
    }))

    const wrapper = mountPage()
    await flushPromises()

    expect(mocks.getCourseContentBlocks).toHaveBeenCalledWith(7, 'formal')
    expect(wrapper.text()).toContain('课件加载失败，请稍后重试。')
    expect(wrapper.text()).not.toContain('legacy player unavailable')
  })

})
