<template>
  <header class="ea-header">
    <div class="ea-header__inner">
      <router-link
        class="ea-header__brand"
        to="/"
        aria-label="EduAgent 首页"
      >
        <EduAgentBrand />
      </router-link>

      <nav
        class="ea-header__nav"
        aria-label="主导航"
      >
        <router-link
          v-for="item in primaryNav"
          :key="item.key"
          :to="item.to"
          class="ea-header__nav-item"
          :class="{ 'ea-header__nav-item--active': isActive(item) }"
          data-testid="primary-nav-item"
          @click="mobileMenuOpen = false"
        >
          {{ item.label }}
        </router-link>
      </nav>

      <div class="ea-header__actions">
        <template v-if="!isLoggedIn">
          <router-link
            class="ea-header__login"
            to="/login"
            data-testid="login-link"
          >
            登录
          </router-link>
          <router-link
            class="ea-header__register"
            to="/register"
            data-testid="register-link"
          >
            注册
          </router-link>
        </template>

        <div
          v-else
          class="ea-header__learner"
        >
          <button
            type="button"
            class="ea-header__learner-button"
            data-testid="learner-menu-button"
            :aria-expanded="profileMenuOpen"
            @click="profileMenuOpen = !profileMenuOpen"
          >
            <span
              class="ea-header__avatar"
              aria-hidden="true"
            >
              <el-icon><UserFilled /></el-icon>
            </span>
            <span>{{ displayName || '学习者' }}</span>
            <el-icon class="ea-header__chevron">
              <ArrowDown />
            </el-icon>
          </button>

          <div
            v-if="profileMenuOpen"
            class="ea-header__profile-menu"
          >
            <router-link
              to="/profile"
              @click="profileMenuOpen = false"
            >
              学习画像
            </router-link>
            <button
              type="button"
              @click="$emit('logout')"
            >
              退出登录
            </button>
          </div>
        </div>

        <button
          type="button"
          class="ea-header__mobile-toggle"
          aria-label="展开导航"
          :aria-expanded="mobileMenuOpen"
          @click="mobileMenuOpen = !mobileMenuOpen"
        >
          <el-icon><component :is="mobileMenuOpen ? Close : Menu" /></el-icon>
        </button>
      </div>
    </div>

    <nav
      v-if="mobileMenuOpen"
      class="ea-header__mobile-nav"
      aria-label="移动端主导航"
    >
      <router-link
        v-for="item in primaryNav"
        :key="item.key"
        :to="item.to"
        :class="{ 'ea-header__mobile-item--active': isActive(item) }"
        class="ea-header__mobile-item"
        @click="mobileMenuOpen = false"
      >
        {{ item.label }}
      </router-link>
    </nav>
  </header>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import type { RouteLocationRaw } from 'vue-router'
import { ArrowDown, Close, Menu, UserFilled } from '@element-plus/icons-vue'
import EduAgentBrand from './EduAgentBrand.vue'
import { useCourseGenerationStore } from '@/stores/courseGeneration'

interface HeaderNavItem {
  key: 'home' | 'popular' | 'generation' | 'courses' | 'learning'
  label: string
  to: RouteLocationRaw
  path: string
  activePrefix?: string
}

const props = defineProps<{
  isLoggedIn: boolean
  displayName: string
  activePath: string
  activeHash: string
}>()

defineEmits<{
  logout: []
}>()

const profileMenuOpen = ref(false)
const mobileMenuOpen = ref(false)

const courseGenStore = useCourseGenerationStore()

const primaryNav = computed<HeaderNavItem[]>(() => {
  const generationTo: RouteLocationRaw = courseGenStore.lastActiveTaskId && courseGenStore.lastActiveTaskId > 0
    ? `/generation/${courseGenStore.lastActiveTaskId}/collaboration`
    : '/generation/0'

  return [
    { key: 'home', label: '首页', to: '/', path: '/' },
    { key: 'popular', label: '热门课程', to: '/hot-courses', path: '/hot-courses' },
    {
      key: 'generation',
      label: '课程生成',
      to: generationTo,
      path: '/generation/0',
      activePrefix: '/generation',
    },
    {
      key: 'courses',
      label: '我的课程',
      to: '/my-courses',
      path: '/my-courses',
      activePrefix: '/courses',
    },
    {
      key: 'learning',
      label: '学习中心',
      to: '/learning-center',
      path: '/learning-center',
      activePrefix: '/learning',
    },
  ]
})

function isActive(item: HeaderNavItem) {
  if (item.key === 'home') {
    return props.activePath === '/' && !props.activeHash
  }
  if (item.key === 'learning' && ['/wrong-book', '/wrong-answers'].includes(props.activePath)) {
    return true
  }
  return props.activePath === item.path || (!!item.activePrefix && props.activePath.startsWith(item.activePrefix))
}

</script>

