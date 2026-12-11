import { flushPromises, shallowMount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'
import Questionnaire from './Questionnaire.vue'

const mocks = vi.hoisted(() => ({ getQuestionnaire: vi.fn(), push: vi.fn() }))
vi.mock('vue-router', () => ({
  useRoute: () => ({ fullPath: '/questionnaire' }),
  useRouter: () => ({ push: mocks.push }),
}))
vi.mock('@/api/profile', () => ({ profileApi: { getQuestionnaire: mocks.getQuestionnaire } }))
vi.mock('@/stores/user', () => ({ useUserStore: () => ({ ensureValidSession: () => true }) }))
vi.mock('@/stores/profile', () => ({ useProfileStore: () => ({ submitQuestionnaireAndRefresh: vi.fn() }) }))

describe('Questionnaire API states', () => {
  it('renders the explicit unconfigured state returned by the questionnaire API', async () => {
    mocks.getQuestionnaire.mockResolvedValue({ version: 'v1', questions: [] })
    const wrapper = shallowMount(Questionnaire, {
      global: {
        directives: { loading: () => undefined },
        stubs: {
          PageContainer: { template: '<main><slot /></main>' },
          PageHeader: { template: '<header />' },
          ContentCard: { template: '<section><slot /></section>' },
          EmptyState: { props: ['title', 'description'], template: '<div>{{ title }}{{ description }}<slot name="action" /></div>' },
          ActionButton: { template: '<button><slot /></button>' },
          'el-progress': { template: '<div />' },
        },
      },
    })
    await flushPromises()

    expect(mocks.getQuestionnaire).toHaveBeenCalledTimes(1)
    expect(wrapper.text()).toContain('问卷暂未配置')
  })
})
