import { shallowMount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'
import Register from './Register.vue'

vi.mock('vue-router', () => ({ useRouter: () => ({ push: vi.fn() }) }))

describe('Register product identity', () => {
  it('keeps registration public and never embeds demo credentials', () => {
    const wrapper = shallowMount(Register)

    expect(wrapper.text()).toContain('注册')
    expect(wrapper.text()).not.toMatch(/demo.*password/i)
  })
})
