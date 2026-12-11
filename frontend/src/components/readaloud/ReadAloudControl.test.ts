import { flushPromises, shallowMount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiRequestError } from '@/api/request'

const mocks = vi.hoisted(() => ({
  setTtsConsent: vi.fn(),
  synthesizeReadAloud: vi.fn(),
  downloadStage14Artifact: vi.fn(),
  confirm: vi.fn(),
}))

vi.mock('@/api/tts', () => ({
  setTtsConsent: mocks.setTtsConsent,
  synthesizeReadAloud: mocks.synthesizeReadAloud,
}))
vi.mock('@/api/stage14', () => ({ downloadStage14Artifact: mocks.downloadStage14Artifact }))
vi.mock('element-plus', () => ({ ElMessageBox: { confirm: mocks.confirm } }))

import ReadAloudControl from './ReadAloudControl.vue'

const createObjectURL = vi.fn(() => 'blob:read-aloud-audio')
const revokeObjectURL = vi.fn()
const originalCreateObjectURL = URL.createObjectURL
const originalRevokeObjectURL = URL.revokeObjectURL
const originalPlay = HTMLMediaElement.prototype.play
const originalPause = HTMLMediaElement.prototype.pause

function makeTarget(): HTMLElement {
  const el = document.createElement('div')
  el.innerText = '这是课程详情的正文内容,用于朗读验证。'
  document.body.appendChild(el)
  return el
}

function mountControl(target: HTMLElement | null = makeTarget()) {
  return shallowMount(ReadAloudControl, {
    props: { target, context: 'course-detail:7', courseId: 7 },
  })
}

describe('ReadAloudControl', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mocks.confirm.mockResolvedValue('confirm')
    mocks.setTtsConsent.mockResolvedValue({ consent_granted: true, consent_version: 'tts.consent.v1' })
    mocks.synthesizeReadAloud.mockResolvedValue([
      {
        artifact_uuid: 'uuid-1',
        action_id: 'read-aloud:course-detail:7',
        download_url: '/api/v1/courses/exports/uuid-1',
        duration_seconds: 3.2,
        text_hash: 'hash',
        provider: 'mimo',
      },
    ])
    mocks.downloadStage14Artifact.mockResolvedValue({ blob: new Blob(['audio']), filename: 'a.mp3' })
    Object.defineProperty(URL, 'createObjectURL', { configurable: true, value: createObjectURL })
    Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, value: revokeObjectURL })
    HTMLMediaElement.prototype.play = vi.fn(() => Promise.resolve())
    HTMLMediaElement.prototype.pause = vi.fn()
  })

  afterEach(() => {
    Object.defineProperty(URL, 'createObjectURL', { configurable: true, value: originalCreateObjectURL })
    Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, value: originalRevokeObjectURL })
    HTMLMediaElement.prototype.play = originalPlay
    HTMLMediaElement.prototype.pause = originalPause
    document.body.innerHTML = ''
  })

  it('renders an enabled toggle without any request on mount', () => {
    const wrapper = mountControl()
    expect(wrapper.find('[data-testid="read-aloud-toggle"]').text()).toContain('朗读本文')
    expect(mocks.setTtsConsent).not.toHaveBeenCalled()
    expect(mocks.synthesizeReadAloud).not.toHaveBeenCalled()
  })

  it('disables the toggle when no target is provided', () => {
    const wrapper = mountControl(null)
    expect(wrapper.find('[data-testid="read-aloud-toggle"]').attributes('disabled')).toBeDefined()
  })

  it('asks consent once, then synthesizes with context and plays', async () => {
    const wrapper = mountControl()
    await wrapper.find('[data-testid="read-aloud-toggle"]').trigger('click')
    await flushPromises()

    expect(mocks.confirm).toHaveBeenCalledTimes(1)
    expect(mocks.setTtsConsent).toHaveBeenCalledWith(true)
    expect(mocks.synthesizeReadAloud).toHaveBeenCalledWith(
      '这是课程详情的正文内容,用于朗读验证。',
      'course-detail:7',
      7,
    )
    expect(mocks.downloadStage14Artifact).toHaveBeenCalledWith('/api/v1/courses/exports/uuid-1')
    expect(HTMLMediaElement.prototype.play).toHaveBeenCalled()
    expect(wrapper.find('[data-testid="read-aloud-toggle"]').text()).toContain('停止朗读')

    // 第二次点击不再询问同意,而是停止。
    await wrapper.find('[data-testid="read-aloud-toggle"]').trigger('click')
    expect(HTMLMediaElement.prototype.pause).toHaveBeenCalled()
    expect(mocks.confirm).toHaveBeenCalledTimes(1)
  })

  it('does not record consent or synthesize when the user cancels the dialog', async () => {
    mocks.confirm.mockRejectedValueOnce('cancel')
    const wrapper = mountControl()
    await wrapper.find('[data-testid="read-aloud-toggle"]').trigger('click')
    await flushPromises()

    expect(mocks.setTtsConsent).not.toHaveBeenCalled()
    expect(mocks.synthesizeReadAloud).not.toHaveBeenCalled()
  })

  it('surfaces consent API failure without synthesis', async () => {
    mocks.setTtsConsent.mockRejectedValueOnce(new ApiRequestError('network down', { status: 0 }))
    const wrapper = mountControl()
    await wrapper.find('[data-testid="read-aloud-toggle"]').trigger('click')
    await flushPromises()

    expect(mocks.synthesizeReadAloud).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="read-aloud-status"]').text()).toContain('记录语音同意失败')
  })

  it('maps feature_disabled consent failure to an honest message', async () => {
    mocks.setTtsConsent.mockRejectedValueOnce(
      new ApiRequestError('feature_disabled: tts_enabled=false', { status: 400 }),
    )
    const wrapper = mountControl()
    await wrapper.find('[data-testid="read-aloud-toggle"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-testid="read-aloud-status"]').text()).toContain('feature_disabled')
  })

  it('shows a readable error when synthesis exceeds the character budget', async () => {
    mocks.synthesizeReadAloud.mockRejectedValueOnce(
      new ApiRequestError('tts character budget exceeded for request', { status: 400 }),
    )
    const wrapper = mountControl()
    await wrapper.find('[data-testid="read-aloud-toggle"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-testid="read-aloud-status"]').text()).toContain('长度限制')
  })

  it('shows an error when the page has no speakable text', async () => {
    const empty = document.createElement('div')
    empty.innerText = '   '
    const wrapper = mountControl(empty)
    await wrapper.find('[data-testid="read-aloud-toggle"]').trigger('click')
    await flushPromises()

    expect(mocks.synthesizeReadAloud).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="read-aloud-status"]').text()).toContain('没有可朗读')
  })
})