<style scoped lang="scss">
.ea-header {
  position: sticky;
  top: 0;
  z-index: 40;
  width: 100%;
  height: var(--ea-header-height);
  color: var(--ea-text-primary);
  border-bottom: 1px solid #e8ecf1;
  background: var(--ea-bg-white);
}

.ea-header__inner {
  display: grid;
  grid-template-columns: minmax(236px, 1fr) auto minmax(236px, 1fr);
  align-items: center;
  width: 100%;
  height: 100%;
  padding: 0 52px;
}

.ea-header__brand {
  justify-self: start;
}

.ea-header__nav {
  display: flex;
  align-items: stretch;
  justify-content: center;
  align-self: stretch;
  gap: 52px;
}

.ea-header__nav-item {
  position: relative;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 54px;
  color: #111827;
  font-size: var(--ea-font-nav);
  font-weight: 500;
  line-height: 1;
  white-space: nowrap;
  transition: color 0.18s ease;
}

.ea-header__nav-item::after {
  position: absolute;
  right: 0;
  bottom: 0;
  left: 0;
  height: 2px;
  background: var(--ea-primary);
  content: '';
  opacity: 0;
}

.ea-header__nav-item:hover,
.ea-header__nav-item--active {
  color: var(--ea-primary);
}

.ea-header__nav-item--active::after {
  opacity: 1;
}

.ea-header__actions {
  display: flex;
  align-items: center;
  justify-self: end;
  gap: 30px;
}

.ea-header__login,
.ea-header__register {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  height: 40px;
  font-size: 14px;
  font-weight: 500;
}

.ea-header__login {
  color: #111827;
}

.ea-header__register {
  min-width: 90px;
  padding: 0 24px;
  color: #fff;
  border-radius: 7px;
  background: var(--ea-primary);
}

.ea-header__register:hover {
  background: var(--ea-primary-hover);
}

.ea-header__learner {
  position: relative;
}

.ea-header__learner-button {
  display: inline-flex;
  align-items: center;
  gap: 11px;
  min-height: 48px;
  padding: 4px 2px;
  color: #111827;
  font-size: 14px;
  font-weight: 500;
}

.ea-header__avatar {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 42px;
  height: 42px;
  color: var(--ea-primary);
  font-size: 27px;
  border: 1px solid #d7e4ff;
  border-radius: 50%;
  background: var(--ea-primary-soft);
}

.ea-header__chevron {
  color: var(--ea-text-secondary);
  font-size: 13px;
}

.ea-header__profile-menu {
  position: absolute;
  top: calc(100% + 8px);
  right: 0;
  display: grid;
  width: 132px;
  padding: 6px;
  border: 1px solid var(--ea-border);
  border-radius: var(--ea-radius-control);
  background: #fff;
  box-shadow: var(--ea-shadow-sm);
}

.ea-header__profile-menu a,
.ea-header__profile-menu button {
  padding: 8px 10px;
  color: var(--ea-text-secondary);
  font-size: 13px;
  text-align: left;
  border-radius: 6px;
}

.ea-header__profile-menu a:hover,
.ea-header__profile-menu button:hover {
  color: var(--ea-primary);
  background: var(--ea-primary-soft);
}

.ea-header__mobile-toggle,
.ea-header__mobile-nav {
  display: none;
}

@media (max-width: 1180px) {
  .ea-header__inner {
    grid-template-columns: minmax(190px, 1fr) auto minmax(190px, 1fr);
    padding: 0 32px;
  }

  .ea-header__nav {
    gap: 34px;
  }
}

@media (max-width: 900px) {
  .ea-header {
    height: auto;
  }

  .ea-header__inner {
    display: flex;
    justify-content: space-between;
    height: 64px;
    padding: 0 20px;
  }

  .ea-header__nav {
    display: none;
  }

  .ea-header__actions {
    gap: 12px;
  }

  .ea-header__mobile-toggle {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 40px;
    height: 40px;
    color: var(--ea-text-primary);
    font-size: 22px;
    border: 1px solid var(--ea-border);
    border-radius: var(--ea-radius-control);
  }

  .ea-header__mobile-nav {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 8px;
    padding: 8px 20px 16px;
  }

  .ea-header__mobile-item {
    display: flex;
    align-items: center;
    justify-content: center;
    min-height: 40px;
    color: var(--ea-text-secondary);
    font-size: 13px;
    border-radius: var(--ea-radius-control);
    background: var(--ea-bg-muted);
  }

  .ea-header__mobile-item--active {
    color: var(--ea-primary);
    background: var(--ea-primary-soft);
  }
}

@media (max-width: 560px) {
  .ea-header__login {
    display: none;
  }

  .ea-header__register {
    min-width: 72px;
    padding: 0 16px;
  }

  .ea-header__learner-button > span:not(.ea-header__avatar),
  .ea-header__chevron {
    display: none;
  }
}
</style>
