<template>
  <div class="conversation" aria-live="polite">
    <div v-if="!messages.length && !loading" class="conversation__empty">
      请输入问题开始对话。我会只依据当前课程可验证的知识作答。
    </div>
    <article v-for="message in messages" :key="message.id" class="message" :class="`message--${message.role}`">
      <header>{{ message.role === 'user' ? '我' : 'AI 助教' }}<span>{{ formatDate(message.created_at) }}</span></header>
      <p v-if="message.content" class="message__content">{{ message.content }}</p>
      <template v-if="message.answer">
        <TutorKnowledgeStatus :answer="message.answer" />
        <section v-if="message.answer.citations.length" class="message__citations">
          <h4>引用来源</h4>
          <TutorCitationCard v-for="citation in message.answer.citations" :key="citation.citation_id" :citation="citation" />
        </section>
      </template>
      <p v-else-if="message.status === 'pending' || message.status === 'running'" class="message__pending">正在等待结果…</p>
      <p v-else-if="message.error_code" class="message__error">请求未完成：{{ message.error_code }}</p>
    </article>
    <div v-if="loading" class="conversation__loading"><el-skeleton :rows="3" animated /></div>
  </div>
</template>

<script setup lang="ts">
import type { TutorMessage } from '@/api/tutor'
import TutorCitationCard from './TutorCitationCard.vue'
import TutorKnowledgeStatus from './TutorKnowledgeStatus.vue'

defineProps<{ messages: TutorMessage[]; loading?: boolean }>()

function formatDate(value: string) {
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString('zh-CN', { hour12: false })
}
</script>

<style scoped>
.conversation { display: grid; gap: 14px; min-height: 330px; }
.conversation__empty { display: grid; place-items: center; min-height: 240px; padding: 24px; color: #718096; text-align: center; border: 1px dashed #cedced; border-radius: 12px; background: #fbfdff; }
.message { display: grid; gap: 10px; max-width: 94%; padding: 14px; border: 1px solid #dce7f3; border-radius: 12px; background: #fff; }
.message--user { justify-self: end; border-color: #c7dcfc; background: #f1f7ff; }
.message--assistant { justify-self: start; }
.message header { display: flex; justify-content: space-between; gap: 12px; color: #23436b; font-size: 13px; font-weight: 700; }
.message header span { color: #8190a5; font-weight: 400; }
.message__content { margin: 0; color: #30445f; line-height: 1.75; white-space: pre-wrap; }
.message__citations { display: grid; gap: 8px; }
.message__citations h4 { margin: 0; color: #3a506e; font-size: 14px; }
.message__pending { margin: 0; color: #2b6cb0; }
.message__error { margin: 0; color: #b42318; }
.conversation__loading { padding: 12px; border: 1px solid #dce7f3; border-radius: 12px; background: #fff; }
</style>
