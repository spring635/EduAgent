import { shallowMount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const routerPush = vi.fn()
const routeState = vi.hoisted(() => ({
  params: { courseId: '7', sceneId: 'scene-from-server' },
  query: { scope: 'formal' } as { scope?: string },
}))

vi.mock('vue-router', async (importOriginal) => ({
  ...(await importOriginal<typeof import('vue-router')>()),
  useRoute: () => routeState,
  useRouter: () => ({ push: routerPush }),
}))

import ScenePlay from './ScenePlay.vue'

describe('ScenePlay scope routing', () => {
  beforeEach(() => {
    routeState.params = { courseId: '7', sceneId: 'scene-from-server' }
    routeState.query = { scope: 'formal' }
    routerPush.mockClear()
  })

  it('passes an explicit formal scope through to the server-gated player', () => {
    const wrapper = shallowMount(ScenePlay)
    const player = wrapper.findComponent({ name: 'ScenePlayer' })
    const ttsControl = wrapper.findComponent({ name: 'SceneTtsControl' })
    expect(player.props('scope')).toBe('formal')
    expect(player.props('sceneId')).toBe('scene-from-server')
    expect(ttsControl.props()).toMatchObject({
      courseId: 7,
      sceneId: 'scene-from-server',
      scope: 'formal',
    })
  })

  it('fails closed rather than defaulting a direct Scene URL to demo when scope is absent', () => {
    routeState.query = {}
    const wrapper = shallowMount(ScenePlay)

    expect(wrapper.findComponent({ name: 'ScenePlayer' }).exists()).toBe(false)
    expect(wrapper.findComponent({ name: 'SceneTtsControl' }).exists()).toBe(false)
    expect(wrapper.get('[data-testid="scene-play-scope-required"]').text())
      .toContain('明确数据范围')
  })
})
