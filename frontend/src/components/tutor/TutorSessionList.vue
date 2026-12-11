<template>
  <section class="session-list">
    <div class="session-list__header"><strong>对话记录</strong><el-button type="primary" link @click="$emit('create')">新建对话</el-button></div>
    <el-skeleton v-if="loading" :rows="4" animated />
    <p v-else-if="!sessions.length" class="session-list__empty">尚无已保存的对话。</p>
    <div v-else class="session-list__items">
      <article v-for="session in sessions" :key="session.id" :class="{ 'session-list__item--active': session.id === activeId }" class="session-list__item">
        <button type="button" @click="$emit('select', session.id)"><strong>{{ session.title }}</strong><span>{{ session.message_count }} 条消息</span></button>
        <el-button text type="danger" aria-label="删除对话" @click="$emit('remove', session)">删除</el-button>
      </article>
    </div>
  </section>
</template>

<script setup lang="ts">
import type { TutorSession } from '@/api/tutor'
defineProps<{ sessions: TutorSession[]; activeId?: number | null; loading?: boolean }>()
defineEmits<{ create: []; select: [sessionId: number]; remove: [session: TutorSession] }>()
</script>

<style scoped>
.session-list { display: grid; gap: 10px; }
.session-list__header { display: flex; align-items: center; justify-content: space-between; gap: 10px; color: #213858; }
.session-list__empty { margin: 0; color: #718096; font-size: 13px; }
.session-list__items { display: grid; gap: 7px; }
.session-list__item { display: grid; grid-template-columns: minmax(0, 1fr) auto; align-items: center; gap: 4px; padding: 8px; border: 1px solid #e1eaf4; border-radius: 9px; }
.session-list__item--active { border-color: #7db2fa; background: #f0f6ff; }
.session-list__item button { display: grid; gap: 4px; min-width: 0; padding: 0; color: inherit; text-align: left; border: 0; background: transparent; cursor: pointer; }
.session-list__item strong { overflow: hidden; color: #30445f; font-size: 13px; text-overflow: ellipsis; white-space: nowrap; }
.session-list__item span { color: #7a899d; font-size: 12px; }
</style>
