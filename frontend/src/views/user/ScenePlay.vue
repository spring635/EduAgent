<script setup lang="ts">
/**
 * Stage 10 Scene 互动课堂播放页。
 *
 * 通过路由参数承载 courseId / sceneId / scope，包装 ScenePlayer 组件。
 * scope 必须由上游服务端关联入口显式传入；页面不会默认 demo。
 * 互动播放页只是学习入口，不改变课程、Scene 或正式状态。
 */
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import ScenePlayer from '@/components/scene/ScenePlayer.vue'
import SceneTtsControl from '@/components/scene/SceneTtsControl.vue'

const route = useRoute()
const router = useRouter()

const courseId = computed<number>(() => {
  const raw = Number(route.params.courseId)
  return Number.isFinite(raw) && raw > 0 ? raw : 0
})

const sceneId = computed<string>(() => String(route.params.sceneId ?? ''))

const scope = computed<'formal' | 'demo' | 'test' | null>(() => {
  const raw = typeof route.query.scope === 'string' ? route.query.scope : ''
  return raw === 'formal' || raw === 'demo' || raw === 'test' ? raw : null
})

function handleBack() {
  if (courseId.value > 0) {
    router.push({ name: 'CourseDetail', params: { courseId: courseId.value } })
  } else {
    router.push({ name: 'MyCourses' })
  }
}
</script>

<template>
  <div class="scene-play-page">
    <div class="scene-play-toolbar">
      <span class="scene-play-title">互动课堂</span>
      <button type="button" class="scene-play-back" @click="handleBack">
        返回课程
      </button>
    </div>
    <SceneTtsControl
      v-if="courseId > 0 && sceneId && scope"
      :course-id="courseId"
      :scene-id="sceneId"
      :scope="scope"
    />
    <ScenePlayer
      v-if="courseId > 0 && sceneId && scope"
      :course-id="courseId"
      :scene-id="sceneId"
      :scope="scope"
    />
    <p v-else class="scene-play-invalid" data-testid="scene-play-scope-required">
      缺少课程、Scene 或明确数据范围，无法播放。请从课程详情页通过服务端关联的入口进入。
    </p>
  </div>
</template>

<style scoped>
.scene-play-page {
  padding: 16px;
  max-width: 960px;
  margin: 0 auto;
}
.scene-play-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 12px;
}
.scene-play-title {
  font-weight: 600;
  font-size: 16px;
}
.scene-play-back {
  cursor: pointer;
  padding: 6px 14px;
  border: 1px solid #d0d7de;
  border-radius: 6px;
  background: #fff;
}
.scene-play-invalid {
  color: #b02a37;
}
</style>
