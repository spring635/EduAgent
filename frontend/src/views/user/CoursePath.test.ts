import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import GenerationSourceNotice from '@/components/common/GenerationSourceNotice.vue'
import { generationSourceFixture } from '@/test/generation-source-fixture'
import CoursePath from './CoursePath.vue'

const source = generationSourceFixture({ content_source: 'rule_fallback', fallback_used: true })
const mocks = vi.hoisted(() => ({
  getCoursePackage: vi.fn(),
  getCourseLearningPath: vi.fn(),
  getMyProfile: vi.fn(),
  push: vi.fn(),
}))

const coursePackage = {
  course_id: 7,
  title: 'RAG后端开发实战',
  domain: 'RAG',
  topic: 'RAG工程开发',
  difficulty: 'intermediate',
  summary: '面向具备 Python 或后端基础的学习者',
  status: 'published',
  review_status: 'passed',
  resources: {
    slides_count: 8,
    has_practice_guide: true,
    test_items_count: 10,
    has_learning_path: true,
    has_review_report: true,
  },
  generation_source: source,
  view: {
    basicInfo: {
      id: 7,
      title: 'RAG后端开发实战',
      domain: 'RAG',
      topic: 'RAG工程开发',
      difficulty: 'intermediate',
      difficultyLabel: '进阶',
      summary: '面向具备 Python 或后端基础的学习者',
      progress: 50,
      createdAt: '',
      updatedAt: '',
      isFavorite: false,
      tags: ['Embedding', '向量检索'],
      canStartLearning: true,
    },
    chapters: [
      { id: 'chapter-1', title: 'RAG基础概念', summary: '', status: 'pending', duration: '', moduleTitle: '建立基础' },
      { id: 'chapter-2', title: '文档处理与分块', summary: '', status: 'pending', duration: '', moduleTitle: '建立基础' },
      { id: 'chapter-3', title: 'Embedding与向量检索', summary: '', status: 'pending', duration: '', moduleTitle: '核心技术' },
      { id: 'chapter-4', title: '构建RAG后端服务', summary: '', status: 'pending', duration: '', moduleTitle: '工程实践' },
    ],
  },
}

const learningPath = {
  path_nodes: [
    { order: 1, title: 'RAG基础概念', status: 'completed' },
    { order: 2, title: '文档处理与分块', status: 'completed' },
    { order: 3, title: 'Embedding与向量检索', status: 'current' },
    { order: 4, title: '构建RAG后端服务', status: 'pending' },
  ],
  next_recommendation: '完成向量检索练习后进入工程实践。',
  generation_source: source,
}

const profile = {
  goal_summary: '构建可部署的 RAG 后端服务',
  ability_profile: {
    strong_points: ['Python后端开发'],
    weak_points: ['检索效果评估'],
    ability_scores: [],
  },
  preference_tags: [],
  learning_path: [],
  improvement_suggestions: [],
  recommended_courses: [],
  updated_at: '2026-08-10',
}

vi.mock('vue-router', async (importOriginal) => ({
  ...(await importOriginal<typeof import('vue-router')>()),
  useRoute: () => ({ params: { courseId: '7' }, query: {} }),
  useRouter: () => ({ push: mocks.push, back: vi.fn() }),
}))
vi.mock('@/stores/user', () => ({ useUserStore: () => ({ isLoggedIn: true }) }))
vi.mock('@/api/course', () => ({
  courseApi: {
    getCoursePackage: mocks.getCoursePackage,
    getCourseLearningPath: mocks.getCourseLearningPath,
  },
}))
vi.mock('@/api/profile', () => ({ profileApi: { getMyProfile: mocks.getMyProfile } }))

describe('CoursePath redesigned learning route', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mocks.getCoursePackage.mockResolvedValue(coursePackage)
    mocks.getCourseLearningPath.mockResolvedValue(learningPath)
    mocks.getMyProfile.mockResolvedValue(profile)
  })

  it('groups chapters only by real module titles while keeping learning-path statuses authoritative', async () => {
    const wrapper = mount(CoursePath)
    await flushPromises()

    expect(wrapper.text()).toContain('阶段一 · 建立基础')
    expect(wrapper.text()).toContain('阶段二 · 核心技术')
    expect(wrapper.text()).toContain('阶段三 · 工程实践')
    expect(wrapper.get('[data-testid="path-node-1"]').attributes('data-status')).toBe('completed')
    expect(wrapper.get('[data-testid="path-node-3"]').attributes('data-status')).toBe('current')
  })

  it('uses a neutral group title when the course package has no module title', async () => {
    mocks.getCoursePackage.mockResolvedValue({
      ...coursePackage,
      view: {
        ...coursePackage.view,
        chapters: coursePackage.view.chapters.map((chapter) => ({ ...chapter, moduleTitle: '' })),
      },
    })
    const wrapper = mount(CoursePath)
    await flushPromises()

    expect(wrapper.text()).toContain('阶段一 · 学习阶段')
  })

  it('uses profile facts only when the profile request returns trusted data', async () => {
    const wrapper = mount(CoursePath)
    await flushPromises()

    expect(wrapper.text()).toContain('基于你的学习画像')
    expect(wrapper.text()).toContain('Python后端开发')

    mocks.getMyProfile.mockRejectedValueOnce(new Error('not available'))
    const noProfileWrapper = mount(CoursePath)
    await flushPromises()

    expect(noProfileWrapper.text()).not.toContain('基于你的学习画像')
    expect(noProfileWrapper.text()).toContain('依据课程结构')
  })

  it('strips trailing punctuation from the profile goal before composing copy', async () => {
    mocks.getMyProfile.mockResolvedValue({ ...profile, goal_summary: '构建可部署的 RAG 后端服务。' })
    const wrapper = mount(CoursePath)
    await flushPromises()

    expect(wrapper.text()).toContain('当前目标是构建可部署的 RAG 后端服务。')
    expect(wrapper.text()).not.toContain('。。')
  })

  it('keeps the common course tabs functional and renders source data in user-safe mode', async () => {
    const wrapper = mount(CoursePath)
    await flushPromises()

    await wrapper.get('[data-testid="course-tab-overview"]').trigger('click')
    expect(mocks.push).toHaveBeenCalledWith('/courses/7')
    expect(wrapper.getComponent(GenerationSourceNotice).props('summary')).toStrictEqual(source)
    expect(wrapper.getComponent(GenerationSourceNotice).props('visibility')).toBe('user-safe')
  })
})
