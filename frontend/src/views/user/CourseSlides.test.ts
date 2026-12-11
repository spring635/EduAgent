import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { ElMessage } from 'element-plus'
import { ApiRequestError } from '@/api/request'
import CourseSlides from './CourseSlides.vue'

const mocks = vi.hoisted(() => ({
  getCoursePackage: vi.fn(),
  getCourseSlides: vi.fn(),
  updateCourseProgress: vi.fn(),
  getCourseContentBlocks: vi.fn(),
  push: vi.fn(),
  ensureValidSession: vi.fn(() => true),
  routeQuery: {} as Record<string, string>,
}))

const coursePackage = {
  course_id: 7,
  title: 'RAG后端开发实战',
  domain: 'RAG',
  topic: 'RAG工程开发',
  difficulty: 'intermediate',
  summary: '面向后端开发者的 RAG 课程',
  status: 'published',
  review_status: 'passed',
  resources: {
    slides_count: 4,
    has_practice_guide: true,
    test_items_count: 10,
    has_learning_path: true,
    has_review_report: true,
  },
  generation_source: {},
  view: {
    chapters: [
      { id: 'chapter-1', title: 'RAG基础概念', summary: '', status: 'completed', duration: '' },
      { id: 'chapter-2', title: 'Embedding与向量检索', summary: '', status: 'current', duration: '' },
    ],
  },
}

const slidesResult = {
  course_id: 7,
  current_slide_no: 2,
  progress: 50,
  slides: [
    { slide_no: 1, title: '课程目标', content_html: '<h1>课程目标</h1>', layout_type: 'cover', used_chunk_ids: [] },
    { slide_no: 2, title: 'RAG的定义', content_html: '<h1>RAG的定义</h1>', layout_type: 'content', used_chunk_ids: ['chapter-order:1'] },
    { slide_no: 3, title: 'Embedding基础', content_html: '<h1>Embedding基础</h1>', layout_type: 'content', used_chunk_ids: ['chapter-order:2'] },
    { slide_no: 4, title: '向量检索流程', content_html: '<h1>向量检索流程</h1>', layout_type: 'content', used_chunk_ids: ['chapter-order:2'] },
  ],
}

vi.mock('vue-router', async (importOriginal) => ({
  ...(await importOriginal<typeof import('vue-router')>()),
  useRoute: () => ({ params: { courseId: '7' }, query: mocks.routeQuery }),
  useRouter: () => ({ push: mocks.push }),
}))
vi.mock('@/stores/user', () => ({
  useUserStore: () => ({
    isLoggedIn: false,
    ensureValidSession: mocks.ensureValidSession,
  }),
}))
vi.mock('@/api/course', () => ({
  courseApi: {
    getCoursePackage: mocks.getCoursePackage,
    getCourseSlides: mocks.getCourseSlides,
  },
}))
vi.mock('@/api/learning', () => ({
  learningApi: { updateCourseProgress: mocks.updateCourseProgress },
}))
vi.mock('@/api/typedBlock', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/typedBlock')>()),
  getCourseContentBlocks: mocks.getCourseContentBlocks,
}))

// Mock complex new components that require real DOM / external libraries
vi.mock('@/components/reveal/RevealPlayer.vue', () => ({
  default: {
    name: 'RevealPlayer',
    props: ['slides', 'initialSlideNo'],
    emits: ['change', 'ready'],
    template: `<div data-testid="reveal-player" class="reveal-player-mock">
      <button data-testid="reveal-prev" @click="$emit('change', (initialSlideNo || 1) - 1)">Prev</button>
      <span data-testid="reveal-index">{{ initialSlideNo }}</span>
      <button data-testid="reveal-next" @click="$emit('change', (initialSlideNo || 1) + 1)">Next</button>
    </div>`,
  },
}))

vi.mock('@/components/reveal/FallbackRevealPlayer.vue', () => ({
  default: {
    name: 'FallbackRevealPlayer',
    props: ['slides', 'initialSlideNo'],
    emits: ['change', 'ready'],
    template: `
      <div data-testid="fallback-reveal-player" class="fallback-reveal-mock">
        <div class="fallback-slide-content" v-for="slide in slides" :key="slide.slide_no" :data-slide-no="slide.slide_no" v-html="slide.content_html"></div>
        <button data-testid="fallback-prev" @click="$emit('change', (initialSlideNo || 1) - 1)">Prev</button>
        <span data-testid="fallback-index">{{ initialSlideNo }}</span>
        <button data-testid="next-slide" @click="$emit('change', (initialSlideNo || 1) + 1)">Next</button>
      </div>
    `,
  },
}))

