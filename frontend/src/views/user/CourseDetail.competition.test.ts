import { flushPromises, shallowMount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiRequestError } from '@/api/request'
import GenerationSourceNotice from '@/components/common/GenerationSourceNotice.vue'
import CollaborationTracePanel from '@/components/multiAgent/CollaborationTracePanel.vue'
import { generationSourceFixture } from '@/test/generation-source-fixture'
import CourseDetail from './CourseDetail.vue'

const source = generationSourceFixture({
  content_source: 'mixed', seed_involved: true,
  resource_contract_version: 'phase4.rag.v1',
  quality_gate_version: 'phase4.rag.quality.v1',
})
const mocks = vi.hoisted(() => ({
  getCoursePackage: vi.fn(), getCourseSlides: vi.fn(), getPracticeGuide: vi.fn(),
  getCourseLearningPath: vi.fn(), getCourseReviewReport: vi.fn(),
  toCourseDetailView: vi.fn(),
  getCourseScenes: vi.fn(), routerPush: vi.fn(),
  getCollaborationTrace: vi.fn(),
}))
const handout = {
  contract_version: 'phase4.rag.v1', learner_segment: 'backend_developer',
  resource_source: 'rule_fallback', title: '可部署 RAG 讲义',
  summary: '围绕服务化 RAG 的完整讲义。', learning_objectives: ['完成检索服务', '定位召回问题'],
  chapters: [{ contract_version: 'phase4.rag.v1', chapter_id: 'retrieval-service',
    title: '检索服务', learning_objectives: ['实现可观测检索'],
    knowledge_tags: ['retrieval', 'service_deployment'],
    explanation: '从请求入口到检索结果，逐步实现可观测的服务链路。',
    worked_example: '使用 FastAPI 暴露查询接口并记录 Top-K 结果。',
    common_misunderstandings: ['只看接口成功，不检查召回内容。'],
    checkpoint: '能够说明一次请求如何完成检索并返回结果。' }],
}

const baseView = {
  basicInfo: { id: 7, title: 'RAG', domain: 'AI', topic: 'RAG', difficulty: 'easy',
    difficultyLabel: '入门', summary: 'RAG 课程', progress: 0, tags: [], createdAt: '',
    updatedAt: '', canStartLearning: true, learnerSegment: 'backend_developer',
    qualityStatus: 'approved' },
  chapters: [], chapterContents: [], slides: [], practices: [], resources: [],
  generationSource: source, handout, courseStructureTags: ['retrieval', 'service_deployment'],
}
const apiResult = {}
const collaborationSnapshot = {
  task_id: 73,
  contract_version: 'multi-agent.dispute.v1',
  state: 'FINALIZED',
  current_round: 1,
  max_rounds: 3,
  budget_used: 18,
  budget_limit: 54,
  data_scope: 'demo',
  execution_mode: 'offline_rule',
  provider_role: 'none',
  finalized_at: '2026-08-08T08:00:00Z',
  trace: {
    proposals: [],
    critiques: [],
    votes: [],
    disputes: [],
    revisions: [],
    arbitration: null,
  },
}

const commonStubs = {
  ContentCard: {
    props: ['title'],
    template: '<section><h2 v-if="title">{{ title }}</h2><slot /><slot name="footer" /></section>',
  },
  ActionButton: {
    props: ['disabled'],
    emits: ['click'],
    template: '<button :disabled="disabled" @click="$emit(\'click\')"><slot /></button>',
  },
  StatusTag: { props: ['label'], template: '<span>{{ label }}</span>' },
}

vi.mock('vue-router', async (importOriginal) => ({
  ...(await importOriginal<typeof import('vue-router')>()),
  useRoute: () => ({ params: { courseId: '7' } }),
  useRouter: () => ({ push: mocks.routerPush, back: vi.fn() }),
}))
vi.mock('@/stores/user', () => ({ useUserStore: () => ({ ensureValidSession: () => true }) }))
vi.mock('@/api/learning', () => ({ learningApi: { completeCourse: vi.fn() } }))
vi.mock('@/api/scenePlayer', () => ({ getCourseScenes: mocks.getCourseScenes }))
vi.mock('@/api/multiAgent', () => ({ getCollaborationTrace: mocks.getCollaborationTrace }))
vi.mock('@/api/course', () => ({ courseApi: {
  getCoursePackage: mocks.getCoursePackage,
  getCourseSlides: mocks.getCourseSlides,
  getPracticeGuide: mocks.getPracticeGuide,
  getCourseLearningPath: mocks.getCourseLearningPath,
  getCourseReviewReport: mocks.getCourseReviewReport,
  toCourseDetailView: mocks.toCourseDetailView,
} }))

