import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { nextTick } from 'vue'

import { SceneContractError, type SceneDetail } from '@/api/scenePlayer'
import { useUserStore } from '@/stores/user'
import ScenePlayer from './ScenePlayer.vue'

const H = 'a'.repeat(64)

function sceneDetail(overrides: Partial<SceneDetail> = {}): SceneDetail {
  return {
    scene: {
      schema_version: 'scene.v1',
      scene_id: 'scene-rag-intro',
      course_id: 7,
      position: 1,
      title: 'RAG 简介',
      scene_type: 'lecture',
      blocks: [{ block_id: 'block-concept', revision_hash: H, role: 'primary' }],
      actions: [{ action_id: 'act-speak', position: 1, content_hash: H }],
      execution_mode: 'offline_rule',
      provider_role: 'none',
      data_scope: 'demo',
      formal_gate_refs: [],
      audit_status: 'passed',
      validator_version: 'scene.v1.validator.1',
      stale: false,
      governance_revision: 0,
      content_revision_hash: H,
      legacy: false,
      learning_objectives: [],
    },
    actions: [
      {
        schema_version: 'action.v1',
        action_id: 'act-speak',
        action_type: 'speech',
        scene_id: 'scene-rag-intro',
        scene_revision_hash: H,
        position: 1,
        payload: { action_type: 'speech', text: 'RAG 即检索增强生成' },
        bind_block_id: 'block-concept',
        canonical_source_anchor: { document_version_id: 1, canonical_chunk_id: 2 },
        knowledge_insufficient: false,
        execution_mode: 'offline_rule',
        provider_role: 'none',
        data_scope: 'demo',
      },
    ],
    blockers: [],
    resume_available: false,
    resume_status: null,
    last_action_position: 0,
    resume_generation: 0,
    ...overrides,
  }
}

const mocks = vi.hoisted(() => ({
  getCourseSceneDetail: vi.fn(),
  saveSceneProgress: vi.fn().mockResolvedValue({ saved: null, created: true }),
  recordSceneEvent: vi.fn().mockResolvedValue({ recorded: true }),
}))

vi.mock('@/api/scenePlayer', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/scenePlayer')>()
  return {
    ...actual,
    getCourseSceneDetail: mocks.getCourseSceneDetail,
    saveSceneProgress: mocks.saveSceneProgress,
    recordSceneEvent: mocks.recordSceneEvent,
  }
})

beforeEach(() => {
  vi.clearAllMocks()
  setActivePinia(createPinia())
})

