import { beforeEach, describe, expect, it, vi } from 'vitest'

const { post } = vi.hoisted(() => ({ post: vi.fn() }))

vi.mock('./request', () => ({
  api: { post },
}))

import { recordSceneEvent } from './scenePlayer'

const H = 'a'.repeat(64)

describe('recordSceneEvent', () => {
  beforeEach(() => {
    post.mockReset()
  })

  it('accepts the server event receipt instead of requiring a nonexistent recorded flag', async () => {
    post.mockResolvedValue({ data: { event_id: 41, event_type: 'scene_started' } })

    await expect(recordSceneEvent(
      { courseId: 7, scope: 'demo' },
      {
        schema_version: 'scene.event.v1',
        user_id: 3,
        course_id: 7,
        scene_id: 'scene-rag-intro',
        event_type: 'scene_started',
        idempotency_key: 'start-1',
        scene_revision_hash: H,
        execution_mode: 'offline_rule',
        provider_role: 'none',
        data_scope: 'demo',
      },
    )).resolves.toEqual({ recorded: true })

    expect(post).toHaveBeenCalledWith(
      '/courses/7/scenes/scene-rag-intro/events',
      expect.objectContaining({ event_type: 'scene_started' }),
      { params: { scope: 'demo' } },
    )
  })
})