describe('CourseDetail source transparency', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mocks.getCoursePackage.mockResolvedValue(apiResult)
    mocks.getCourseSlides.mockResolvedValue(apiResult)
    mocks.getPracticeGuide.mockResolvedValue(apiResult)
    mocks.getCourseLearningPath.mockResolvedValue(apiResult)
    mocks.getCourseReviewReport.mockResolvedValue(apiResult)
    mocks.toCourseDetailView.mockReturnValue(baseView)
    mocks.getCourseScenes.mockResolvedValue([])
    mocks.getCollaborationTrace.mockResolvedValue(collaborationSnapshot)
  })

  it('passes the server-derived course source DTO unchanged to the shared renderer', async () => {
    const wrapper = shallowMount(CourseDetail)
    await flushPromises()
    expect(wrapper.getComponent(GenerationSourceNotice).props('summary')).toStrictEqual(source)
  })

  it('shows the learner segment, course-structure tags, quality, and structured handout sections', async () => {
    const wrapper = shallowMount(CourseDetail, { global: { stubs: commonStubs } })
    await flushPromises()
    expect(wrapper.text()).toContain('后端开发者')
    expect(wrapper.text()).toContain('课程结构标签')
    expect(wrapper.text()).toContain('retrieval')
    expect(wrapper.text()).toContain('审核通过')
    expect(wrapper.text()).toContain('结构化讲义')
    expect(wrapper.text()).toContain('从请求入口到检索结果')
    expect(wrapper.text()).toContain('使用 FastAPI 暴露查询接口')
    expect(wrapper.text()).toContain('只看接口成功')
    expect(wrapper.text()).toContain('能够说明一次请求')
  })

  it('keeps a rejected course inspectable but disables every learning action with an audit message', async () => {
    mocks.toCourseDetailView.mockReturnValue({
      ...baseView,
      basicInfo: {
        ...baseView.basicInfo, canStartLearning: false, qualityStatus: 'rejected',
        qualityMessage: '结构化资源审核未通过',
      },
      review: {
        reviewStatus: 'rejected', riskLevel: 'high', summary: '结构缺项', issues: [],
        revisionSuggestions: [], qualityStatus: 'rejected', canStartLearning: false,
      },
    })
    const wrapper = shallowMount(CourseDetail, { global: { stubs: commonStubs } })
    await flushPromises()
    expect(wrapper.text()).toContain('审核未通过')
    expect(wrapper.text()).toContain('结构化讲义')
    for (const label of ['继续学习', '标记完成', '课件', '实操', '测试', '路径']) {
      const button = wrapper.findAll('button').find((item) => item.text().includes(label))
      expect(button?.attributes('disabled')).toBeDefined()
    }
  })

  it('keeps warning courses usable and displays the visible warning', async () => {
    mocks.toCourseDetailView.mockReturnValue({
      ...baseView,
      basicInfo: {
        ...baseView.basicInfo, canStartLearning: true, qualityStatus: 'warning',
        qualityMessage: '部分结构标签需要复核',
      },
      review: {
        reviewStatus: 'warning', riskLevel: 'medium', summary: '允许学习但请留意风险',
        issues: [], revisionSuggestions: [], qualityStatus: 'warning', canStartLearning: true,
      },
    })
    const wrapper = shallowMount(CourseDetail, { global: { stubs: commonStubs } })
    await flushPromises()
    expect(wrapper.text()).toContain('课程存在需要关注的风险')
    expect(wrapper.text()).toContain('部分结构标签需要复核')
    const continueButton = wrapper.findAll('button').find((item) => item.text().includes('继续学习'))
    expect(continueButton?.attributes('disabled')).toBeUndefined()
  })

  it('opens the server-selected formal Scene without substituting a demo scope or hard-coded id', async () => {
    mocks.getCourseScenes.mockResolvedValueOnce([{
      scene_id: 'scene-from-server',
      course_id: 7,
      data_scope: 'formal',
      publishable: true,
    }])
    const wrapper = shallowMount(CourseDetail, { global: { stubs: commonStubs } })
    await flushPromises()
    await flushPromises()

    const sceneButton = wrapper.findAll('button').find((item) => item.text().includes('互动课堂'))
    expect(sceneButton?.attributes('disabled')).toBeUndefined()
    await sceneButton?.trigger('click')
    expect(mocks.routerPush).toHaveBeenCalledWith({
      name: 'ScenePlay',
      params: { courseId: '7', sceneId: 'scene-from-server' },
      query: { scope: 'formal' },
    })
  })

  it('does not silently retry demo when the server makes the formal Scene unavailable', async () => {
    mocks.getCourseScenes.mockRejectedValueOnce(new ApiRequestError('formal scene unavailable', { status: 403 }))
    const wrapper = shallowMount(CourseDetail, { global: { stubs: commonStubs } })
    await flushPromises()
    await flushPromises()

    expect(mocks.getCourseScenes).toHaveBeenCalledTimes(1)
    expect(mocks.getCourseScenes).toHaveBeenCalledWith({ courseId: 7, scope: 'formal' })
    expect(mocks.getCourseScenes).not.toHaveBeenCalledWith({ courseId: 7, scope: 'demo' })
    expect(wrapper.get('[data-testid="course-scene-unavailable"]').text())
      .toContain('正式范围暂不可用')
    const sceneButton = wrapper.findAll('button').find((item) => item.text().includes('互动课堂'))
    expect(sceneButton?.attributes('disabled')).toBeDefined()
  })

  it('does not silently retry demo when formal Scenes exist but are not publishable', async () => {
    mocks.getCourseScenes.mockResolvedValueOnce([{
      scene_id: 'blocked-formal-scene',
      course_id: 7,
      data_scope: 'formal',
      publishable: false,
    }])
    const wrapper = shallowMount(CourseDetail, { global: { stubs: commonStubs } })
    await flushPromises()
    await flushPromises()

    expect(mocks.getCourseScenes).toHaveBeenCalledTimes(1)
    expect(mocks.getCourseScenes).toHaveBeenCalledWith({ courseId: 7, scope: 'formal' })
    expect(mocks.getCourseScenes).not.toHaveBeenCalledWith({ courseId: 7, scope: 'demo' })
    expect(wrapper.get('[data-testid="course-scene-unavailable"]').text())
      .toContain('正式范围暂不可用')
  })

  it('uses demo only for a server-designated preview course and never probes formal first', async () => {
    mocks.toCourseDetailView.mockReturnValue({
      ...baseView,
      basicInfo: {
        ...baseView.basicInfo,
        isPreview: true,
        courseVariant: 'preview',
      },
    })
    mocks.getCourseScenes.mockImplementation(({ scope }: { scope: string }) => (
      Promise.resolve(scope === 'demo' ? [{
        scene_id: 'preview-scene-from-server',
        course_id: 7,
        data_scope: 'demo',
        publishable: true,
      }] : [])
    ))
    const wrapper = shallowMount(CourseDetail, { global: { stubs: commonStubs } })
    await flushPromises()
    await flushPromises()

    expect(mocks.getCourseScenes).toHaveBeenCalledTimes(1)
    expect(mocks.getCourseScenes).toHaveBeenCalledWith({ courseId: 7, scope: 'demo' })
    expect(mocks.getCourseScenes).not.toHaveBeenCalledWith({ courseId: 7, scope: 'formal' })
    const sceneButton = wrapper.findAll('button').find((item) => item.text().includes('互动课堂'))
    await sceneButton?.trigger('click')
    expect(mocks.routerPush).toHaveBeenCalledWith({
      name: 'ScenePlay',
      params: { courseId: '7', sceneId: 'preview-scene-from-server' },
      query: { scope: 'demo' },
    })
  })

  it('uses only the demo Scene scope for a personal learning course', async () => {
    mocks.toCourseDetailView.mockReturnValue({
      ...baseView,
      basicInfo: {
        ...baseView.basicInfo,
        isPreview: false,
        courseVariant: 'personal',
      },
    })
    mocks.getCourseScenes.mockResolvedValueOnce([])

    const wrapper = shallowMount(CourseDetail, { global: { stubs: commonStubs } })
    await flushPromises()
    await flushPromises()

    expect(mocks.getCourseScenes).toHaveBeenCalledTimes(1)
    expect(mocks.getCourseScenes).toHaveBeenCalledWith({ courseId: 7, scope: 'demo' })
    expect(mocks.getCourseScenes).not.toHaveBeenCalledWith({ courseId: 7, scope: 'formal' })
    expect(wrapper.get('[data-testid="course-scene-unavailable"]').text())
      .toContain('演示范围暂不可用')
    expect(wrapper.text()).not.toContain('正式范围暂不可用')
  })

  it('opens the authenticated Stage 14 tool entry without creating any tool work from the detail page', async () => {
    const wrapper = shallowMount(CourseDetail, { global: { stubs: commonStubs } })
    await flushPromises()

    const toolsButton = wrapper.findAll('button').find((item) => item.text().includes('扩展工具'))
    expect(toolsButton).toBeDefined()
    await toolsButton?.trigger('click')
    expect(mocks.routerPush).toHaveBeenCalledWith('/courses/7/tools')
  })

  it('loads and renders a collaboration trace only for the server-linked task id', async () => {
    mocks.toCourseDetailView.mockReturnValue({
      ...baseView,
      multiAgentTaskId: collaborationSnapshot.task_id,
    })

    const wrapper = shallowMount(CourseDetail, { global: { stubs: commonStubs } })
    await flushPromises()
    await flushPromises()

    expect(mocks.getCollaborationTrace).toHaveBeenCalledOnce()
    expect(mocks.getCollaborationTrace).toHaveBeenCalledWith(collaborationSnapshot.task_id)
    expect(wrapper.find('[data-testid="course-collaboration-trace"]').exists()).toBe(true)
    expect(wrapper.getComponent(CollaborationTracePanel).props('snapshot')).toStrictEqual(collaborationSnapshot)
  })

  it('does not create, simulate, or load a collaboration task when the course DTO has no task id', async () => {
    const wrapper = shallowMount(CourseDetail, { global: { stubs: commonStubs } })
    await flushPromises()

    expect(mocks.getCollaborationTrace).not.toHaveBeenCalled()
    expect(wrapper.get('[data-testid="course-collaboration-not-configured"]').text())
      .toContain('未关联多智能体协作任务')
    expect(wrapper.findComponent(CollaborationTracePanel).exists()).toBe(false)
  })

  it('fails closed when a returned collaboration snapshot does not match the course-linked task id', async () => {
    mocks.toCourseDetailView.mockReturnValue({
      ...baseView,
      multiAgentTaskId: collaborationSnapshot.task_id,
    })
    mocks.getCollaborationTrace.mockResolvedValue({
      ...collaborationSnapshot,
      task_id: collaborationSnapshot.task_id + 1,
    })

    const wrapper = shallowMount(CourseDetail, { global: { stubs: commonStubs } })
    await flushPromises()
    await flushPromises()

    expect(wrapper.get('[data-testid="course-collaboration-unavailable"]').text())
      .toContain('协作记录当前不可用')
    expect(wrapper.findComponent(CollaborationTracePanel).exists()).toBe(false)
  })

  it.each([403, 404, undefined])(
    'shows a quiet unavailable state when the linked collaboration trace returns %s',
    async (status) => {
      mocks.toCourseDetailView.mockReturnValue({
        ...baseView,
        multiAgentTaskId: collaborationSnapshot.task_id,
      })
      mocks.getCollaborationTrace.mockRejectedValue(
        status === undefined
          ? new Error('network failure')
          : new ApiRequestError('trace unavailable', { status }),
      )

      const wrapper = shallowMount(CourseDetail, { global: { stubs: commonStubs } })
      await flushPromises()
      await flushPromises()

      expect(mocks.getCollaborationTrace).toHaveBeenCalledWith(collaborationSnapshot.task_id)
      expect(wrapper.get('[data-testid="course-collaboration-unavailable"]').text())
        .toContain('协作记录当前不可用')
      expect(wrapper.findComponent(CollaborationTracePanel).exists()).toBe(false)
    },
  )

  it('adapts explicit Phase 4 resource fields without deriving a source from slide layout', async () => {
    const actual = await vi.importActual<typeof import('@/api/course')>('@/api/course')
    const explicitSeedHandout = { ...handout, resource_source: 'seed' }
    const result = actual.toCourseDetailView({
      coursePackage: {
        course_id: 7, title: 'RAG', domain: 'AI', topic: 'RAG', difficulty: 'intermediate',
        multi_agent_task_id: collaborationSnapshot.task_id,
        summary: 'RAG', status: 'published', review_status: 'passed',
        resource_contract_version: 'phase4.rag.v1', learner_segment: 'backend_developer',
        resource_sources: { contract_version: 'phase4.rag.v1', handout: 'seed',
          practice: 'seed', assessment: 'seed', learning_path: 'seed' },
        quality_gate_version: 'phase4.rag.quality.v1', quality_status: 'approved',
        quality_risk_level: 'low', quality_message: '通过', can_start_learning: true,
        resources: { slides_count: 1, has_practice_guide: true, test_items_count: 4,
          has_learning_path: true, has_review_report: true },
        generation_source: source,
      },
      slidesResult: {
        course_id: 7, contract_version: 'phase4.rag.v1', learner_segment: 'backend_developer',
        resource_source: 'seed', handout: explicitSeedHandout,
        slides: [{ slide_no: 1, title: '封面', content_html: '<p>RAG</p>',
          layout_type: 'p4rag_handout_v1__real_llm', used_chunk_ids: [] }],
      },
    } as unknown as Parameters<typeof actual.toCourseDetailView>[0])
    expect(result.handout?.resource_source).toBe('seed')
    expect(result.basicInfo.learnerSegment).toBe('backend_developer')
    expect(result.courseStructureTags).toEqual(['retrieval', 'service_deployment'])
    expect(result.multiAgentTaskId).toBe(collaborationSnapshot.task_id)
  })

  it('adapts structured Phase 5 courseware before legacy slide html', async () => {
    const actual = await vi.importActual<typeof import('@/api/course')>('@/api/course')
    const coursewareSlides = Array.from({ length: 14 }, (_, index) => ({
      slide_id: `courseware-slide-${String(index + 1).padStart(2, '0')}`,
      slide_no: index + 1,
      teaching_objective: `第 ${index + 1} 页教学目的`,
      title: index === 0 ? '课程封面' : `课堂页 ${index + 1}`,
      subtitle: '结构化 RAG 课堂课件',
      key_points: ['先检索', '再生成'],
      example: index === 0 ? '课堂例子' : null,
      speaker_notes: `第 ${index + 1} 页讲者备注`,
      layout_hint: index === 0 ? 'cover' : index === 13 ? 'summary' : 'concept',
      knowledge_tags: ['rag_overview'],
      citations: [],
      difficulty_marker: 'foundational',
    }))

    const result = actual.toCourseDetailView({
      coursePackage: {
        course_id: 7, title: 'RAG', domain: 'AI', topic: 'RAG', difficulty: 'intermediate',
        summary: 'RAG', status: 'published', review_status: 'passed',
        resource_contract_version: 'phase4.rag.v1', learner_segment: 'backend_developer',
        resource_sources: { contract_version: 'phase4.rag.v1', handout: 'rule_fallback',
          practice: 'rule_fallback', assessment: 'rule_fallback', learning_path: 'rule_fallback' },
        quality_gate_version: 'phase4.rag.quality.v1', quality_status: 'approved',
        quality_risk_level: 'low', quality_message: '通过', can_start_learning: true,
        resources: { slides_count: 8, has_practice_guide: true, test_items_count: 4,
          has_learning_path: true, has_review_report: true },
        generation_source: source,
      },
      slidesResult: {
        course_id: 7, contract_version: 'phase4.rag.v1', learner_segment: 'backend_developer',
        resource_source: 'rule_fallback', courseware_status: 'ready', courseware_error: null,
        courseware: {
          contract_version: 'phase5.courseware.v1',
          learner_profile_id: 'backend_developer',
          title: '后端开发者 RAG 课堂课件',
          generation_source: 'rule_transform',
          upstream_resource_source: 'rule_fallback',
          fallback_used: false,
          evidence_chain_status: 'not_enabled',
          slides: coursewareSlides,
        },
        slides: Array.from({ length: 8 }, (_, index) => ({
          slide_no: index + 1,
          title: `Legacy ${index + 1}`,
          content_html: `<p>Legacy ${index + 1}</p>`,
          layout_type: 'content',
          used_chunk_ids: [],
        })),
      },
    } as unknown as Parameters<typeof actual.toCourseDetailView>[0])

    expect(result.slides).toHaveLength(14)
    expect(result.slides[0]).toMatchObject({
      id: 'courseware-slide-01',
      title: '课程封面',
      layout: 'cover',
      difficultyMarker: 'foundational',
      knowledgeTags: ['rag_overview'],
    })
    expect(result.slides[0].teachingObjective).toBe('第 1 页教学目的')
    expect(result.slides[0].speakerNotes).toBe('第 1 页讲者备注')
  })
})