describe('ScenePlayer 状态机', () => {
  it('加载成功后进入播放并展示第一个 Action', async () => {
    mocks.getCourseSceneDetail.mockResolvedValue(sceneDetail())
    const wrapper = mount(ScenePlayer, {
      props: { courseId: 7, sceneId: 'scene-rag-intro', scope: 'demo' },
    })
    await flushPromises()
    expect(wrapper.find('[data-testid="scene-player-speech"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="scene-player-next"]').exists()).toBe(true)
  })

  it('加载失败显示错误且不渲染动作', async () => {
    mocks.getCourseSceneDetail.mockRejectedValue(new SceneContractError('bad'))
    const wrapper = mount(ScenePlayer, {
      props: { courseId: 7, sceneId: 'scene-rag-intro', scope: 'demo' },
    })
    await flushPromises()
    expect(wrapper.find('[data-testid="scene-player-error"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="scene-player-speech"]').exists()).toBe(false)
  })

  it('暂停/恢复切换状态', async () => {
    mocks.getCourseSceneDetail.mockResolvedValue(sceneDetail())
    const wrapper = mount(ScenePlayer, {
      props: { courseId: 7, sceneId: 'scene-rag-intro', scope: 'demo' },
    })
    await flushPromises()
    // 初始：暂停可用，恢复禁用
    expect(wrapper.find('[data-testid="scene-player-pause"]').attributes('disabled')).toBeUndefined()
    expect(wrapper.find('[data-testid="scene-player-resume"]').attributes('disabled')).toBeDefined()
    // 暂停后：恢复可用
    await wrapper.find('[data-testid="scene-player-pause"]').trigger('click')
    expect(wrapper.find('[data-testid="scene-player-resume"]').attributes('disabled')).toBeUndefined()
    expect(wrapper.find('[data-testid="scene-player-pause"]').attributes('disabled')).toBeDefined()
    // 恢复后：暂停可用
    await wrapper.find('[data-testid="scene-player-resume"]').trigger('click')
    expect(wrapper.find('[data-testid="scene-player-pause"]').attributes('disabled')).toBeUndefined()
  })

  it('最后一个 Action 完成后进入 completed', async () => {
    mocks.getCourseSceneDetail.mockResolvedValue(sceneDetail())
    const wrapper = mount(ScenePlayer, {
      props: { courseId: 7, sceneId: 'scene-rag-intro', scope: 'demo' },
    })
    await flushPromises()
    await wrapper.find('[data-testid="scene-player-next"]').trigger('click')
    expect(wrapper.find('[data-testid="scene-player-completed"]').exists()).toBe(true)
  })

  it('reports the persisted action position rather than its array index', async () => {
    const detail = sceneDetail()
    detail.scene.actions = [{ ...detail.scene.actions[0], position: 7 }]
    detail.actions = [{ ...detail.actions[0], position: 7 }]
    mocks.getCourseSceneDetail.mockResolvedValue(detail)
    const userStore = useUserStore()
    userStore.setLoginState('opaque-token', { id: 42, username: 'learner', role: 'user' })

    const wrapper = mount(ScenePlayer, {
      props: { courseId: 7, sceneId: 'scene-rag-intro', scope: 'demo' },
    })
    await flushPromises()
    await wrapper.find('[data-testid="scene-player-next"]').trigger('click')
    await flushPromises()

    const executed = mocks.recordSceneEvent.mock.calls.find(
      ([, event]) => event.event_type === 'scene_action_executed',
    )
    expect(executed?.[1]).toEqual(expect.objectContaining({
      action_id: 'act-speak',
      position: 7,
    }))
  })

  it('revision 不匹配（旧 Action）→ 拒绝执行并跳过', async () => {
    mocks.getCourseSceneDetail.mockResolvedValue(
      sceneDetail({
        actions: [
          {
            schema_version: 'action.v1',
            action_id: 'act-old',
            action_type: 'speech',
            scene_id: 'scene-rag-intro',
            scene_revision_hash: 'b'.repeat(64), // 与当前 scene hash 不一致
            position: 1,
            payload: { action_type: 'speech', text: '旧讲解' },
            bind_block_id: 'block-concept',
            canonical_source_anchor: { document_version_id: 1, canonical_chunk_id: 2 },
            knowledge_insufficient: false,
            execution_mode: 'offline_rule',
            provider_role: 'none',
            data_scope: 'demo',
          },
        ],
      }),
    )
    const wrapper = mount(ScenePlayer, {
      props: { courseId: 7, sceneId: 'scene-rag-intro', scope: 'demo' },
    })
    await flushPromises()
    await nextTick()
    // 旧 Action 不渲染为 speech（被跳过），显示已拒绝列表
    expect(wrapper.find('[data-testid="scene-player-rejected"]').exists()).toBe(true)
  })
})

describe('ScenePlayer 降级', () => {
  it('非白名单 Action 不执行并记录拒绝', async () => {
    const detail = sceneDetail()
    const badAction = {
      schema_version: 'action.v1',
      action_id: 'act-evil',
      action_type: 'hack' as never,
      scene_id: 'scene-rag-intro',
      scene_revision_hash: H,
      position: 1,
      payload: { action_type: 'hack' },
      bind_block_id: 'block-concept',
      canonical_source_anchor: null,
      knowledge_insufficient: false,
      execution_mode: 'offline_rule',
      provider_role: 'none',
      data_scope: 'demo',
    }
    mocks.getCourseSceneDetail.mockResolvedValue({ ...detail, actions: [badAction] })
    const wrapper = mount(ScenePlayer, {
      props: { courseId: 7, sceneId: 'scene-rag-intro', scope: 'demo' },
    })
    await flushPromises()
    await nextTick()
    expect(wrapper.find('[data-testid="scene-player-rejected"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="scene-player-rejected"]').text()).toContain('act-evil')
  })

  it('未知 widget 类型不渲染模板且不崩溃', async () => {
    const detail = sceneDetail()
    const widgetAction = {
      schema_version: 'action.v1',
      action_id: 'act-widget',
      action_type: 'widget' as const,
      scene_id: 'scene-rag-intro',
      scene_revision_hash: H,
      position: 1,
      payload: { action_type: 'widget', widget_type: 'concept_demo' as const, widget_payload: { steps: ['a', 'b'] } },
      bind_block_id: 'block-concept',
      canonical_source_anchor: { document_version_id: 1, canonical_chunk_id: 2 },
      knowledge_insufficient: false,
      execution_mode: 'offline_rule',
      provider_role: 'none',
      data_scope: 'demo',
    }
    mocks.getCourseSceneDetail.mockResolvedValue({ ...detail, actions: [widgetAction] })
    const wrapper = mount(ScenePlayer, {
      props: { courseId: 7, sceneId: 'scene-rag-intro', scope: 'demo' },
    })
    await flushPromises()
    expect(wrapper.find('[data-testid="widget-concept-demo"]').exists()).toBe(true)
  })
})

