<template>
  <div class="right-panel">
    <!-- 推荐学习策略 -->
    <ContentCard class="right-panel-card right-panel-card--strategy" title="推荐学习策略" size="sm">
      <ul v-if="hasListData(strategies)" class="strategy-list right-panel-scroll">
        <li v-for="(strategy, index) in strategies" :key="index" class="strategy-item">
          {{ strategy }}
        </li>
      </ul>
      <EmptyState v-else compact title="暂无数据" description="暂无推荐学习策略" />
    </ContentCard>

    <!-- 能力短板提示 -->
    <ContentCard class="right-panel-card right-panel-card--weakness" title="能力短板提示" size="sm">
      <div v-if="hasListData(weaknesses)" class="weakness-list right-panel-scroll">
        <div v-for="(weakness, index) in weaknesses" :key="index" class="weakness-item">
          <span class="weakness-label">{{ weakness.label }}</span>
          <StatusTag
            :label="weakness.level"
            :type="weakness.level === '需加强' ? 'warning' : 'danger'"
            size="sm"
          />
        </div>
      </div>
      <EmptyState v-else compact title="暂无数据" description="暂无能力短板提示" />
    </ContentCard>

    <!-- 历史生成记录 -->
    <ContentCard class="right-panel-card right-panel-card--history" title="历史生成记录" size="sm">
      <div v-if="hasListData(history)" class="history-list right-panel-scroll">
        <div v-for="record in history" :key="record.id" class="history-item">
          <div class="history-info">
            <span class="history-title">{{ record.title }}</span>
            <span class="history-date">{{ record.createdAt }}</span>
          </div>
          <StatusTag
            :label="record.status === 'completed' ? '已完成' : record.status === 'generating' ? '生成中' : '失败'"
            :type="record.status === 'completed' ? 'success' : record.status === 'generating' ? 'info' : 'danger'"
            size="sm"
          />
        </div>
      </div>
      <EmptyState v-else compact title="暂无数据" description="暂无历史生成记录" />
    </ContentCard>
  </div>
</template>

<script setup lang="ts">
import { ContentCard, StatusTag, EmptyState } from '@/components/common'
import { hasListData } from '@/utils/display-state'
import type { GenerationHistory } from '@/types/generation'

defineProps<{
  strategies: string[]
  weaknesses: { label: string; level: string }[]
  history: GenerationHistory[]
}>()
</script>

<style scoped lang="scss">
.right-panel {
  display: flex;
  flex-direction: column;
  gap: var(--space-md);
  height: 100%;
  min-height: 0;
}

.right-panel-card {
  display: flex;
  flex-direction: column;
  box-sizing: border-box;
}

.right-panel-card :deep(.content-card-body) {
  flex: 1;
  min-height: 0;
  overflow: hidden;
}

.right-panel-card--strategy {
  height: 230px;
  max-height: 230px;
}

.right-panel-card--weakness {
  height: 175px;
  max-height: 175px;
}

.right-panel-card--history {
  flex: 1;
  height: calc(653px - 230px - 175px - (var(--space-md) * 2));
  max-height: calc(653px - 230px - 175px - (var(--space-md) * 2));
  min-height: 0;
}

.right-panel-scroll {
  height: 100%;
  min-height: 0;
  overflow-y: auto;
  padding-right: var(--space-xs);
}

.strategy-list {
  list-style: none;
  padding: 0;
  margin: 0;
}

.strategy-item {
  font-size: 13px;
  color: var(--text-secondary);
  line-height: 1.6;
  padding: var(--space-xs) 0;
  padding-left: 16px;
  position: relative;

  &::before {
    content: '·';
    position: absolute;
    left: 0;
    color: var(--primary-color);
    font-weight: bold;
  }
}

.weakness-list {
  display: flex;
  flex-direction: column;
  gap: var(--space-sm);
}

.weakness-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.weakness-label {
  font-size: 14px;
  color: var(--text-primary);
}

.history-list {
  display: flex;
  flex-direction: column;
  gap: var(--space-sm);
}

.history-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-sm);
  padding: var(--space-base) var(--space-sm);
  background: var(--bg-subtle);
  border-radius: var(--radius-base);
}

.history-info {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.history-title {
  font-size: 13px;
  font-weight: 500;
  color: var(--text-primary);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.history-date {
  font-size: 12px;
  color: var(--text-tertiary);
}
</style>
