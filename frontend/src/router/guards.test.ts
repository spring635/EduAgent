import { createMemoryHistory, createRouter } from 'vue-router'
import { beforeEach, describe, expect, it } from 'vitest'
import { setupGuards } from './guards'

function routerForGuard() {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', name: 'UserHome', component: { template: '<div />' } },
      { path: '/login', name: 'Login', component: { template: '<div />' } },
      { path: '/register', name: 'Register', component: { template: '<div />' } },
      {
        path: '/profile',
        name: 'Profile',
        component: { template: '<div />' },
        meta: { requiresAuth: true },
      },
      { path: '/admin/login', name: 'AdminLogin', component: { template: '<div />' } },
      { path: '/admin/forbidden', name: 'AdminForbidden', component: { template: '<div />' } },
      {
        path: '/admin/dashboard',
        name: 'AdminDashboard',
        component: { template: '<div />' },
        meta: { requiresAuth: true, role: 'admin' },
      },
    ],
  })
  setupGuards(router)
  return router
}

describe('student admin route guard', () => {
  beforeEach(() => {
    localStorage.clear()
  })

  it('rejects direct student access with an explicit forbidden page', async () => {
    localStorage.setItem('access_token', 'student-token')
    localStorage.setItem('user_info', JSON.stringify({ role: 'user' }))
    const router = routerForGuard()

    await router.push('/admin/dashboard')
    await router.isReady()

    expect(router.currentRoute.value.name).toBe('AdminForbidden')
  })

  it('sends unauthenticated admin visitors to admin login', async () => {
    const router = routerForGuard()

    await router.push('/admin/dashboard')
    await router.isReady()

    expect(router.currentRoute.value.path).toBe('/admin/login')
    expect(router.currentRoute.value.query.redirect).toBe('/admin/dashboard')
  })

  it('sends unauthenticated user visitors to user login with redirect', async () => {
    const router = routerForGuard()

    await router.push('/profile')
    await router.isReady()

    expect(router.currentRoute.value.path).toBe('/login')
    expect(router.currentRoute.value.query.redirect).toBe('/profile')
  })

  it('keeps authenticated visitors out of the registration page', async () => {
    localStorage.setItem('access_token', 'student-token')
    localStorage.setItem('user_info', JSON.stringify({ role: 'user' }))
    const router = routerForGuard()

    await router.push('/register')
    await router.isReady()

    expect(router.currentRoute.value.path).toBe('/')
  })
})
