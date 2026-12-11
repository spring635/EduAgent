<template>
  <article class="recommendation-card">
    <header class="recommendation-card__header">
      <div><span>{{ recommendation.recommendation_type }}</span><h3>{{ recommendation.payload.title }}</h3></div>
      <el-tag size="small" :type="statusType">{{ statusLabel }}</el-tag>
    </header>
    <p class="recommendation-card__reason">{{ recommendation.reason }}</p>
    <dl class="recommendation-card__facts">
      <div><dt>预计</dt><dd>{{ recommendation.payload.estimated_minutes }} 分钟</dd></div>
      <div><dt>来源</dt><dd>{{ sourceLabel }}</dd></div>
      <div><dt>执行</dt><dd>{{ executionModeLabel }}</dd></div>
      <div><dt>回退</dt><dd>{{ recommendation.fallback_used ? '是' : '否' }}</dd></div>
    </dl>
    <div v-if="recommendation.payload.target_knowledge_keys.length" class="recommendation-card__keys">
      <span v-for="key in recommendation.payload.target_knowledge_keys" :key="key">{{ key }}</span>
    </div>
    <section v-if="recommendation.payload.citations.length" class="recommendation-card__evidence">
      <h4>验证依据</h4>
      <article v-for="citation in recommendation.payload.citations" :key="citation.citation_id">
        <strong>{{ citation.source_label }}</strong><span>{{ citation.heading }}</span><p>{{ citation.excerpt }}</p>
      </article>
    </section>
    <footer class="recommendation-card__actions">
      <el-button v-if="canAccept" type="primary" size="small" :loading="busy" @click="$emit('action', 'accept')">接受</el-button>
      <el-button v-if="canIgnore" size="small" :disabled="busy" @click="$emit('action', 'ignore')">忽略</el-button>
      <el-button v-if="canLater" size="small" :disabled="busy" @click="$emit('action', 'later')">稍后处理</el-button>
      <el-button v-if="canReopen" size="small" :disabled="busy" @click="$emit('action', 'reopen')">重新打开</el-button>
      <el-button v-if="canUndo" size="small" :disabled="busy" @click="$emit('action', 'undo')">撤销操作</el-button>
    </footer>
  </article>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import type { Task7Recommendation, Task7RecommendationAction } from '@/api/learning'

const props = defineProps<{ recommendation: Task7Recommendation; busy?: boolean }>()
defineEmits<{ action: [action: Task7RecommendationAction['action']] }>()

const statusLabel = computed(() => ({
  pending: '待处理', accepted: '已接受', ignored: '已忽略', snoozed: '稍后处理', completed: '已完成', withdrawn: '已撤回',
} as Record<string, string>)[props.recommendation.status] ?? props.recommendation.status)
const statusType = computed(() => ({
  pending: 'warning', accepted: 'primary', ignored: 'info', snoozed: 'warning', completed: 'success', withdrawn: 'danger',
} as Record<string, 'primary' | 'success' | 'warning' | 'info' | 'danger'>)[props.recommendation.status] ?? 'info')
const sourceLabel = computed(() => ({
  real_llm: '真实模型生成',
  mixed: '混合来源',
  rule_fallback: '规则回退',
  seed: '固定演示数据',
  mock: '模拟内容',
  unknown: '来源未验证',
} as Record<string, string>)[props.recommendation.source] ?? props.recommendation.source)
const executionModeLabel = computed(() => ({
  live: '实时生成',
  seed_fixture: '固定示例',
  test_double: '测试数据',
  reused: '复用结果',
  deterministic: '确定性处理',
} as Record<string, string>)[props.recommendation.execution_mode] ?? props.recommendation.execution_mode)
const canAccept = computed(() => ['pending', 'snoozed'].includes(props.recommendation.status))
const canIgnore = computed(() => ['pending', 'snoozed'].includes(props.recommendation.status))
const canLater = computed(() => props.recommendation.status === 'pending')
const canReopen = computed(() => props.recommendation.status === 'snoozed')
const canUndo = computed(() => ['accepted', 'ignored', 'completed', 'snoozed'].includes(props.recommendation.status))
</script>

<style scoped>
.recommendation-card { display: grid; gap: 13px; padding: 17px; border: 1px solid #dbe7f4; border-radius: 13px; background: #fff; }
.recommendation-card__header { display: flex; align-items: start; justify-content: space-between; gap: 12px; }
.recommendation-card__header span { color: #667a95; font-size: 12px; }
.recommendation-card__header h3 { margin: 3px 0 0; color: #17375f; font-size: 17px; }
.recommendation-card__reason { margin: 0; color: #4e617b; line-height: 1.7; }
.recommendation-card__facts { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 8px; margin: 0; }
.recommendation-card__facts div { padding: 8px; border-radius: 8px; background: #f7faff; }
.recommendation-card__facts dt { color: #7a899d; font-size: 11px; }.recommendation-card__facts dd { margin: 3px 0 0; overflow-wrap: anywhere; color: #324760; font-size: 12px; }
.recommendation-card__keys { display: flex; flex-wrap: wrap; gap: 6px; }.recommendation-card__keys span { padding: 4px 7px; color: #1d5da5; font-size: 12px; border-radius: 6px; background: #eaf3ff; }
.recommendation-card__evidence { display: grid; gap: 8px; }.recommendation-card__evidence h4 { margin: 0; color: #38516e; font-size: 14px; }
.recommendation-card__evidence article { padding: 9px; border-left: 3px solid #8ab6ec; border-radius: 6px; background: #f8fbff; }.recommendation-card__evidence article span { margin-left: 8px; color: #718096; font-size: 12px; }.recommendation-card__evidence p { margin: 6px 0 0; color: #5c6e85; font-size: 13px; line-height: 1.6; }
.recommendation-card__actions { display: flex; flex-wrap: wrap; gap: 8px; }
@media (max-width: 720px) { .recommendation-card__facts { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
</style>
