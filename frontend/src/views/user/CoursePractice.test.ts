import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import CoursePractice from './CoursePractice.vue'

const mocks = vi.hoisted(() => ({
  getCoursePackage: vi.fn(),
  getPracticeGuide: vi.fn(),
  submitPractice: vi.fn(),
  push: vi.fn(),
  ensureValidSession: vi.fn(() => true),
  promptLoginRequired: vi.fn(),
  success: vi.fn(),
  warning: vi.fn(),
  error: vi.fn(),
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
}

const guide = {
  practice_guide_id: 12,
  title: '构建基础向量检索流程',
  objective: '使用向量模型与向量数据库，构建一个最小可用的向量检索流程。',
  prerequisites: ['Python 3.11', 'FAISS'],
  steps: ['读取文档并切分', '生成向量', '写入向量数据库', '实现 Top-K 查询'],
  acceptance_criteria: ['提交检索流程结果', '说明检索参数'],
  common_errors: ['索引维度不一致'],
}

vi.mock('vue-router', async (importOriginal) => ({
  ...(await importOriginal<typeof import('vue-router')>()),
  useRoute: () => ({ params: { courseId: '7' }, query: {} }),
  useRouter: () => ({ push: mocks.push }),
}))
vi.mock('@/stores/user', () => ({
  useUserStore: () => ({ ensureValidSession: mocks.ensureValidSession }),
}))
vi.mock('@/utils/login-required', () => ({
  promptLoginRequired: mocks.promptLoginRequired,
}))
vi.mock('@/api/course', () => ({
  courseApi: {
    getCoursePackage: mocks.getCoursePackage,
    getPracticeGuide: mocks.getPracticeGuide,
  },
}))
vi.mock('@/api/learning', () => ({
  learningApi: { submitPractice: mocks.submitPractice },
}))
vi.mock('element-plus', async (importOriginal) => ({
  ...(await importOriginal<typeof import('element-plus')>()),
  ElMessage: {
    success: mocks.success,
    warning: mocks.warning,
    error: mocks.error,
  },
}))

describe('CoursePractice immersive practice page', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mocks.ensureValidSession.mockReturnValue(true)
    mocks.getCoursePackage.mockResolvedValue(coursePackage)
    mocks.getPracticeGuide.mockResolvedValue(guide)
    mocks.submitPractice.mockResolvedValue({})
  })

  it('renders the real guide and course title without inventing unavailable metadata', async () => {
    const wrapper = mount(CoursePractice)
    await flushPromises()

    expect(wrapper.text()).toContain('RAG后端开发实战')
    expect(wrapper.text()).toContain('构建基础向量检索流程')
    expect(wrapper.text()).toContain('使用向量模型与向量数据库')
    expect(wrapper.text()).toContain('Python 3.11')
    expect(wrapper.text()).toContain('读取文档并切分')
    expect(wrapper.text()).toContain('提交检索流程结果')
    expect(wrapper.text()).toContain('索引维度不一致')
    expect(wrapper.text()).toContain('预计时间')
    expect(wrapper.text()).toContain('未提供')
    expect(wrapper.text()).toContain('课程配套实操')
    expect(wrapper.text()).not.toContain('30–40 分钟')
    expect(wrapper.text()).not.toContain('第3章')
  })

  it('uses the existing submission contract for save and complete actions', async () => {
    const wrapper = mount(CoursePractice)
    await flushPromises()

    await wrapper.get('[data-testid="practice-submission"]').setValue('已完成 Top-K 检索并记录参数。')
    await wrapper.get('[data-testid="save-practice"]').trigger('click')
    await flushPromises()

    expect(mocks.submitPractice).toHaveBeenNthCalledWith(1, {
      course_id: 7,
      practice_guide_id: 12,
      completion_status: 'in_progress',
      submission_text: '已完成 Top-K 检索并记录参数。',
    })

    await wrapper.get('[data-testid="submit-practice"]').trigger('click')
    await flushPromises()

    expect(mocks.submitPractice).toHaveBeenNthCalledWith(2, {
      course_id: 7,
      practice_guide_id: 12,
      completion_status: 'completed',
      submission_text: '已完成 Top-K 检索并记录参数。',
    })
  })

  it('prompts signed-out users before saving or submitting', async () => {
    mocks.ensureValidSession.mockReturnValue(false)
    const wrapper = mount(CoursePractice)
    await flushPromises()

    await wrapper.get('[data-testid="save-practice"]').trigger('click')

    expect(mocks.submitPractice).not.toHaveBeenCalled()
    expect(mocks.promptLoginRequired).toHaveBeenCalledOnce()
  })

  it('keeps guide and submission failures user-safe', async () => {
    mocks.getPracticeGuide.mockRejectedValueOnce(new Error('provider stack secret'))
    const failedLoad = mount(CoursePractice)
    await flushPromises()

    expect(failedLoad.text()).toContain('实操指南加载失败，请稍后重试。')
    expect(failedLoad.text()).not.toContain('provider stack secret')

    mocks.getPracticeGuide.mockResolvedValueOnce(guide)
    mocks.submitPractice.mockRejectedValueOnce(new Error('database internal secret'))
    const failedSubmit = mount(CoursePractice)
    await flushPromises()
    await failedSubmit.get('[data-testid="submit-practice"]').trigger('click')
    await flushPromises()

    expect(mocks.error).toHaveBeenCalledWith('实操进度暂未保存，请稍后重试。')
    expect(mocks.error).not.toHaveBeenCalledWith('database internal secret')
  })
})
