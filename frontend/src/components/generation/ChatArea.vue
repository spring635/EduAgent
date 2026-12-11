<template>
  <ContentCard title="对话">
    <div class="chat-area">
      <!-- 消息列表 -->
      <div v-if="messages.length > 0" class="chat-messages">
        <div
          v-for="msg in messages"
          :key="msg.id"
          class="chat-message"
          :class="`chat-message--${msg.role}`"
        >
          <div v-if="msg.role === 'ai'" class="chat-avatar chat-avatar--ai">AI</div>
          <div v-else class="chat-avatar chat-avatar--user">我</div>
          <div class="chat-bubble">
            <p class="chat-content">{{ msg.content }}</p>
            <span class="chat-time">{{ msg.timestamp }}</span>
          </div>
        </div>

        <!-- AI 加载中 -->
        <div v-if="aiLoading" class="chat-message chat-message--ai">
          <div class="chat-avatar chat-avatar--ai">AI</div>
          <div class="chat-bubble">
            <div class="chat-loading">
              <span class="loading-dot" />
              <span class="loading-dot" />
              <span class="loading-dot" />
            </div>
          </div>
        </div>
      </div>

      <!-- 空状态 -->
      <EmptyState
        v-else
        title="还没有对话"
        description="输入学习目标后，AI 将与你对话并生成课程"
      />

      <!-- 输入区域 -->
      <div class="chat-input">
        <el-input
          v-model="inputText"
          type="textarea"
          :rows="2"
          placeholder="继续对话..."
          resize="none"
          :disabled="disabled"
          @keydown.enter.prevent="handleSend"
        />
        <div class="chat-input-actions">
          <ActionButton type="primary" size="sm" :disabled="!inputText || disabled" @click="handleSend">
            发送
          </ActionButton>
        </div>
      </div>
    </div>
  </ContentCard>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import { ContentCard, ActionButton, EmptyState } from '@/components/common'
import type { ChatMessage } from '@/types/generation'

defineProps<{
  messages: ChatMessage[]
  aiLoading?: boolean
  disabled?: boolean
}>()

const emit = defineEmits<{
  send: [content: string]
}>()

const inputText = ref('')

const handleSend = () => {
  const text = inputText.value.trim()
  if (!text) return
  emit('send', text)
  inputText.value = ''
}
</script>

<style scoped lang="scss">
.chat-area {
  display: flex;
  flex-direction: column;
  min-height: 300px;
  max-height: 500px;
}

.chat-messages {
  flex: 1;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: var(--space-md);
  padding-bottom: var(--space-md);
}

.chat-message {
  display: flex;
  gap: var(--space-base);
  align-items: flex-start;
}

.chat-message--user {
  flex-direction: row-reverse;
}

.chat-avatar {
  width: 32px;
  height: 32px;
  border-radius: 50%;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 12px;
  font-weight: 600;
  color: white;
  flex-shrink: 0;
}

.chat-avatar--ai {
  background: var(--primary-color);
}

.chat-avatar--user {
  background: var(--secondary-color);
}

.chat-bubble {
  max-width: 70%;
  padding: var(--space-base) var(--space-md);
  border-radius: var(--radius-md);
  background: var(--bg-subtle);
}

.chat-message--user .chat-bubble {
  background: var(--bg-light-blue);
}

.chat-content {
  font-size: 14px;
  color: var(--text-primary);
  line-height: 1.6;
  white-space: pre-wrap;
  margin: 0;
}

.chat-time {
  display: block;
  font-size: 12px;
  color: var(--text-tertiary);
  margin-top: var(--space-xs);
}

.chat-loading {
  display: flex;
  gap: 4px;
  padding: var(--space-xs) 0;
}

.loading-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--text-tertiary);
  animation: bounce 1.4s ease-in-out infinite;

  &:nth-child(2) { animation-delay: 0.2s; }
  &:nth-child(3) { animation-delay: 0.4s; }
}

@keyframes bounce {
  0%, 80%, 100% { transform: scale(0.6); opacity: 0.4; }
  40% { transform: scale(1); opacity: 1; }
}

.chat-input {
  margin-top: var(--space-md);
  padding-top: var(--space-sm);
  border-top: 1px solid var(--border-light);
}

.chat-input-actions {
  display: flex;
  justify-content: flex-end;
  margin-top: var(--space-base);
}
</style>
