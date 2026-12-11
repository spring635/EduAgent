import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import CourseTest from './CourseTest.vue'

const mocks = vi.hoisted(() => ({
  getCoursePackage: vi.fn(),
  getCourseTestItems: vi.fn(),
  submitTest: vi.fn(),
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
    test_items_count: 4,
    has_learning_path: true,
    has_review_report: true,
  },
  generation_source: {},
}

const testItems = {
  course_id: 7,
  items: [
    {
      id: 11,
      question_type: 'single_choice',
      question: '向量检索主要依据什么寻找相关内容？',
      options: ['关键词完全匹配', '语义相似度', '文件创建时间', '文档长度'],
      difficulty: 'intermediate',
      score: 25,
    },
    {
      id: 12,
      question_type: 'single_choice',
      question: 'Embedding 的作用是什么？',
      options: ['将文本转换为向量', '删除文档', '生成数据库密码', '压缩图片'],
      difficulty: 'easy',
      score: 25,
    },
    {
      id: 13,
      question_type: 'single_choice',
      question: 'Top-K 参数控制什么？',
      options: ['返回结果数量', '模型温度', '索引维度', '文档格式'],
      difficulty: 'intermediate',
      score: 25,
    },
    {
      id: 14,
      question_type: 'short_answer',
      question: '简述一次向量检索流程。',
      options: [],
      difficulty: 'advanced',
      score: 25,
    },
  ],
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
    getCourseTestItems: mocks.getCourseTestItems,
  },
}))
vi.mock('@/api/learning', () => ({
  learningApi: { submitTest: mocks.submitTest },
}))
vi.mock('element-plus', async (importOriginal) => ({
  ...(await importOriginal<typeof import('element-plus')>()),
  ElMessage: {
    success: mocks.success,
    warning: mocks.warning,
    error: mocks.error,
  },
}))

