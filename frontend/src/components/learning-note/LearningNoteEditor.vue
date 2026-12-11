<template>
  <el-form label-position="top" class="note-editor" @submit.prevent="submit">
    <el-form-item label="课程 ID" required><el-input-number v-model="form.course_id" :min="1" :disabled="saving" /></el-form-item>
    <div class="note-editor__anchor"><el-form-item label="章节标识"><el-input v-model="form.chapter_id" :disabled="saving" placeholder="可选" /></el-form-item><el-form-item label="课件页码"><el-input-number v-model="form.slide_no" :min="1" :disabled="saving" /></el-form-item></div>
    <el-form-item label="标题" required><el-input v-model="form.title" :maxlength="160" show-word-limit :disabled="saving" /></el-form-item>
    <el-form-item label="Markdown 笔记" required><el-input v-model="form.content_markdown" type="textarea" :autosize="{ minRows: 8, maxRows: 18 }" :maxlength="20000" show-word-limit :disabled="saving" /></el-form-item>
    <div class="note-editor__actions"><el-button @click="$emit('cancel')" :disabled="saving">取消</el-button><el-button type="primary" native-type="submit" :loading="saving">{{ note ? '保存修改' : '保存笔记' }}</el-button></div>
  </el-form>
</template>

<script setup lang="ts">
import { reactive, watch } from 'vue'
import type { LearningNote, LearningNotePayload } from '@/api/learning'

const props = defineProps<{ note?: LearningNote | null; saving?: boolean }>()
const emit = defineEmits<{ save: [payload: LearningNotePayload]; cancel: [] }>()
const form = reactive<LearningNotePayload>({ course_id: 1, chapter_id: null, slide_no: null, title: '', content_markdown: '' })

watch(() => props.note, (note) => {
  form.course_id = note?.course_id ?? 1
  form.chapter_id = note?.chapter_id ?? null
  form.slide_no = note?.slide_no ?? null
  form.title = note?.title ?? ''
  form.content_markdown = note?.content_markdown ?? ''
}, { immediate: true })

function submit() {
  if (!form.course_id || !form.title.trim() || !form.content_markdown.trim()) return
  emit('save', { course_id: form.course_id, chapter_id: form.chapter_id?.trim() || null, slide_no: form.slide_no || null, title: form.title.trim(), content_markdown: form.content_markdown.trim() })
}
</script>

<style scoped>.note-editor { display: grid; }.note-editor__anchor { display: grid; grid-template-columns: minmax(0, 1fr) 160px; gap: 14px; }.note-editor__actions { display: flex; justify-content: flex-end; gap: 8px; } @media (max-width: 620px) { .note-editor__anchor { grid-template-columns: 1fr; } }</style>
