<template>
  <ContentCard title="推荐资源区" class="resource-list-card">
    <div class="resource-grid">
      <div v-for="resource in resources" :key="resource.id" class="resource-item">
        <StatusTag :label="getTypeLabel(resource.type)" :type="getTypeStatus(resource.type)" size="sm" />
        <h4 class="resource-title">{{ resource.title }}</h4>
        <p class="resource-desc">{{ resource.description }}</p>
        <a class="resource-link" :href="resource.url" target="_blank" rel="noreferrer" @click="handlePlaceholderLink">
          查看资源
        </a>
      </div>
    </div>
  </ContentCard>
</template>

<script setup lang="ts">
import { ContentCard, StatusTag } from '@/components/common'
import type { RecommendedResourceView, ResourceTypeView } from '@/api/course'
import type { StatusType } from '@/types/common'

defineProps<{
  resources: RecommendedResourceView[]
}>()

function getTypeLabel(type: ResourceTypeView): string {
  const typeMap: Record<ResourceTypeView, string> = {
    document: '文档资源',
    video: '视频资源',
    case: '项目案例',
    external: '外部链接',
  }
  return typeMap[type]
}

function getTypeStatus(type: ResourceTypeView): StatusType {
  const typeMap: Record<ResourceTypeView, StatusType> = {
    document: 'info',
    video: 'warning',
    case: 'success',
    external: 'default',
  }
  return typeMap[type]
}

function handlePlaceholderLink(event: MouseEvent) {
  const target = event.currentTarget as HTMLAnchorElement
  if (target.getAttribute('href') === '#') {
    event.preventDefault()
  }
}
</script>

<style scoped lang="scss">
.resource-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: var(--space-base);
}

.resource-item {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  min-height: 180px;
  padding: var(--space-md);
  border: 1px solid var(--border-light);
  border-radius: var(--radius-md);
  background: linear-gradient(135deg, var(--bg-card), var(--bg-subtle));
}

.resource-title {
  margin: var(--space-sm) 0 var(--space-xs);
  font-size: 16px;
  font-weight: 600;
  color: var(--text-primary);
  line-height: 1.4;
}

.resource-desc {
  flex: 1;
  margin: 0;
  font-size: 14px;
  line-height: 1.6;
  color: var(--text-secondary);
}

.resource-link {
  margin-top: var(--space-sm);
  font-size: 14px;
  font-weight: 600;
  color: var(--primary-color);
  text-decoration: none;

  &:hover {
    text-decoration: underline;
  }
}
</style>
