import { flushPromises, shallowMount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiRequestError } from '@/api/request'

const mocks = vi.hoisted(() => ({
  recordTtsConsent: vi.fn(),
  generateSceneSpeechAudio: vi.fn(),
  downloadStage14Artifact: vi.fn(),
}))

vi.mock('@/api/stage14', () => mocks)

import SceneTtsControl from './SceneTtsControl.vue'

const createObjectURL = vi.fn(() => 'blob:stage14-audio')
const revokeObjectURL = vi.fn()
const originalCreateObjectURL = URL.createObjectURL
const originalRevokeObjectURL = URL.revokeObjectURL

function mountControl() {
  return shallowMount(SceneTtsControl, {
    props: { courseId: 7, sceneId: 'scene-rag-intro', scope: 'demo' },
  })
}

describe('SceneTtsControl', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    Object.defineProperty(URL, 'createObjectURL', { configurable: true, value: createObjectURL })
    Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, value: revokeObjectURL })
  })

  afterEach(() => {
    Object.defineProperty(URL, 'createObjectURL', { configurable: true, value: originalCreateObjectURL })
    Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, value: originalRevokeObjectURL })
  })

  it('does not send consent, synthesis, or download requests on mount', () => {
    mountControl()
    expect(mocks.recordTtsConsent).not.toHaveBeenCalled()
    expect(mocks.generateSceneSpeechAudio).not.toHaveBeenCalled()
    expect(mocks.downloadStage14Artifact).not.toHaveBeenCalled()
  })

  it('requires explicit consent, then generates one scene artifact and loads it through authenticated blob download', async () => {
    mocks.recordTtsConsent.mockResolvedValue({ consent_granted: true, consent_version: 'tts.consent.v1' })
    mocks.generateSceneSpeechAudio.mockResolvedValue([
      {
        artifact_uuid: 'a'.repeat(32), action_id: 'speech-1',
        download_url: `/api/v1/courses/exports/${'a'.repeat(32)}`,
        duration_seconds: 4.2, text_hash: 'b'.repeat(64), provider: 'mock',
      },
    ])
    const audioBlob = new Blob(['audio'])
    mocks.downloadStage14Artifact.mockResolvedValue({ blob: audioBlob, filename: 'speech.wav' })
    const wrapper = mountControl()

    await wrapper.get('[data-testid="tts-consent-grant"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="tts-generate"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="tts-load-play"]').trigger('click')
    await flushPromises()

    expect(mocks.recordTtsConsent).toHaveBeenCalledWith(true)
    expect(mocks.generateSceneSpeechAudio).toHaveBeenCalledWith(7, 'scene-rag-intro', 'demo')
    expect(mocks.downloadStage14Artifact).toHaveBeenCalledWith(`/api/v1/courses/exports/${'a'.repeat(32)}`)
    expect(wrapper.get('audio').attributes('src')).toBe('blob:stage14-audio')
    expect(wrapper.text()).toContain('mock')
  })

  it('treats a feature-disabled response as unavailable and never fabricates a fallback success', async () => {
    mocks.recordTtsConsent.mockRejectedValue(
      new ApiRequestError('feature_disabled: tts_enabled=false', { status: 400 }),
    )
    const wrapper = mountControl()

    await wrapper.get('[data-testid="tts-consent-grant"]').trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('feature_disabled')
    expect(wrapper.find('[data-testid="tts-generate"]').exists()).toBe(false)
  })

  it('clears the local audio URL only after the server accepts a revocation', async () => {
    mocks.recordTtsConsent
      .mockResolvedValueOnce({ consent_granted: true, consent_version: 'tts.consent.v1' })
      .mockResolvedValueOnce({ consent_granted: false, consent_version: 'tts.consent.v1' })
    mocks.generateSceneSpeechAudio.mockResolvedValue([
      {
        artifact_uuid: 'a'.repeat(32), action_id: 'speech-1',
        download_url: `/api/v1/courses/exports/${'a'.repeat(32)}`,
        duration_seconds: 4.2, text_hash: 'b'.repeat(64), provider: 'mock',
      },
    ])
    mocks.downloadStage14Artifact.mockResolvedValue({ blob: new Blob(['audio']) })
    const wrapper = mountControl()

    await wrapper.get('[data-testid="tts-consent-grant"]').trigger('click')
    await wrapper.get('[data-testid="tts-generate"]').trigger('click')
    await wrapper.get('[data-testid="tts-load-play"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="tts-consent-revoke"]').trigger('click')
    await flushPromises()

    expect(mocks.recordTtsConsent).toHaveBeenLastCalledWith(false)
    expect(revokeObjectURL).toHaveBeenCalledWith('blob:stage14-audio')
    expect(wrapper.find('audio').exists()).toBe(false)
    expect(wrapper.text()).toContain('已撤回')
  })

  it('does not expose a download when the server violates the single Action response contract', async () => {
    mocks.recordTtsConsent.mockResolvedValue({ consent_granted: true, consent_version: 'tts.consent.v1' })
    mocks.generateSceneSpeechAudio.mockResolvedValue([
      { artifact_uuid: 'a'.repeat(32), action_id: 'speech-1', download_url: `/api/v1/courses/exports/${'a'.repeat(32)}`, duration_seconds: 1, text_hash: 'b'.repeat(64), provider: 'mock' },
      { artifact_uuid: 'c'.repeat(32), action_id: 'speech-2', download_url: `/api/v1/courses/exports/${'c'.repeat(32)}`, duration_seconds: 1, text_hash: 'd'.repeat(64), provider: 'mock' },
    ])
    const wrapper = mountControl()

    await wrapper.get('[data-testid="tts-consent-grant"]').trigger('click')
    await wrapper.get('[data-testid="tts-generate"]').trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('单 Action')
    expect(wrapper.find('[data-testid="tts-load-play"]').exists()).toBe(false)
  })
})
