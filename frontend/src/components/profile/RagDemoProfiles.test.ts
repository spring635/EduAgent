import { flushPromises, shallowMount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import RagDemoProfiles from './RagDemoProfiles.vue'

const mocks = vi.hoisted(() => ({ getRagDemoProfiles: vi.fn(), push: vi.fn() }))
vi.mock('vue-router', () => ({ useRouter: () => ({ push: mocks.push }) }))
vi.mock('@/api/profile', () => ({ profileApi: { getRagDemoProfiles: mocks.getRagDemoProfiles } }))

const catalog = {
  enabled: true, seed_family: 'eduagent-rag-profiles', seed_version: 'phase4-rag-v3',
  profiles: [{ seed_key: 'beginner', profile_name: '零基础学生', domain: 'RAG',
    learning_goal: '理解 RAG 问答', background: '无编程基础', weak_points: ['检索概念'],
    learning_preference: {}, recommended_difficulty: 'beginner', personalized_outline: [],
    resource_difficulty: '入门', practice_task: { deliverable: '配置知识库问答' },
    assessment_method: '概念测验', learning_path_advice: '先理解再实践', available: true,
    profile_source: 'seed', content_source: 'seed', seed_version: 'phase4-rag-v3',
    public_demo_course_id: 12 }],
}

describe('RagDemoProfiles', () => {
  beforeEach(() => mocks.getRagDemoProfiles.mockResolvedValue(catalog))

  it('renders only the safe catalog comparison fields', async () => {
    const wrapper = shallowMount(RagDemoProfiles, { props: { mode: 'comparison' } })
    await flushPromises()
    expect(wrapper.text()).toContain('零基础学生')
    expect(wrapper.text()).toContain('配置知识库问答')
    expect(wrapper.text()).not.toContain('username')
  })

  it('marks the course as Seed and opens only the public demo course', async () => {
    const wrapper = shallowMount(RagDemoProfiles, { props: { mode: 'seed' } })
    await flushPromises()
    expect(wrapper.text()).toContain('Seed 固定演示课程')
    expect(wrapper.text()).toContain('phase4-rag-v3')
    expect(wrapper.text()).not.toContain('实时模型生成')
    await wrapper.get('button').trigger('click')
    expect(mocks.push).toHaveBeenCalledWith('/courses/12')
  })
})
