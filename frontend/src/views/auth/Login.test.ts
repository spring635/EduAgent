import { createPinia, setActivePinia } from 'pinia'
import { shallowMount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import Login from './Login.vue'

const mocks = vi.hoisted(() => ({
  login: vi.fn(),
  push: vi.fn(),
  replace: vi.fn(),
  setLoginState: vi.fn(),
  messageError: vi.fn(),
}))

vi.mock('vue-router', () => ({
  useRoute: () => ({ path: '/login', query: { redirect: '/generation/0' } }),
  useRouter: () => ({ push: mocks.push, replace: mocks.replace }),
}))
vi.mock('@/api/auth', () => ({ authApi: { login: mocks.login } }))
vi.mock('@/stores/user', () => ({
  useUserStore: () => ({ setLoginState: mocks.setLoginState }),
}))
vi.mock('element-plus', () => ({
  ElMessage: { error: mocks.messageError },
}))

describe('Login product identity', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    mocks.login.mockReset()
    mocks.push.mockReset()
    mocks.replace.mockReset()
    mocks.setLoginState.mockReset()
    mocks.messageError.mockReset()
  })

  it('uses EduAgent and never embeds demo credentials', () => {
    const text = shallowMount(Login).text()
    expect(text).toContain('EduAgent')
    expect(text).not.toContain('智学工坊')
    expect(text).not.toMatch(/demo.*password/i)
  })

  it('routes learners who still need a profile to the onboarding questionnaire', async () => {
    mocks.login.mockResolvedValue({
      access_token: 'token',
      token_type: 'Bearer',
      expires_in: 3600,
      user: { id: 7, username: 'learner', role: 'user' },
      is_first_login: true,
      need_profile_questionnaire: true,
    })
    const wrapper = shallowMount(Login)

    const viewModel = wrapper.vm as unknown as {
      form: { account: string; password: string }
      handleLogin: () => Promise<void>
    }
    viewModel.form.account = 'learner'
    viewModel.form.password = 'secret'
    await viewModel.handleLogin()

    expect(mocks.replace).toHaveBeenCalledWith({
      path: '/questionnaire',
      query: { redirect: '/generation/0' },
    })
  })

  it('shows a clear Chinese message when the account or password is invalid', async () => {
    mocks.login.mockRejectedValue(new Error('invalid account or password'))
    const wrapper = shallowMount(Login)

    const viewModel = wrapper.vm as unknown as {
      form: { account: string; password: string }
      handleLogin: () => Promise<void>
    }
    viewModel.form.account = 'demo_student'
    viewModel.form.password = 'wrong-password'
    await viewModel.handleLogin()

    expect(mocks.messageError).toHaveBeenCalledWith('账号或密码有误，请重新输入')
  })
})
