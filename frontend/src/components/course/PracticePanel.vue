<template>
  <ContentCard title="练习任务区" class="practice-panel-card">
    <div class="practice-list">
      <div v-for="practice in practices" :key="practice.id" class="practice-item">
        <div class="practice-item-header">
          <div>
            <StatusTag :label="getTypeLabel(practice.type)" :type="getTypeStatus(practice.type)" size="sm" />
            <h4 class="practice-title">{{ practice.title }}</h4>
            <p class="practice-desc">{{ practice.description }}</p>
          </div>
        </div>

        <el-radio-group
          v-if="practice.type === 'choice' && practice.options"
          v-model="choiceAnswers[practice.id]"
          class="practice-choice-group"
        >
          <el-radio
            v-for="option in practice.options"
            :key="option.value"
            :label="option.value"
          >
            {{ option.label }}
          </el-radio>
        </el-radio-group>

        <el-input
          v-else-if="practice.type === 'short_answer'"
          v-model="shortAnswers[practice.id]"
          type="textarea"
          :rows="3"
          :placeholder="practice.placeholder"
        />

        <div v-else class="practice-deliverables">
          <div v-for="item in practice.deliverables" :key="item" class="practice-deliverable">
            <span class="practice-deliverable-check">✓</span>
            <span>{{ item }}</span>
          </div>
        </div>
      </div>
    </div>
  </ContentCard>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import { ContentCard, StatusTag } from '@/components/common'
import type { PracticeTaskView, PracticeTypeView } from '@/api/course'
import type { StatusType } from '@/types/common'

defineProps<{
  practices: PracticeTaskView[]
}>()

const choiceAnswers = ref<Record<string, string>>({})
const shortAnswers = ref<Record<string, string>>({})

function getTypeLabel(type: PracticeTypeView): string {
  const typeMap: Record<PracticeTypeView, string> = {
    choice: '选择题',
    short_answer: '简答题',
    project: '项目实践',
  }
  return typeMap[type]
}

function getTypeStatus(type: PracticeTypeView): StatusType {
  const typeMap: Record<PracticeTypeView, StatusType> = {
    choice: 'info',
    short_answer: 'warning',
    project: 'success',
  }
  return typeMap[type]
}
</script>

<style scoped lang="scss">
.practice-list {
  display: flex;
  flex-direction: column;
  gap: var(--space-md);
}

.practice-item {
  padding: var(--space-md);
  border: 1px solid var(--border-light);
  border-radius: var(--radius-md);
  background: var(--bg-subtle);
}

.practice-item-header {
  display: flex;
  justify-content: space-between;
  gap: var(--space-md);
  margin-bottom: var(--space-sm);
}

.practice-title {
  margin: var(--space-base) 0 var(--space-xs);
  font-size: 16px;
  font-weight: 600;
  color: var(--text-primary);
}

.practice-desc {
  margin: 0;
  font-size: 14px;
  line-height: 1.6;
  color: var(--text-secondary);
}

.practice-choice-group {
  display: grid;
  gap: var(--space-xs);
}

.practice-choice-group :deep(.el-radio) {
  height: auto;
  margin-right: 0;
  padding: var(--space-base) var(--space-sm);
  border-radius: var(--radius-base);
  background: var(--bg-card);
}

.practice-deliverables {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: var(--space-base);
}

.practice-deliverable {
  display: flex;
  align-items: center;
  gap: var(--space-base);
  padding: var(--space-base) var(--space-sm);
  border-radius: var(--radius-base);
  background: var(--bg-card);
  color: var(--text-secondary);
  font-size: 14px;
}

.practice-deliverable-check {
  width: 22px;
  height: 22px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  border-radius: 50%;
  background: #dcfce7;
  color: var(--success-color);
  font-weight: 700;
}
</style>