describe('ScenePlayer 续播', () => {
  it('resume_available 时从 last_action_position 续播', async () => {
    const detail = sceneDetail({
      resume_available: true,
      last_action_position: 1, // 第一个 Action（position 1）已完成 → 续播到第二个
      actions: [
        {
          schema_version: 'action.v1',
          action_id: 'act-1',
          action_type: 'speech',
          scene_id: 'scene-rag-intro',
          scene_revision_hash: H,
          position: 1,
          payload: { action_type: 'speech', text: '第一段' },
          bind_block_id: 'block-concept',
          canonical_source_anchor: { document_version_id: 1, canonical_chunk_id: 2 },
          knowledge_insufficient: false,
          execution_mode: 'offline_rule',
          provider_role: 'none',
          data_scope: 'demo',
        },
        {
          schema_version: 'action.v1',
          action_id: 'act-2',
          action_type: 'speech',
          scene_id: 'scene-rag-intro',
          scene_revision_hash: H,
          position: 2,
          payload: { action_type: 'speech', text: '第二段' },
          bind_block_id: 'block-concept',
          canonical_source_anchor: { document_version_id: 1, canonical_chunk_id: 2 },
          knowledge_insufficient: false,
          execution_mode: 'offline_rule',
          provider_role: 'none',
          data_scope: 'demo',
        },
      ],
    })
    mocks.getCourseSceneDetail.mockResolvedValue(detail)
    const wrapper = mount(ScenePlayer, {
      props: { courseId: 7, sceneId: 'scene-rag-intro', scope: 'demo' },
    })
    await flushPromises()
    // 进度 position=1 → 续播到第二个 Action
    expect(wrapper.find('[data-testid="scene-player-speech"]').text()).toContain('第二段')
  })

  it('终态后重新播放创建更高 generation，避免被服务端当作旧响应拒绝', async () => {
    mocks.getCourseSceneDetail.mockResolvedValue(sceneDetail({ resume_generation: 3 }))
    const userStore = useUserStore()
    userStore.setLoginState('opaque-token', { id: 42, username: 'learner', role: 'user' })
    const wrapper = mount(ScenePlayer, {
      props: { courseId: 7, sceneId: 'scene-rag-intro', scope: 'demo' },
    })
    await flushPromises()
    await wrapper.find('[data-testid="scene-player-next"]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-testid="scene-player-completed"] button').trigger('click')
    await flushPromises()

    expect(mocks.saveSceneProgress).toHaveBeenLastCalledWith(
      expect.anything(),
      expect.objectContaining({ status: 'PLAYING', generation: 4 }),
    )
  })
})

describe('ScenePlayer persisted action positions', () => {
  it('resumes from the first action after a non-contiguous persisted position', async () => {
    const detail = sceneDetail({
      resume_available: true,
      last_action_position: 7,
    })
    const first = { ...detail.actions[0], action_id: 'act-1', position: 7,
      payload: { action_type: 'speech' as const, text: 'first' } }
    const second = { ...detail.actions[0], action_id: 'act-2', position: 9,
      payload: { action_type: 'speech' as const, text: 'second' } }
    detail.actions = [first, second]
    detail.scene.actions = [
      { action_id: 'act-1', position: 7, content_hash: H },
      { action_id: 'act-2', position: 9, content_hash: H },
    ]
    mocks.getCourseSceneDetail.mockResolvedValue(detail)

    const wrapper = mount(ScenePlayer, {
      props: { courseId: 7, sceneId: 'scene-rag-intro', scope: 'demo' },
    })
    await flushPromises()

    expect(wrapper.find('[data-testid="scene-player-speech"]').text()).toContain('second')
  })
})
