import { flushPromises, shallowMount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { AdminUserDetail } from '@/api/admin/types'
import UserDetail from './UserDetail.vue'

const route = { params: { userId: '7' } }
const mocks = vi.hoisted(() => ({
  getUser: vi.fn(),
  updateUser: vi.fn(),
  push: vi.fn(),
}))

vi.mock('vue-router', () => ({
  useRoute: () => route,
  useRouter: () => ({ push: mocks.push }),
}))

vi.mock('@/api/admin', () => ({
  getAdminUser: mocks.getUser,
  updateAdminUser: mocks.updateUser,
}))

vi.mock('element-plus', () => ({
  ElMessage: { success: vi.fn(), error: vi.fn(), warning: vi.fn() },
  ElMessageBox: { confirm: vi.fn().mockResolvedValue('confirm') },
}))

const buttonStub = {
  props: ['disabled', 'loading'],
  emits: ['click'],
  template: '<button :disabled="disabled" @click="$emit(\'click\')"><slot /></button>',
}

const commonStubs = {
  AdminPageHeader: { template: '<header><slot name="actions" /></header>' },
  AdminStatePanel: true,
  AdminStatusTag: true,
  ElAlert: true,
  ElButton: buttonStub,
  ElSelect: { template: '<select><slot /></select>' },
  ElOption: { template: '<option></option>' },
}

function user(updatedAt: string | null = '2026-07-27T10:00:00+08:00'): AdminUserDetail {
  return {
    user_id: 7,
    username: 'learner',
    nickname: 'Learner',
    role: 'user',
    status: 'active',
    email_masked: 'l***@example.com',
    phone_masked: '138****0000',
    updated_at: updatedAt,
  }
}

function mountDetail() {
  return shallowMount(UserDetail, { global: { stubs: commonStubs } })
}

describe('UserDetail Stage 12B controlled operations', () => {
  beforeEach(() => {
    route.params.userId = '7'
    vi.clearAllMocks()
    mocks.getUser.mockResolvedValue(user())
    mocks.updateUser.mockResolvedValue({ ...user(), status: 'disabled' })
  })

  it('loads and renders the masked user detail with a management panel', async () => {
    const wrapper = mountDetail()
    await flushPromises()

    expect(mocks.getUser).toHaveBeenCalledWith('7', expect.any(Object))
    expect(wrapper.text()).toContain('learner')
    // Stage 12B 受控操作：提供状态/角色修改控件与确认按钮
    expect(wrapper.text()).toContain('确认受控修改')
    expect(wrapper.findComponent({ name: 'ElAlert' }).exists()).toBe(true)
  })

  it('keeps the submit button disabled until a change is selected', async () => {
    const wrapper = mountDetail()
    await flushPromises()

    const submit = wrapper.findAll('button').find((b) => b.text().includes('确认受控修改'))
    expect(submit).toBeDefined()
    // 未做任何修改时 patch 为空，按钮禁用（受控写操作不盲目提交）
    expect(submit!.attributes('disabled')).toBeDefined()
  })

  it('navigates back to the user list', async () => {
    const wrapper = mountDetail()
    await flushPromises()

    const back = wrapper.findAll('button').find((b) => b.text().includes('返回用户'))
    await back!.trigger('click')
    expect(mocks.push).toHaveBeenCalledWith('/admin/users')
  })
})