// 目录"活体缩略图"：只验证接线（variant 透传 + 渲染），真实模板渲染由其自带测试覆盖。
vi.mock('@/components/reveal/SlideThumbnail.vue', () => ({
  default: {
    name: 'SlideThumbnail',
    props: ['variant', 'slide'],
    template: '<div data-testid="slide-thumbnail" :data-variant="variant">{{ slide?.title }}</div>',
  },
}))

vi.mock('@/components/course/ReadingView.vue', () => ({
  default: {
    name: 'ReadingView',
    props: ['handout'],
    template: '<div data-testid="reading-view" class="reading-view-mock">Reading View</div>',
  },
}))

vi.mock('@/components/course/LectureNarrationBar.vue', () => ({
  default: {
    name: 'LectureNarrationBar',
    props: ['text', 'isPlaying', 'currentTime', 'duration', 'tutorOpen'],
    emits: ['toggle-tutor'],
    template: '<div data-testid="lecture-bar" class="lecture-bar-mock">Lecture Bar</div>',
  },
}))

vi.mock('@/components/course/SlideTutorPanel.vue', () => ({
  default: {
    name: 'SlideTutorPanel',
    props: ['modelValue', 'courseId', 'currentSlideNo', 'currentSlideId', 'slideTitle'],
    template: '<div data-testid="slide-tutor-panel" class="tutor-panel-mock" v-if="modelValue">Tutor Panel</div>',
  },
}))

