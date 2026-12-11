import { describe, expect, it } from 'vitest'
import { adminRoutes } from './adminRoutes'

describe('admin route namespace', () => {
  it('keeps the canonical admin routes inside the single /admin namespace', () => {
    const root = adminRoutes.find((route) => route.path === '/admin')
    const children = root?.children || []
    const paths = children.map((route) => String(route.path))

    expect(paths).toEqual(expect.arrayContaining([
      'dashboard',
      'generation-tasks',
      'generation-tasks/:taskId',
      'agents',
      'agent-runs',
      'agent-runs/:runId',
      'audit-logs',
      'audit-logs/:eventId',
      'courses',
      'courses/:courseId',
      'resources',
      'knowledge-bases',
      'knowledge-bases/:knowledgeBaseId',
      'users',
      'users/:userId',
      'roles',
      'system-settings',
      'operations',
    ]))
  })

  it('allows a signed-in non-admin to see the forbidden page without making it an admin route', () => {
    const forbidden = adminRoutes.find((route) => route.path === '/admin/forbidden')

    expect(forbidden?.meta).toMatchObject({ requiresAuth: true })
    expect(forbidden?.meta?.role).toBeUndefined()
  })
})
