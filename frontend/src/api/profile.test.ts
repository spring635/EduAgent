import { beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({ get: vi.fn() }))

vi.mock('./request', () => ({
  api: {
    get: mocks.get,
    post: vi.fn(),
  },
}))
vi.mock('./mock-switch', () => ({ isMockEnabled: () => false }))
vi.mock('./mock-adapter/profile.mock-adapter', () => ({ profileMockAdapter: {} }))

import { getMyProfile } from './profile'

describe('getMyProfile public field mapping', () => {
  beforeEach(() => {
    mocks.get.mockReset()
  })

  it('preserves real profile facts and does not relabel skills as preferences', async () => {
    mocks.get.mockResolvedValue({
      profile_id: 7,
      education_level: '本科',
      major: '后端开发',
      grade: '',
      skill_tags: ['Python', 'FastAPI'],
      project_experience: '有项目经验',
      learning_goal: '掌握 RAG 工程开发',
      target_level: '独立交付项目',
      learning_preference: { method: ['项目实践优先'], style: '图文讲解' },
      weekly_time: '每周 8 小时',
      current_level: '有基础',
      ability_scores: { 'Python 后端开发': 82 },
      weak_points: ['检索效果评估'],
      strong_points: ['Python 后端开发'],
      recommended_difficulty: '中级到进阶',
      profile_source: 'questionnaire',
      last_diagnosis_at: '2026-08-10T08:00:00Z',
      updated_at: '2026-08-10T08:00:00Z',
    })

    const profile = await getMyProfile()

    expect(profile.goal_summary).toBe('掌握 RAG 工程开发')
    expect(profile.ability_profile.strong_points).toEqual(['Python 后端开发'])
    expect(profile.preference_tags.map((tag) => tag.label)).toEqual(['项目实践优先', '图文讲解'])
    expect(profile.preference_tags.map((tag) => tag.label)).not.toContain('Python')
    expect(profile.basic_profile).toMatchObject({
      education_level: '本科',
      major: '后端开发',
      learning_preference: ['项目实践优先', '图文讲解'],
      profile_source: 'questionnaire',
    })
  })

  it('drops non-numeric ability_scores entries (seed contract meta, nulls, string levels)', async () => {
    mocks.get.mockResolvedValue({
      profile_id: 6,
      education_level: 'demo',
      major: '熟悉 Python、FastAPI',
      grade: 'demo',
      skill_tags: ['RAG'],
      project_experience: 'demo',
      learning_goal: '实现可测试的 RAG 问答 API',
      target_level: '通过三类 API 测试',
      learning_preference: { style: 'code_first' },
      weekly_time: 'demo',
      current_level: 'intermediate',
      // 真实 seed 画像返回的形状：元数据键 + null 评分 + 字符串档位
      ability_scores: {
        contract_version: 'phase4.rag.v1',
        concept_understanding: null,
        implementation_configuration: null,
        _profile_meta: { seed_key: 'x' },
        python: 'intermediate',
      },
      weak_points: ['检索质量评估'],
      strong_points: ['从接口契约进入实现'],
      recommended_difficulty: 'intermediate',
      profile_source: 'seed',
      last_diagnosis_at: '',
      updated_at: '2026-08-17T05:23:43',
    })

    const profile = await getMyProfile()

    // 元数据键、null、字符串档位都不是数值评分，必须全部过滤，避免页面算出 NaN
    expect(profile.ability_profile.ability_scores).toEqual([])
  })

  it('localizes known english dimension keys and clamps numeric scores', async () => {
    mocks.get.mockResolvedValue({
      profile_id: 8,
      education_level: '',
      major: '',
      grade: '',
      skill_tags: [],
      project_experience: '',
      learning_goal: '',
      target_level: '',
      learning_preference: [],
      weekly_time: '',
      current_level: '',
      ability_scores: {
        concept_understanding: 82,
        troubleshooting: 120,
        effect_evaluation: -5,
      },
      weak_points: [],
      strong_points: [],
      recommended_difficulty: '',
      profile_source: 'feedback_loop',
      last_diagnosis_at: '',
      updated_at: '2026-08-20T00:00:00',
    })

    const profile = await getMyProfile()

    expect(profile.ability_profile.ability_scores).toEqual([
      { dimension: '概念理解', score: 82 },
      { dimension: '排障定位', score: 100 },
      { dimension: '效果评估', score: 0 },
    ])
  })
})