describe('CourseSlides immersive courseware player', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    mocks.ensureValidSession.mockReturnValue(true)
    mocks.getCoursePackage.mockResolvedValue(coursePackage)
    mocks.getCourseSlides.mockResolvedValue(slidesResult)
    mocks.updateCourseProgress.mockResolvedValue({})
    mocks.getCourseContentBlocks.mockResolvedValue({
      contract_version: 'typed.block.read.v1',
      course_id: 7,
      data_scope: 'formal',
      blocks: [],
      required_goals: [],
      goals_covered: true,
      goal_blockers: [],
      course_publishable: true,
      course_publish_blockers: [],
    })
  })

  afterEach(() => {
    Object.defineProperty(document, 'fullscreenElement', {
      configurable: true,
      value: null,
    })
    Reflect.deleteProperty(document, 'exitFullscreen')
  })

  it('builds the directory only from real chapter lineage and restores the current slide', async () => {
    const wrapper = mount(CourseSlides)
    await flushPromises()

    expect(wrapper.text()).toContain('RAG后端开发实战')
    expect(wrapper.text()).toContain('课程导览')
    expect(wrapper.text()).toContain('第1章 · RAG基础概念')
    expect(wrapper.text()).toContain('第2章 · Embedding与向量检索')
    expect(wrapper.get('[data-testid="slide-nav-2"]').attributes('aria-current')).toBe('page')
    expect(wrapper.text()).not.toContain('chapter-order')
  })

  it('uses a neutral directory group when slide lineage is absent', async () => {
    mocks.getCourseSlides.mockResolvedValue({
      ...slidesResult,
      current_slide_no: 1,
      slides: slidesResult.slides.map((slide) => ({ ...slide, used_chunk_ids: undefined })),
    })

    const wrapper = mount(CourseSlides)
    await flushPromises()

    expect(wrapper.text()).toContain('课件内容')
    expect(wrapper.text()).not.toContain('第1章 · RAG基础概念')
  })

  it('attaches ungrouped mid-course slides to the most recent chapter', async () => {
    // 真实数据常见形态：章节内/章节末尾的 cover/summary 没有 chapter-order 标记
    mocks.getCourseSlides.mockResolvedValue({
      ...slidesResult,
      current_slide_no: 1,
      slides: [
        { slide_no: 1, title: '课程目标', content_html: '<h1>课程目标</h1>', layout_type: 'cover', used_chunk_ids: [] },
        { slide_no: 2, title: 'RAG的定义', content_html: '<h1>RAG的定义</h1>', layout_type: 'content', used_chunk_ids: ['chapter-order:1'] },
        { slide_no: 3, title: '本节小结', content_html: '<h1>本节小结</h1>', layout_type: 'summary', used_chunk_ids: [] },
        { slide_no: 4, title: 'Embedding基础', content_html: '<h1>Embedding基础</h1>', layout_type: 'content', used_chunk_ids: ['chapter-order:2'] },
        { slide_no: 5, title: '向量检索流程', content_html: '<h1>向量检索流程</h1>', layout_type: 'content', used_chunk_ids: ['chapter-order:2'] },
        { slide_no: 6, title: '本章回顾', content_html: '<h1>本章回顾</h1>', layout_type: 'summary', used_chunk_ids: [] },
      ],
    })

    const wrapper = mount(CourseSlides)
    await flushPromises()

    // 第1章 应当包含 P02 + P03（小结被并入第1章而非单独的"课程导览"）
    const chapterGroups = wrapper.findAll('.slide-directory-group')
    const chapter1 = chapterGroups.find((g) => g.text().includes('RAG基础概念'))
    expect(chapter1).toBeTruthy()
    expect(chapter1!.text()).toContain('RAG的定义')
    expect(chapter1!.text()).toContain('本节小结')

    // 第2章 应当包含 P04 + P05 + P06
    const chapter2 = chapterGroups.find((g) => g.text().includes('Embedding与向量检索'))
    expect(chapter2).toBeTruthy()
    expect(chapter2!.text()).toContain('Embedding基础')
    expect(chapter2!.text()).toContain('向量检索流程')
    expect(chapter2!.text()).toContain('本章回顾')

    // 由于所有未挂章节的中段页面都已并入章节，"课程导览"组内只应保留 P01
    // 这一张开场封面，章节内的小结/回顾页不应再散落回"课程导览"。
    const overviewGroup = chapterGroups.find((g) => g.text().includes('课程导览'))
    expect(overviewGroup).toBeTruthy()
    expect(overviewGroup!.text()).toContain('课程目标')
    expect(overviewGroup!.text()).not.toContain('本节小结')
    expect(overviewGroup!.text()).not.toContain('本章回顾')
  })

  it('moves between real slides and synchronizes the selected slide number', async () => {
    const wrapper = mount(CourseSlides)
    await flushPromises()

    await wrapper.get('[data-testid="next-slide"]').trigger('click')
    await flushPromises()

    expect(wrapper.get('[data-testid="slide-nav-3"]').attributes('aria-current')).toBe('page')
    expect(mocks.updateCourseProgress).toHaveBeenCalledWith(7, {
      progress: 75,
      current_slide_no: 3,
      status: 'learning',
    })
  })

  it('stores slide notes locally without claiming server synchronization', async () => {
    mocks.ensureValidSession.mockReturnValue(false)
    const wrapper = mount(CourseSlides)
    await flushPromises()

    await wrapper.get('[data-testid="toggle-notes"]').trigger('click')
    await wrapper.get('[data-testid="slide-note-input"]').setValue('记住向量相似度的计算方式')

    expect(localStorage.getItem('eduagent:slide-note:7:2')).toBe('记住向量相似度的计算方式')
    expect(wrapper.text()).toContain('登录后笔记将同步到云端')
  })

  it('keeps progress sync failures user-safe', async () => {
    mocks.updateCourseProgress.mockRejectedValueOnce(new Error('provider stack secret'))
    const wrapper = mount(CourseSlides)
    await flushPromises()

    await wrapper.get('[data-testid="next-slide"]').trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('学习进度同步失败，当前页面仍可继续浏览。')
    expect(wrapper.text()).not.toContain('provider stack secret')
  })

  it('retries transient progress sync failures (503) silently', async () => {
    vi.useFakeTimers()
    try {
      mocks.updateCourseProgress
        .mockRejectedValueOnce(new ApiRequestError('database is locked', { status: 503 }))
      const wrapper = mount(CourseSlides)
      await vi.advanceTimersByTimeAsync(1)

      await wrapper.get('[data-testid="next-slide"]').trigger('click')
      expect(mocks.updateCourseProgress).toHaveBeenCalledTimes(1)

      // 800ms 退避后重试成功，用户无感知
      await vi.advanceTimersByTimeAsync(900)
      expect(mocks.updateCourseProgress).toHaveBeenCalledTimes(2)
      expect(wrapper.text()).not.toContain('学习进度同步失败')
    } finally {
      vi.useRealTimers()
    }
  })

  it('does not retry deterministic progress rejections (400)', async () => {
    vi.useFakeTimers()
    try {
      mocks.updateCourseProgress
        .mockRejectedValueOnce(new ApiRequestError('课程质量审核未通过，不建议直接学习', { status: 400 }))
      const wrapper = mount(CourseSlides)
      await vi.advanceTimersByTimeAsync(1)

      await wrapper.get('[data-testid="next-slide"]').trigger('click')
      await vi.advanceTimersByTimeAsync(3000)

      expect(mocks.updateCourseProgress).toHaveBeenCalledTimes(1)
      expect(wrapper.text()).toContain('学习进度同步失败，当前页面仍可继续浏览。')
    } finally {
      vi.useRealTimers()
    }
  })

  it('exits document fullscreen before returning to the course', async () => {
    const exitFullscreen = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(document, 'fullscreenElement', {
      configurable: true,
      value: document.documentElement,
    })
    Object.defineProperty(document, 'exitFullscreen', {
      configurable: true,
      value: exitFullscreen,
    })
    const wrapper = mount(CourseSlides)
    await flushPromises()

    await wrapper.get('[data-testid="back-to-course"]').trigger('click')
    await flushPromises()

    expect(exitFullscreen).toHaveBeenCalledOnce()
    expect(mocks.push).toHaveBeenCalledWith({ name: 'MyCourses' })
    expect(exitFullscreen.mock.invocationCallOrder[0]).toBeLessThan(mocks.push.mock.invocationCallOrder[0])
  })

  it('removes executable markup from server-provided slide HTML', async () => {
    mocks.getCourseSlides.mockResolvedValue({
      ...slidesResult,
      current_slide_no: 1,
      slides: [{
        ...slidesResult.slides[0],
        content_html: '<script>window.__unsafe = true</script><h1 onclick="alert(1)">安全课件</h1>',
      }],
    })

    const wrapper = mount(CourseSlides)
    await flushPromises()

    expect(wrapper.text()).toContain('安全课件')
    expect(wrapper.html()).not.toContain('<script')
    expect(wrapper.html()).not.toContain('onclick=')
  })

  it('marks planned chapters without slides as generating and blocks entering them', async () => {
    const warningSpy = vi.spyOn(ElMessage, 'warning').mockImplementation(() => ({}) as never)
    mocks.getCourseSlides.mockResolvedValue({
      ...slidesResult,
      generation_running: true,
      current_slide_no: 1,
      // 生成中：只有第 1 章已落 slides，第 2 章还在生成
      slides: slidesResult.slides.slice(0, 2),
    })

    const wrapper = mount(CourseSlides)
    await flushPromises()

    const generatingEntries = wrapper.findAll('[data-testid="directory-generating-chapter"]')
    expect(generatingEntries).toHaveLength(1)
    expect(generatingEntries[0].text()).toContain('Embedding与向量检索')
    expect(generatingEntries[0].text()).toContain('本章生成中')
    // 未生成的章节不渲染可进入的目录项
    expect(wrapper.find('[data-testid="slide-nav-3"]').exists()).toBe(false)

    await generatingEntries[0].trigger('click')
    expect(warningSpy).toHaveBeenCalledTimes(1)
    expect(String(warningSpy.mock.calls[0]?.[0])).toContain('生成中')
    // 占位条目只提示、不导航
    expect(mocks.push).not.toHaveBeenCalled()
    warningSpy.mockRestore()
  })

  it('polls while generating and reveals new chapters without moving the user', async () => {
    vi.useFakeTimers()
    try {
      mocks.getCourseSlides.mockResolvedValueOnce({
        ...slidesResult,
        generation_running: true,
        current_slide_no: 1,
        slides: slidesResult.slides.slice(0, 2),
      })
      const wrapper = mount(CourseSlides)
      await vi.advanceTimersByTimeAsync(1)
      expect(wrapper.get('[data-testid="slide-nav-1"]').attributes('aria-current')).toBe('page')

      // 用户翻到第 2 页
      await wrapper.get('[data-testid="next-slide"]').trigger('click')
      expect(wrapper.get('[data-testid="slide-nav-2"]').attributes('aria-current')).toBe('page')

      // 5s 轮询：第 2 章生成完成，slides 追加
      mocks.getCourseSlides.mockResolvedValueOnce({
        ...slidesResult,
        generation_running: true,
        current_slide_no: 1,
      })
      await vi.advanceTimersByTimeAsync(5000)

      expect(mocks.getCourseSlides).toHaveBeenCalledTimes(2)
      expect(wrapper.text()).toContain('Embedding基础')
      expect(wrapper.text()).not.toContain('本章生成中')
      // 轮询合并不得把用户拉回旧进度
      expect(wrapper.get('[data-testid="slide-nav-2"]').attributes('aria-current')).toBe('page')
    } finally {
      vi.useRealTimers()
    }
  })

  it('stops polling once generation completes', async () => {
    vi.useFakeTimers()
    try {
      mocks.getCourseSlides.mockResolvedValue({
        ...slidesResult,
        generation_running: true,
        current_slide_no: 1,
      })
      const wrapper = mount(CourseSlides)
      await vi.advanceTimersByTimeAsync(1)
      expect(mocks.getCourseSlides).toHaveBeenCalledTimes(1)

      // 下一轮轮询发现生成已结束（内容签名未变，仅开关翻转）→ 停止轮询
      mocks.getCourseSlides.mockResolvedValueOnce({
        ...slidesResult,
        generation_running: false,
        current_slide_no: 1,
      })
      await vi.advanceTimersByTimeAsync(5000)
      expect(mocks.getCourseSlides).toHaveBeenCalledTimes(2)

      await vi.advanceTimersByTimeAsync(30000)
      expect(mocks.getCourseSlides).toHaveBeenCalledTimes(2)
      wrapper.unmount()
    } finally {
      vi.useRealTimers()
    }
  })

  it('falls back to a single course-generating entry when the package fails', async () => {
    mocks.getCoursePackage.mockRejectedValue(new Error('package unavailable'))
    mocks.getCourseSlides.mockResolvedValue({
      ...slidesResult,
      generation_running: true,
      current_slide_no: 1,
    })

    const wrapper = mount(CourseSlides)
    await flushPromises()

    // 大纲不可用 → 不显示逐章占位，退化为目录尾部单个"课程生成中"
    expect(wrapper.findAll('[data-testid="directory-generating-chapter"]').length).toBe(0)
    expect(wrapper.find('[data-testid="directory-generating-fallback"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('课程生成中')
  })

  it('stops the generation poll on unmount', async () => {
    vi.useFakeTimers()
    try {
      mocks.getCourseSlides.mockResolvedValue({
        ...slidesResult,
        generation_running: true,
        current_slide_no: 1,
      })
      const wrapper = mount(CourseSlides)
      await vi.advanceTimersByTimeAsync(1)
      expect(mocks.getCourseSlides).toHaveBeenCalledTimes(1)

      wrapper.unmount()
      await vi.advanceTimersByTimeAsync(30000)
      expect(mocks.getCourseSlides).toHaveBeenCalledTimes(1)
    } finally {
      vi.useRealTimers()
    }
  })

  it('renders live slide thumbnails in the directory instead of a 404 image', async () => {
    const wrapper = mount(CourseSlides)
    await flushPromises()

    await wrapper.get('[data-testid="directory-toggle-thumbnails"]').trigger('click')

    const thumbnails = wrapper.findAll('[data-testid="slide-thumbnail"]')
    expect(thumbnails.length).toBeGreaterThan(0)
    expect(thumbnails[0].attributes('data-variant')).toBe('legacy')
    expect(wrapper.text()).not.toContain('暂无缩略图')
    // 死路径已移除：不再请求后端缩略图接口
    expect(wrapper.find('.slide-thumbnail-card img').exists()).toBe(false)
  })

  it('keeps the visual fixture mock thumbnails in fixture mode', async () => {
    vi.stubEnv('VITE_VISUAL_FIXTURES', 'true')
    mocks.routeQuery = { __visual: 'course-slides' }
    try {
      const wrapper = mount(CourseSlides)
      await flushPromises()

      await wrapper.get('[data-testid="directory-toggle-thumbnails"]').trigger('click')

      expect(wrapper.findAll('.slide-thumbnail-card__mock').length).toBeGreaterThan(0)
      expect(wrapper.find('[data-testid="slide-thumbnail"]').exists()).toBe(false)
    } finally {
      mocks.routeQuery = {}
      vi.unstubAllEnvs()
    }
  })
})
