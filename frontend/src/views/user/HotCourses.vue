<template>
  <section
    class="hot-courses-page"
    aria-labelledby="hot-courses-title"
  >
    <div class="hot-courses-page__inner">
      <header class="hot-courses-page__header ea-user-page-intro">
        <h1 id="hot-courses-title">
          热门课程
        </h1>
        <p>发现值得开始的学习主题</p>
      </header>

      <div class="hot-courses-grid">
        <PopularCourseCard
          v-for="course in courses"
          :key="course.id"
          :title="course.title"
          :description="course.description"
          :href="course.href"
          :source="course.source"
          :icon="course.icon"
          :view-count="course.viewCount"
          :favorite-count="course.favoriteCount"
        />
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import PopularCourseCard from '@/components/course/PopularCourseCard.vue'
import { createPopularCourseFixtures } from '@/data/popular-course-fixtures'

const courses = createPopularCourseFixtures(9)
</script>

<style scoped lang="scss">
.hot-courses-page {
  min-height: calc(100vh - var(--ea-header-height) - var(--ea-footer-min-height));
  padding-bottom: 54px;
  color: var(--ea-text-primary);
  background: linear-gradient(180deg, #f6f9ff 0, #fff 260px);
}

.hot-courses-page__inner {
  width: min(var(--ea-user-page-max-width), calc(100% - 40px));
  margin: 0 auto;
}

.hot-courses-page__header {
  margin-bottom: 28px;
}

.hot-courses-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 20px;
}

@media (max-width: 1000px) {
  .hot-courses-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 680px) {
  .hot-courses-page__inner {
    width: calc(100% - 32px);
  }

  .hot-courses-grid {
    grid-template-columns: 1fr;
  }
}
</style>