describe('CourseTest focused test workspace', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mocks.ensureValidSession.mockReturnValue(true)
    mocks.getCoursePackage.mockResolvedValue(coursePackage)
    mocks.getCourseTestItems.mockResolvedValue(testItems)
    mocks.submitTest.mockResolvedValue({
      submission_id: 91,
      score: 86,
      correct_rate: 0.86,
      weak_points: ['检索参数调整'],
      next_recommendation: '复习检索参数后继续下一章。',
    })
  })

  it('renders real course and item data without inventing chapter metadata', async () => {
    const wrapper = mount(CourseTest)
    await flushPromises()

    expect(wrapper.text()).toContain('RAG后端开发实战')
    expect(wrapper.text()).toContain('课程阶段测试')
    expect(wrapper.text()).toContain('题目 1 / 4')
    expect(wrapper.text()).toContain('已完成 0 / 4')
    expect(wrapper.text()).toContain('向量检索主要依据什么寻找相关内容？')
    expect(wrapper.text()).not.toContain('第3章')
  })

  it('moves between questions, tracks answers, and restores prior selections', async () => {
    const wrapper = mount(CourseTest)
    await flushPromises()

    await wrapper.get('[data-testid="answer-11-1"]').trigger('click')
    expect(wrapper.text()).toContain('已完成 1 / 4')
    expect(wrapper.get('[data-testid="answer-11-1"]').attributes('aria-checked')).toBe('true')

    await wrapper.get('[data-testid="next-question"]').trigger('click')
    expect(wrapper.text()).toContain('题目 2 / 4')
    expect(wrapper.text()).toContain('Embedding 的作用是什么？')

    await wrapper.get('[data-testid="previous-question"]').trigger('click')
    expect(wrapper.get('[data-testid="answer-11-1"]').attributes('aria-checked')).toBe('true')
  })

  it('supports direct question navigation and exposes truthful states', async () => {
    const wrapper = mount(CourseTest)
    await flushPromises()

    await wrapper.get('[data-testid="answer-11-1"]').trigger('click')
    await wrapper.get('[data-testid="question-nav-3"]').trigger('click')

    expect(wrapper.text()).toContain('题目 3 / 4')
    expect(wrapper.get('[data-testid="question-nav-1"]').classes()).toContain('question-nav__item--answered')
    expect(wrapper.get('[data-testid="question-nav-3"]').attributes('aria-current')).toBe('step')
  })

  it('submits the existing API contract only after every answer is complete', async () => {
    const wrapper = mount(CourseTest)
    await flushPromises()

    await wrapper.get('[data-testid="answer-11-1"]').trigger('click')
    await wrapper.get('[data-testid="question-nav-2"]').trigger('click')
    await wrapper.get('[data-testid="answer-12-0"]').trigger('click')
    await wrapper.get('[data-testid="question-nav-3"]').trigger('click')
    await wrapper.get('[data-testid="answer-13-0"]').trigger('click')
    await wrapper.get('[data-testid="question-nav-4"]').trigger('click')
    await wrapper.get('[data-testid="text-answer-14"]').setValue('切分文本、生成向量、建立索引并执行 Top-K 查询。')
    await wrapper.get('[data-testid="submit-test"]').trigger('click')
    await flushPromises()

    expect(mocks.submitTest).toHaveBeenCalledWith({
      course_id: 7,
      answers: [
        { item_id: 11, answer: '语义相似度' },
        { item_id: 12, answer: '将文本转换为向量' },
        { item_id: 13, answer: '返回结果数量' },
        { item_id: 14, answer: '切分文本、生成向量、建立索引并执行 Top-K 查询。' },
      ],
    })
    expect(wrapper.text()).toContain('测试完成')
    expect(wrapper.text()).toContain('得分 86 分')
    expect(wrapper.text()).toContain('正确率 86%')
    expect(wrapper.text()).toContain('检索参数调整')
    expect(wrapper.text()).toContain('复习检索参数后继续下一章。')
    expect(wrapper.text()).not.toContain('第5题')
    expect(wrapper.text()).not.toContain('正确答案')
  })

  it('offers only routes supported by the current course contract after submission', async () => {
    const wrapper = mount(CourseTest)
    await flushPromises()

    await wrapper.get('[data-testid="answer-11-1"]').trigger('click')
    await wrapper.get('[data-testid="question-nav-2"]').trigger('click')
    await wrapper.get('[data-testid="answer-12-0"]').trigger('click')
    await wrapper.get('[data-testid="question-nav-3"]').trigger('click')
    await wrapper.get('[data-testid="answer-13-0"]').trigger('click')
    await wrapper.get('[data-testid="question-nav-4"]').trigger('click')
    await wrapper.get('[data-testid="text-answer-14"]').setValue('完成向量检索流程。')
    await wrapper.get('[data-testid="submit-test"]').trigger('click')
    await flushPromises()

    await wrapper.get('[data-testid="continue-learning"]').trigger('click')
    expect(mocks.push).toHaveBeenLastCalledWith('/courses/7/slides')

    await wrapper.get('[data-testid="return-course-overview"]').trigger('click')
    expect(mocks.push).toHaveBeenLastCalledWith('/courses/7')
  })

  it('prompts signed-out users before submission', async () => {
    mocks.ensureValidSession.mockReturnValue(false)
    const wrapper = mount(CourseTest)
    await flushPromises()

    await wrapper.get('[data-testid="answer-11-1"]').trigger('click')
    await wrapper.get('[data-testid="question-nav-2"]').trigger('click')
    await wrapper.get('[data-testid="answer-12-0"]').trigger('click')
    await wrapper.get('[data-testid="question-nav-3"]').trigger('click')
    await wrapper.get('[data-testid="answer-13-0"]').trigger('click')
    await wrapper.get('[data-testid="question-nav-4"]').trigger('click')
    await wrapper.get('[data-testid="text-answer-14"]').setValue('完成检索流程。')
    await wrapper.get('[data-testid="submit-test"]').trigger('click')

    expect(mocks.submitTest).not.toHaveBeenCalled()
    expect(mocks.promptLoginRequired).toHaveBeenCalledOnce()
  })

  it('keeps load and submission failures user-safe', async () => {
    mocks.getCourseTestItems.mockRejectedValueOnce(new Error('provider stack secret'))
    const failedLoad = mount(CourseTest)
    await flushPromises()

    expect(failedLoad.text()).toContain('测试题加载失败，请稍后重试。')
    expect(failedLoad.text()).not.toContain('provider stack secret')

    mocks.getCourseTestItems.mockResolvedValueOnce(testItems)
    mocks.submitTest.mockRejectedValueOnce(new Error('database internal secret'))
    const failedSubmit = mount(CourseTest)
    await flushPromises()
    for (const testId of [
      'answer-11-1',
      'question-nav-2',
      'answer-12-0',
      'question-nav-3',
      'answer-13-0',
      'question-nav-4',
    ] as const) {
      await failedSubmit.get(`[data-testid="${testId}"]`).trigger('click')
    }
    await failedSubmit.get('[data-testid="text-answer-14"]').setValue('完成检索流程。')
    await failedSubmit.get('[data-testid="submit-test"]').trigger('click')
    await flushPromises()

    expect(mocks.error).toHaveBeenCalledWith('测试暂未提交，请稍后重试。')
    expect(mocks.error).not.toHaveBeenCalledWith('database internal secret')
  })
})
