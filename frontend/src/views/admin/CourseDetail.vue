<template>
  <section>
    <AdminPageHeader
      title="课程详情"
      eyebrow="READ-ONLY PACKAGE PROJECTION"
      description="展示真实课程包的安全计数与证据投影；未持久化的章节概念明确标记为不可用。"
    >
      <template #actions>
        <el-button
          plain
          @click="goCourses"
        >
          返回课程
        </el-button>
      </template>
    </AdminPageHeader>
    <AdminStatePanel
      v-if="state !== 'ready'"
      :state="state"
      :message="message"
      @retry="reload"
    />
    <template v-else-if="course">
      <div class="course-title">
        <p>{{ course.course_id }}</p><h3>{{ course.title }}</h3><AdminStatusTag :value="course.status" />
      </div><div class="counts">
        <article
          v-for="item in counts"
          :key="item.label"
        >
          <span>{{ item.label }}</span><b>{{ item.value }}</b>
        </article>
      </div><AdminEvidenceSections :evidence="course.evidence" />
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { getAdminCourse } from '@/api/admin'
import type { AdminCourseDetail } from '@/api/admin/types'
import { useAdminQuery } from '@/composables/useAdminQuery'
import AdminEvidenceSections from '@/components/admin/AdminEvidenceSections.vue'
import AdminPageHeader from '@/components/admin/AdminPageHeader.vue'
import AdminStatePanel from '@/components/admin/AdminStatePanel.vue'
import AdminStatusTag from '@/components/admin/AdminStatusTag.vue'
const route = useRoute(); const router = useRouter()
const { value: course, state, message, reload } = useAdminQuery<AdminCourseDetail>((signal) => getAdminCourse(String(route.params.courseId), { signal }))
const counts = computed(() => course.value ? [
  { label: '课件页', value: course.value.slide_count ?? '—' }, { label: '实操项', value: course.value.practice_count ?? '—' },
  { label: '测验项', value: course.value.test_count ?? '—' }, { label: '学习路径', value: course.value.path_count ?? '—' },
  { label: '章节', value: course.value.chapter_count?.availability === 'available' ? course.value.chapter_count.data ?? '—' : '不可用' },
] : [])
function goCourses() { void router.push('/admin/courses') }
onMounted(() => { void reload() })
</script>

<style scoped lang="scss">
.course-title{display:flex;align-items:center;gap:14px;padding:20px;border:1px solid #dce6f1;background:#fff}.course-title p{margin:0;color:#718197;font-size:12px}.course-title h3{flex:1;margin:0;color:#1d3855;font-size:19px}.counts{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:12px;margin-top:16px}.counts article{padding:14px;border:1px solid #dce6f1;background:#fff}.counts span{display:block;color:#748499;font-size:11px}.counts b{display:block;margin-top:10px;color:#2d4763;font-size:18px}
</style>
