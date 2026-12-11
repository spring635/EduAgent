import type { RouteLocationNormalizedLoaded, Router } from 'vue-router'

export function redirectToLoginWithCurrentRoute(
  router: Router,
  route: RouteLocationNormalizedLoaded,
) {
  return router.push({
    name: 'Login',
    query: { redirect: route.fullPath },
  })
}
