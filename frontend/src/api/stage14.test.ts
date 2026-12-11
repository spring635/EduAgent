import { beforeEach, describe, expect, it, vi } from 'vitest'

const { get, post, clientGet } = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  clientGet: vi.fn(),
}))

vi.mock('./request', () => ({
  api: { get, post },
  apiClient: { get: clientGet },
}))

import {
  downloadStage14Artifact,
  getPblTemplates,
  normalizeArtifactDownloadUrl,
  requestCourseExport,
  recordTtsConsent,
  generateSceneSpeechAudio,
  startPblSession,
  submitPblSubmission,
} from './stage14'

describe('Stage 14 user API client', () => {
  beforeEach(() => {
    get.mockReset()
    post.mockReset()
    clientGet.mockReset()
  })

  it('keeps export scope explicit and uses no request until the caller invokes it', async () => {
    post.mockResolvedValue({ artifact_uuid: 'a'.repeat(32) })

    await requestCourseExport(7, 'pptx', 'demo')

    expect(post).toHaveBeenCalledWith(
      '/courses/7/exports/pptx',
      undefined,
      { params: { scope: 'demo' } },
    )
  })

  it('uses course-scoped template and PBL endpoints', async () => {
    get.mockResolvedValue({ course_id: 7, items: [] })
    post.mockResolvedValue({ session_uuid: 'session-1' })

    await getPblTemplates(7)
    await startPblSession(12)
    await submitPblSubmission('session-1', 'm1-t1', {
      flow: 'retrieve then answer',
      components: ['retriever', 'generator'],
    })

    expect(get).toHaveBeenCalledWith('/pbl/templates/7')
    expect(post).toHaveBeenNthCalledWith(1, '/pbl/sessions', { template_id: 12 })
    expect(post).toHaveBeenNthCalledWith(2, '/pbl/sessions/session-1/submissions', {
      microtask_key: 'm1-t1',
      payload: { flow: 'retrieve then answer', components: ['retriever', 'generator'] },
    })
  })

  it('downloads through the authenticated API client and refuses an arbitrary URL', async () => {
    const blob = new Blob(['safe artifact'])
    clientGet.mockResolvedValue({
      data: blob,
      headers: { 'content-disposition': 'attachment; filename="course.pptx"' },
    })

    await expect(downloadStage14Artifact('/api/v1/courses/exports/' + 'a'.repeat(32)))
      .resolves.toEqual({ blob, filename: 'course.pptx' })
    expect(clientGet).toHaveBeenCalledWith('/courses/exports/' + 'a'.repeat(32), {
      responseType: 'blob',
    })
    expect(() => normalizeArtifactDownloadUrl('https://invalid.example/file')).toThrow(
      '未接受的导出下载地址',
    )
  })

  it('keeps local TTS explicit: consent and one-scene generation are separate user actions', async () => {
    post.mockResolvedValueOnce({ consent_granted: true, consent_version: 'tts.consent.v1' })
    post.mockResolvedValueOnce([])

    await recordTtsConsent(true)
    await generateSceneSpeechAudio(7, 'scene-rag-intro', 'formal')

    expect(post).toHaveBeenNthCalledWith(1, '/tts/consent', { granted: true })
    expect(post).toHaveBeenNthCalledWith(
      2,
      '/courses/7/scenes/scene-rag-intro/speech-audio',
      undefined,
      { params: { scope: 'formal' } },
    )
  })
})
