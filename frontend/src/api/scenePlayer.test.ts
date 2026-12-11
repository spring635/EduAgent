import { describe, expect, it } from 'vitest'

import {
  ACTION_TYPES,
  SceneContractError,
  decodeSceneDetail,
  decodeSceneSummary,
  decodeTypedScene,
  decodeTypedSceneAction,
  isActionType,
  isKnowledgeActionPlayable,
} from './scenePlayer'

const H = 'a'.repeat(64)

function scene(overrides: Record<string, unknown> = {}) {
  return {
    schema_version: 'scene.v1',
    scene_id: 'scene-rag-intro',
    course_id: 7,
    position: 1,
    title: 'RAG 简介',
    scene_type: 'lecture',
    chapter_key: null,
    learning_objectives: ['理解 RAG'],
    knowledge_point_key: null,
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
    legacy_from: null,
    created_at: null,
    updated_at: null,
    ...overrides,
  }
}

function action(overrides: Record<string, unknown> = {}) {
  return {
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
    content_hash: H,
    operator: 'system',
    created_at: null,
    ...overrides,
  }
}

describe('ACTION_TYPES 白名单', () => {
  it('冻结集合包含全部 8 种类型', () => {
    expect(ACTION_TYPES).toEqual([
      'speech', 'highlight', 'step', 'ask', 'check', 'branch', 'whiteboard', 'widget',
    ])
  })

  it('guard 拒绝未知类型', () => {
    expect(isActionType('speech')).toBe(true)
    expect(isActionType('execute_arbitrary_code')).toBe(false)
    expect(isActionType('')).toBe(false)
    expect(isActionType(null)).toBe(false)
  })
})

describe('decodeTypedScene', () => {
  it('合法 Scene 解码成功', () => {
    const decoded = decodeTypedScene(scene())
    expect(decoded.scene_id).toBe('scene-rag-intro')
    expect(decoded.blocks[0].role).toBe('primary')
    expect(decoded.content_revision_hash).toBe(H)
  })

  it('未知 schema_version 拒绝', () => {
    expect(() => decodeTypedScene(scene({ schema_version: 'scene.v2' }))).toThrow(SceneContractError)
  })

  it('空 blocks 拒绝', () => {
    expect(() => decodeTypedScene(scene({ blocks: [] }))).toThrow(SceneContractError)
  })

  it('未知字段拒绝（等价 extra=forbid）', () => {
    expect(() => decodeTypedScene(scene({ smuggled_field: 1 }))).toThrow(SceneContractError)
  })

  it('block_id 格式约束', () => {
    expect(() => decodeTypedScene(scene({ blocks: [{ block_id: 'BAD ID', revision_hash: H, role: 'primary' }] }))).toThrow(SceneContractError)
  })
})

describe('decodeTypedSceneAction', () => {
  it('合法 speech Action 解码成功', () => {
    const decoded = decodeTypedSceneAction(action())
    expect(decoded.action_type).toBe('speech')
    expect(decoded.payload.action_type === 'speech' && decoded.payload.text).toContain('RAG')
  })

  it('未知 action_type 拒绝（白名单）', () => {
    expect(() => decodeTypedSceneAction(action({ action_type: 'hack', payload: { action_type: 'hack' } }))).toThrow(SceneContractError)
  })

  it('widget 类型枚举校验', () => {
    expect(() => decodeTypedSceneAction(action({
      action_type: 'widget',
      payload: { action_type: 'widget', widget_type: 'not_a_widget' },
    }))).toThrow(SceneContractError)
  })

  it('revision_hash 必须是 SHA-256', () => {
    expect(() => decodeTypedSceneAction(action({ scene_revision_hash: 'short' }))).toThrow(SceneContractError)
  })

  it('未知字段拒绝', () => {
    expect(() => decodeTypedSceneAction(action({ invented: true }))).toThrow(SceneContractError)
  })
})

describe('isKnowledgeActionPlayable', () => {
  it('有 anchor 可播放', () => {
    expect(isKnowledgeActionPlayable(decodeTypedSceneAction(action()))).toBe(true)
  })

  it('knowledge_insufficient=true 可播放（显式知识不足）', () => {
    const decoded = decodeTypedSceneAction(action({
      canonical_source_anchor: null,
      knowledge_insufficient: true,
    }))
    expect(isKnowledgeActionPlayable(decoded)).toBe(true)
  })

  it('无 anchor 且未标知识不足 → 不可播放', () => {
    const decoded = decodeTypedSceneAction(action({
      canonical_source_anchor: null,
      knowledge_insufficient: false,
    }))
    expect(isKnowledgeActionPlayable(decoded)).toBe(false)
  })

  it('未知类型不可播放', () => {
    expect(isKnowledgeActionPlayable({ ...decodeTypedSceneAction(action()), action_type: 'hack' as never })).toBe(false)
  })
})

describe('decodeSceneSummary / decodeSceneDetail', () => {
  it('summary 解码成功', () => {
    const decoded = decodeSceneSummary({
      scene_id: 'scene-rag-intro',
      course_id: 7,
      position: 1,
      title: 'RAG 简介',
      scene_type: 'lecture',
      data_scope: 'demo',
      execution_mode: 'offline_rule',
      provider_role: 'none',
      legacy: false,
      publishable: false,
      blockers: ['offline_rule cannot be published'],
    })
    expect(decoded.publishable).toBe(false)
    expect(decoded.blockers.length).toBe(1)
  })

  it('detail 解码成功（含 actions 与续播状态）', () => {
    const decoded = decodeSceneDetail({
      scene: scene(),
      actions: [action()],
      blockers: [],
      resume_available: true,
      resume_status: 'PLAYING',
      last_action_position: 1,
      resume_generation: 2,
    })
    expect(decoded.actions.length).toBe(1)
    expect(decoded.resume_available).toBe(true)
    expect(decoded.resume_generation).toBe(2)
  })

  it('detail 未知字段拒绝', () => {
    expect(() => decodeSceneDetail({
      scene: scene(),
      actions: [],
      blockers: [],
      resume_available: false,
      resume_status: null,
      last_action_position: 0,
      resume_generation: 0,
      extra: 1,
    })).toThrow(SceneContractError)
  })
})
