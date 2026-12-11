<template>
  <div class="rag-demo" data-testid="rag-demo-profiles">
    <div v-if="loading" class="rag-demo__state">正在读取安全演示目录…</div>
    <div v-else-if="errorMessage" class="rag-demo__state rag-demo__state--error" role="alert">
      {{ errorMessage }}
    </div>
    <div v-else-if="!catalog?.enabled" class="rag-demo__state">
      当前环境未启用 RAG Seed 演示；你仍可使用自己的画像发起实时生成。
    </div>

    <div v-else-if="mode === 'comparison'" class="rag-demo__grid">
      <article v-for="profile in catalog.profiles" :key="profile.seed_key" class="rag-demo__card">
        <div class="rag-demo__card-head">
          <h3>{{ profile.profile_name }}</h3>
          <span>Seed 画像 · {{ profile.seed_version }}</span>
        </div>
        <dl>
          <div><dt>目标</dt><dd>{{ profile.learning_goal }}</dd></div>
          <div><dt>背景</dt><dd>{{ profile.background }}</dd></div>
          <div><dt>薄弱点</dt><dd>{{ profile.weak_points.join('、') }}</dd></div>
          <div><dt>推荐难度</dt><dd>{{ profile.recommended_difficulty }}</dd></div>
          <div><dt>实践重点</dt><dd>{{ practiceLabel(profile.practice_task) }}</dd></div>
          <div><dt>评估方式</dt><dd>{{ profile.assessment_method }}</dd></div>
          <div><dt>路径建议</dt><dd>{{ profile.learning_path_advice }}</dd></div>
        </dl>
      </article>
    </div>

    <div v-else-if="mode === 'seed'" class="rag-demo__grid">
      <article v-for="profile in catalog.profiles" :key="profile.seed_key" class="rag-demo__card">
        <div class="rag-demo__card-head">
          <h3>{{ profile.profile_name }}</h3>
          <span>Seed 固定演示课程 · {{ profile.seed_version }}</span>
        </div>
        <p>{{ profile.learning_goal }}</p>
        <p class="rag-demo__seed-note">固定演示数据，不是本次现场模型生成结果。</p>
        <button
          type="button"
          :disabled="!profile.available || !profile.public_demo_course_id"
          @click="openSeedCourse(profile.public_demo_course_id)"
        >
          {{ profile.available ? '查看 Seed 演示课程' : '演示课程尚未生成' }}
        </button>
      </article>
    </div>
  </div>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { profileApi, type RagDemoCatalog } from '@/api/profile'

defineProps<{ mode: 'comparison' | 'seed' }>()
const router = useRouter()
const catalog = ref<RagDemoCatalog | null>(null)
const loading = ref(false)
const errorMessage = ref('')

onMounted(async () => {
  loading.value = true
  try {
    catalog.value = await profileApi.getRagDemoProfiles()
  } catch {
    errorMessage.value = 'RAG 演示目录暂时无法读取，请稍后重试。'
  } finally {
    loading.value = false
  }
})

function practiceLabel(value: Record<string, unknown>) {
  const deliverable = value.deliverable
  return typeof deliverable === 'string' ? deliverable : '以演示目录为准'
}

function openSeedCourse(courseId: number | null) {
  if (courseId) router.push(`/courses/${courseId}`)
}
</script>

<style scoped>
.rag-demo { margin-top: 18px; }
.rag-demo__state { padding: 20px; border: 1px dashed #b8c9df; border-radius: 14px; color: #526176; background: #f8fbff; }
.rag-demo__state--error { color: #991b1b; background: #fff1f1; border-color: #fecaca; }
.rag-demo__grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 14px; }
.rag-demo__card { padding: 18px; border: 1px solid #dbe6f3; border-radius: 14px; background: #fff; }
.rag-demo__card-head { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 8px; }
.rag-demo__card h3 { margin: 0; color: #071947; font-size: 17px; }
.rag-demo__card-head span { color: #64748b; font-size: 12px; }
.rag-demo__card dl { display: grid; gap: 9px; margin: 15px 0 0; }
.rag-demo__card dl div { display: grid; grid-template-columns: 68px 1fr; gap: 8px; font-size: 13px; }
.rag-demo__card dt { color: #64748b; }
.rag-demo__card dd { margin: 0; color: #273755; line-height: 1.55; }
.rag-demo__card p { color: #526176; line-height: 1.6; }
.rag-demo__card button { padding: 9px 14px; border: 0; border-radius: 9px; background: #1268f3; color: #fff; cursor: pointer; }
.rag-demo__card button:disabled { background: #cbd5e1; cursor: not-allowed; }
@media (max-width: 900px) { .rag-demo__grid { grid-template-columns: 1fr; } }
</style>
