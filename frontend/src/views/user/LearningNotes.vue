<template>
  <div class="learning-notes-page"><PageHeader title="学习笔记" subtitle="笔记仅保存在当前账号，可按课程、章节和课件页码定位。"><template #actions><ActionButton type="ghost" :icon="Refresh" @click="loadNotes">刷新</ActionButton><ActionButton :icon="Plus" @click="startCreate">新建笔记</ActionButton></template></PageHeader>
    <ContentCard class="notes-filter"><div><el-input-number v-model="courseId" :min="1" placeholder="课程 ID" /><el-input v-model="chapterId" placeholder="章节标识" clearable /><el-input-number v-model="slideNo" :min="1" placeholder="页码" /><el-button @click="loadNotes">筛选</el-button></div></ContentCard>
    <ContentCard v-if="showEditor" class="notes-editor" :title="editing ? '编辑笔记' : '新建笔记'"><LearningNoteEditor :note="editing" :saving="saving" @save="saveNote" @cancel="cancelEdit" /></ContentCard>
    <ContentCard v-if="errorMessage && !loading"><EmptyState compact title="笔记加载失败" :description="errorMessage"><template #action><ActionButton @click="loadNotes">重新加载</ActionButton></template></EmptyState></ContentCard>
    <section v-else class="notes-list"><el-skeleton v-if="loading" :rows="8" animated /><EmptyState v-else-if="!notes.length" title="还没有学习笔记" description="在课程学习时记录关键理解，或在这里新建一条私人笔记。" /><LearningNoteCard v-for="note in notes" :key="note.id" :note="note" :deleting="deletingId === note.id" @edit="startEdit" @remove="removeNote" /></section>
  </div>
</template>
<script setup lang="ts">
import { ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Plus, Refresh } from '@element-plus/icons-vue'
import { ActionButton, ContentCard, EmptyState, PageHeader } from '@/components/common'
import { LearningNoteCard, LearningNoteEditor } from '@/components/learning-note'
import { createLearningNote, deleteLearningNote, getLearningNotes, updateLearningNote, type LearningNote, type LearningNotePayload } from '@/api/learning'
const notes = ref<LearningNote[]>([]); const loading = ref(false); const saving = ref(false); const deletingId = ref<number | null>(null); const errorMessage = ref(''); const courseId = ref<number | undefined>(); const chapterId = ref(''); const slideNo = ref<number | undefined>(); const editing = ref<LearningNote | null>(null); const showEditor = ref(false)
void loadNotes()
async function loadNotes() { loading.value = true; errorMessage.value = ''; try { notes.value = (await getLearningNotes({ course_id: courseId.value, chapter_id: chapterId.value.trim() || undefined, slide_no: slideNo.value, page: 1, page_size: 100 })).items } catch (error) { notes.value = []; errorMessage.value = error instanceof Error ? error.message : '笔记加载失败。' } finally { loading.value = false } }
function startCreate() { editing.value = null; showEditor.value = true }
function startEdit(note: LearningNote) { editing.value = note; showEditor.value = true }
function cancelEdit() { editing.value = null; showEditor.value = false }
async function saveNote(payload: LearningNotePayload) { saving.value = true; try { if (editing.value) await updateLearningNote(editing.value.id, payload); else await createLearningNote(payload); ElMessage.success('笔记已保存'); editing.value = null; showEditor.value = false; await loadNotes() } catch (error) { ElMessage.error(error instanceof Error ? error.message : '保存笔记失败。') } finally { saving.value = false } }
async function removeNote(note: LearningNote) { try { await ElMessageBox.confirm('删除后无法恢复，是否继续？', '删除笔记', { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' }) } catch { return } deletingId.value = note.id; try { await deleteLearningNote(note.id); notes.value = notes.value.filter((item) => item.id !== note.id); ElMessage.success('笔记已删除') } catch (error) { ElMessage.error(error instanceof Error ? error.message : '删除笔记失败。') } finally { deletingId.value = null } }
</script>
<style scoped>.learning-notes-page { min-height:calc(100vh - 72px); padding:28px clamp(20px,4vw,64px) 48px; background:var(--user-page-gradient); }.notes-filter { margin-bottom:16px; }.notes-filter div { display:flex; flex-wrap:wrap; gap:10px; }.notes-filter :deep(.el-input),.notes-filter :deep(.el-input-number) { width:180px; }.notes-editor { margin-bottom:16px; }.notes-list { display:grid; gap:13px; }</style>
