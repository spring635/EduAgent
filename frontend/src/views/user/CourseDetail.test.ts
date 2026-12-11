import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiRequestError } from '@/api/request'
import GenerationSourceNotice from '@/components/common/GenerationSourceNotice.vue'
import { generationSourceFixture } from '@/test/generation-source-fixture'
import CourseDetail from './CourseDetail.vue'

const source = generationSourceFixture({ content_source: 'mixed', seed_involved: true })
const mocks = vi.hoisted(() => ({
  getCoursePackage: vi.fn(),
  getCourseSlides: vi.fn(),
  getPracticeGuide: vi.fn(),
  getCourseLearningPath: vi.fn(),
  getCourseReviewReport: vi.fn(),
  toCourseDetailView: vi.fn(),
  push: vi.fn(),
  routeQuery: {} as Record<string, string>,
}))

const view = {
  basicInfo: {
    id: 7,
    title: 'RAG后端开发实战',
    domain: 'RAG',
    topic: 'RAG工程开发',
    difficulty: 'intermediate',
    difficultyLabel: '进阶',
    summary: '面向具备 Python 或后端基础的学习者',
    progress: 38,
    tags: ['文档处理', 'Embedding', '向量检索'],
    createdAt: '',
    updatedAt: '',
    canStartLearning: true,
    isFavorite: false,
  },
  chapters: [
    { id: 'chapter-1', title: 'RAG系统全景', summary: '', status: 'completed', duration: '' },
    { id: 'chapter-2', title: '文档加载与文本分块', summary: '', status: 'completed', duration: '' },
    { id: 'chapter-3', title: 'Embedding与向量检索', summary: '', status: 'current', duration: '' },
    { id: 'chapter-4', title: '检索策略优化', summary: '', status: 'pending', duration: '' },
  ],
  chapterContents: [
    {
      chapterId: 'chapter-3',
      title: 'Embedding与向量检索',
      learningObjectives: ['理解向量表示', '掌握相似度检索'],
      paragraphs: [],
      keyPoints: ['Embedding', '向量检索'],
      example: { title: '', description: '', steps: [] },
    },
  ],
  slides: [{ id: 'slide-1', title: 'RAG系统全景', layout: 'content', points: [] }],
  practices: [{ id: 'practice-guide', type: 'project', title: '构建检索流程', description: '' }],
  resources: [{ id: 'resource-1', type: 'document', title: 'RAG参考资料', description: '', url: '#' }],
  review: {
    reviewStatus: 'passed',
    riskLevel: 'low',
    summary: '课程结构与目标一致。',
    issues: [],
    revisionSuggestions: [],
  },
  generationSource: source,
}

const apiResult = {}

vi.mock('vue-router', async (importOriginal) => ({
  ...(await importOriginal<typeof import('vue-router')>()),
  useRoute: () => ({ params: { courseId: '7' }, query: mocks.routeQuery }),
  useRouter: () => ({ push: mocks.push, back: vi.fn() }),
}))
vi.mock('@/stores/user', () => ({ useUserStore: () => ({ ensureValidSession: () => true }) }))
vi.mock('@/api/learning', () => ({ learningApi: { completeCourse: vi.fn() } }))
vi.mock('@/api/course', () => ({
  courseApi: {
    getCoursePackage: mocks.getCoursePackage,
    getCourseSlides: mocks.getCourseSlides,
    getPracticeGuide: mocks.getPracticeGuide,
    getCourseLearningPath: mocks.getCourseLearningPath,
    getCourseReviewReport: mocks.getCourseReviewReport,
    toCourseDetailView: mocks.toCourseDetailView,
  },
}))

describe('CourseDetail redesigned course shell', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    Object.keys(mocks.routeQuery).forEach((key) => delete mocks.routeQuery[key])
    mocks.getCoursePackage.mockResolvedValue(apiResult)
    mocks.getCourseSlides.mockResolvedValue(apiResult)
    mocks.getPracticeGuide.mockResolvedValue(apiResult)
    mocks.getCourseLearningPath.mockResolvedValue(apiResult)
    mocks.getCourseReviewReport.mockResolvedValue(apiResult)
    mocks.toCourseDetailView.mockReturnValue(view)
  })

  it('renders the real course summary, four course tabs and chapter statuses without a fake favorite action', async () => {
    const wrapper = mount(CourseDetail)
    await flushPromises()

    expect(wrapper.text()).toContain('RAG后端开发实战')
    expect(wrapper.text()).toContain('课程概览')
    expect(wrapper.text()).toContain('学习路径')
    expect(wrapper.text()).toContain('课程资源')
    expect(wrapper.text()).toContain('质量与来源')
    expect(wrapper.text()).toContain('Embedding与向量检索')
    expect(wrapper.text()).not.toContain('收藏课程')
  })

  it('navigates the learning path tab to the existing standalone route', async () => {
    const wrapper = mount(CourseDetail)
    await flushPromises()

    await wrapper.get('[data-testid="course-tab-path"]').trigger('click')

    expect(mocks.push).toHaveBeenCalledWith('/courses/7/path')
  })

  it('keeps real learning resources discoverable from the resource tab', async () => {
    const wrapper = mount(CourseDetail)
    await flushPromises()

    await wrapper.get('[data-testid="course-tab-resources"]').trigger('click')

    expect(wrapper.text()).toContain('课件播放器')
    expect(wrapper.text()).toContain('实操练习')
    expect(wrapper.text()).toContain('课程测试')
    expect(wrapper.text()).toContain('RAG参考资料')
  })

  it('keeps the shared server-derived source renderer user-safe across overview and quality views', async () => {
    const wrapper = mount(CourseDetail)
    await flushPromises()

    expect(wrapper.getComponent(GenerationSourceNotice).props('summary')).toStrictEqual(source)
    expect(wrapper.getComponent(GenerationSourceNotice).props('visibility')).toBe('user-safe')
    await wrapper.get('[data-testid="course-tab-quality"]').trigger('click')

    expect(wrapper.getComponent(GenerationSourceNotice).props('summary')).toStrictEqual(source)
    expect(wrapper.getComponent(GenerationSourceNotice).props('visibility')).toBe('user-safe')
    expect(wrapper.text()).toContain('课程结构与目标一致')
  })

  it('restores a shared resource or quality tab selected from the learning path page', async () => {
    mocks.routeQuery.tab = 'resources'
    const wrapper = mount(CourseDetail)
    await flushPromises()

    expect(wrapper.find('[data-testid="course-resources"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="course-overview"]').exists()).toBe(false)
  })

  it('maps a raw course 404 to a user-safe Chinese empty state', async () => {
    mocks.getCoursePackage.mockRejectedValueOnce(
      new ApiRequestError('course not found', { status: 404 }),
    )

    const wrapper = mount(CourseDetail)
    await flushPromises()

    expect(wrapper.text()).toContain('课程不存在或已被移除')
    expect(wrapper.text()).toContain('未找到对应课程，请返回我的课程列表重新选择。')
    expect(wrapper.text()).not.toContain('course not found')
  })
})
