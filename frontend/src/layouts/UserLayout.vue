<template>
  <div
    class="user-layout"
    :class="{
      'user-layout--generation-collaboration': route.name === 'GenerationCollaboration',
      'user-layout--immersive': isImmersiveRoute,
    }"
  >
    <AppHeader
      v-if="!isImmersiveRoute"
      :is-logged-in="isLoggedIn"
      :display-name="displayName"
      :active-path="route.path"
      :active-hash="route.hash ?? ''"
      @logout="handleLogout"
    />

    <div v-if="runtimeNoticeMessages.length" class="runtime-notices" role="alert">
      <p
        v-for="notice in runtimeNoticeMessages"
        :key="notice"
        class="runtime-notices__item"
      >
        {{ notice }}
      </p>
    </div>

    <main
      class="user-content"
      :class="{
        'user-content--home': route.name === 'UserHome',
        'user-content--hot-courses': route.name === 'HotCourses',
        'user-content--generation': ['Generation', 'GenerationTask'].includes(String(route.name)),
        'user-content--generation-collaboration': route.name === 'GenerationCollaboration',
        'user-content--learning-center': route.name === 'LearningCenter',
        'user-content--my-courses': route.name === 'MyCourses',
        'user-content--learning-records': route.name === 'LearningRecords',
        'user-content--learning-report': route.name === 'LearningReport',
        'user-content--wrong-book': route.name === 'WrongBook',
        'user-content--feedback': route.name === 'Feedback',
        'user-content--questionnaire': route.name === 'Questionnaire',
        'user-content--profile': route.name === 'Profile',
        'user-content--course-shell': ['CourseDetail', 'CoursePath'].includes(String(route.name)),
        'user-content--course-test': route.name === 'CourseTest',
        'user-content--immersive': isImmersiveRoute,
      }"
    >
      <router-view />
    </main>

    <AppFooter
      v-if="!isImmersiveRoute && !['Questionnaire', 'Profile', 'LearningRecords', 'LearningReport', 'CourseTest'].includes(String(route.name))"
      :compact="route.name === 'LearningCenter'"
    />
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppFooter from '@/components/layout/AppFooter.vue'
import AppHeader from '@/components/layout/AppHeader.vue'
import { getVisibleRuntimeNotices } from '@/api/mock-switch'
import { useUserStore } from '@/stores/user'
import { fixtureUsesLearnerNavigation, resolveVisualFixture } from '@/utils/visual-fixture'

const route = useRoute()
const router = useRouter()
const userStore = useUserStore()
const runtimeNoticeMessages = getVisibleRuntimeNotices()
  .map((state) => state.notice)
  .filter((notice): notice is string => Boolean(notice))

const visualFixture = computed(() => resolveVisualFixture(route.query?.__visual))
const isLoggedIn = computed(() => (
  fixtureUsesLearnerNavigation(visualFixture.value) || userStore.isLoggedIn
))
const displayName = computed(() => (
  fixtureUsesLearnerNavigation(visualFixture.value) ? '学习者' : userStore.userName || '学习者'
))
const isImmersiveRoute = computed(() => (
  ['CourseSlides', 'CoursePractice'].includes(String(route.name))
))

async function handleLogout() {
  await userStore.logout()
  await router.replace({ name: 'Login' })
}

</script>

<style scoped lang="scss">
.user-layout {
  display: flex;
  min-height: 100vh;
  flex-direction: column;
  color: var(--ea-text-primary);
  background: var(--ea-bg-page);
}

.user-layout--immersive {
  height: 100vh;
  min-height: 0;
  overflow: hidden;
  background: #fff;
}

@media (min-width: 901px) {
  .user-layout--generation-collaboration {
    --ea-footer-min-height: 143px;
  }
}

.runtime-notices {
  display: grid;
  gap: 4px;
  padding: 10px 24px;
  color: #8a4b00;
  font-size: 13px;
  font-weight: 500;
  text-align: center;
  border-bottom: 1px solid #f7d99a;
  background: #fff8e8;
}

.runtime-notices__item {
  margin: 0;
}

.user-content {
  width: 100%;
  max-width: var(--content-max-width);
  flex: 1;
  margin: 0 auto;
  padding: 32px var(--user-shell-gutter) 40px;
}

.user-content--home,
.user-content--hot-courses,
.user-content--generation,
.user-content--generation-collaboration,
.user-content--learning-center,
.user-content--my-courses,
.user-content--learning-records,
.user-content--learning-report,
.user-content--wrong-book,
.user-content--feedback {
  max-width: none;
  padding: 0;
}

.user-content--course-shell {
  max-width: none;
  padding: 0;
}

.user-content--course-test {
  max-width: none;
  padding: 0;
}

.user-content--questionnaire {
  max-width: none;
  padding: 0;
}

.user-content--profile {
  max-width: none;
  padding: 0;
}

.user-content--immersive {
  max-width: none;
  min-height: 0;
  padding: 0;
}

@media (max-width: 900px) {
  .user-content {
    padding: 24px 20px 32px;
  }

  .user-content--home,
  .user-content--hot-courses,
  .user-content--generation,
  .user-content--generation-collaboration,
  .user-content--learning-center,
  .user-content--my-courses,
  .user-content--learning-records,
  .user-content--learning-report,
  .user-content--wrong-book,
  .user-content--feedback {
    padding: 0;
  }

  .user-content--course-shell {
    padding: 0 20px;
  }

  .user-content--course-test {
    padding: 0;
  }

  .user-content--questionnaire {
    padding: 0;
  }

  .user-content--profile {
    padding: 0;
  }

  .user-content--immersive {
    padding: 0;
  }
}
</style>
