import { flushPromises, shallowMount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'
import LearningRecords from './LearningRecords.vue'

const mocks = vi.hoisted(() => ({ getRecords: vi.fn(), push: vi.fn() }))
vi.mock('vue-router', () => ({
  useRoute: () => ({ fullPath: '/learning-records' }),
  useRouter: () => ({ push: mocks.push }),
}))
vi.mock('@/stores/user', () => ({ useUserStore: () => ({ isLoggedIn: true, ensureValidSession: () => true }) }))
vi.mock('@/api/learning', () => ({ learningApi: { getLearningRecords: mocks.getRecords } }))

describe('LearningRecords verified data states', () => {
  it('renders returned records and keeps absent scores unmeasured', async () => {
    const now = new Date().toISOString()
    mocks.getRecords.mockResolvedValue({ items: [{
      id: 1, courseId: 7, courseTitle: 'RAG 实践', domain: 'RAG', learningTime: 35,
      completionStatus: 'in_progress', completionStatusLabel: '学习中', testScore: null,
      testCorrectRate: null, practiceStatus: 'not_started', practiceStatusLabel: '未开始',
      weakPoints: [], feedback: null, systemSuggestion: '', createdAt: now, updatedAt: now,
    }], page: 1, page_size: 100, total: 1 })
    const wrapper = shallowMount(LearningRecords, {
      global: {
        directives: { loading: () => undefined },
        stubs: {
          ContentCard: { template: '<div><slot /></div>' },
          StatCard: { props: ['label', 'value'], template: '<div>{{ label }}:{{ value }}</div>' },
          ActionButton: { template: '<button @click="$emit(\'click\')"><slot /></button>' },
        },
      },
    })
    await flushPromises()
    expect(wrapper.text()).toContain('RAG 实践')
    expect(wrapper.text()).not.toContain('得分')
    expect(wrapper.text()).not.toContain('128h')
    await wrapper.get('[data-testid="record-link-1"]').trigger('click')
    expect(mocks.push).toHaveBeenCalledWith('/courses/7')
  })
})
