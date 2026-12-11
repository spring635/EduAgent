<template>
  <section
    class="knowledge-insufficient"
    aria-labelledby="knowledge-insufficient-title"
  >
    <div class="knowledge-insufficient__inner">
      <header class="knowledge-insufficient__header">
        <span
          class="knowledge-insufficient__status-icon"
          aria-hidden="true"
        >
          <el-icon>
            <InfoFilled />
          </el-icon>
        </span>
        <h1 id="knowledge-insufficient-title">
          当前知识不足以生成可靠课程
        </h1>
        <p>
          EduAgent 暂时没有找到足够的有效知识依据。为了避免生成不可靠的学习内容，<br>
          本次暂未生成正式课程。
        </p>
      </header>

      <section
        class="knowledge-insufficient__summary"
        aria-label="知识范围摘要"
      >
        <article>
          <el-icon aria-hidden="true">
            <Document />
          </el-icon>
          <strong>已检索内容</strong>
          <p>{{ searchedTopics }}</p>
        </article>
        <article>
          <el-icon aria-hidden="true">
            <CircleCheck />
          </el-icon>
          <strong>有效内容</strong>
          <p>{{ supportedTopics }}</p>
        </article>
        <article>
          <el-icon aria-hidden="true">
            <PieChart />
          </el-icon>
          <strong>不足的学习范围</strong>
          <p>{{ missingTopics }}</p>
        </article>
      </section>

      <div class="knowledge-insufficient__actions">
        <button
          type="button"
          class="knowledge-insufficient__primary"
          data-testid="adjust-learning-goal"
          @click="emit('adjust-goal', goal)"
        >
          调整学习目标
        </button>
        <button
          type="button"
          class="knowledge-insufficient__secondary"
          data-testid="open-knowledge-scope"
          @click="scopeOpen = true"
        >
          查看知识范围
        </button>
        <button
          type="button"
          class="knowledge-insufficient__link"
          data-testid="back-to-generation"
          @click="emit('back-to-generation')"
        >
          返回课程生成
        </button>
      </div>
    </div>

    <div
      v-if="scopeOpen"
      class="knowledge-insufficient__overlay"
      @click.self="scopeOpen = false"
    >
      <section
        class="knowledge-insufficient__dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="knowledge-scope-title"
      >
        <button
          type="button"
          class="knowledge-insufficient__close"
          aria-label="关闭知识范围"
          @click="scopeOpen = false"
        >
          <el-icon><Close /></el-icon>
        </button>
        <h2 id="knowledge-scope-title">
          本次知识范围
        </h2>
        <p class="knowledge-insufficient__dialog-note">
          以下仅展示可安全公开的知识主题摘要，不包含内部检索细节。
        </p>
        <dl>
          <div>
            <dt>学习目标</dt>
            <dd>{{ goal || '尚未提供学习目标' }}</dd>
          </div>
          <div>
            <dt>检索主题</dt>
            <dd>{{ searchedTopics }}</dd>
          </div>
          <div>
            <dt>可用主题</dt>
            <dd>{{ supportedTopics }}</dd>
          </div>
          <div>
            <dt>待补充主题</dt>
            <dd>{{ missingTopics }}</dd>
          </div>
        </dl>
      </section>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import {
  CircleCheck,
  Close,
  Document,
  InfoFilled,
  PieChart,
} from '@element-plus/icons-vue'
import type { GenerationKnowledgeGapSummary } from '@/api/generation'

const props = defineProps<{
  goal: string
  knowledgeGap: GenerationKnowledgeGapSummary
}>()

const emit = defineEmits<{
  'adjust-goal': [goal: string]
  'back-to-generation': []
}>()

const scopeOpen = ref(false)
const searchedTopics = computed(() => formatTopics(
  props.knowledgeGap.searched_topics,
  '暂无可展示的主题明细',
))
const supportedTopics = computed(() => formatTopics(
  props.knowledgeGap.supported_topics,
  '未找到可用于正式课程的有效内容',
))
const missingTopics = computed(() => formatTopics(
  props.knowledgeGap.missing_topics,
  '尚未返回明确的缺失主题',
))

function formatTopics(topics: string[], emptyText: string) {
  const safeTopics = topics.map((topic) => topic.trim()).filter(Boolean)
  return safeTopics.length ? safeTopics.join('、') : emptyText
}
</script>

<style scoped lang="scss">
.knowledge-insufficient {
  min-height: calc(100vh - var(--ea-header-height) - var(--ea-footer-min-height));
  color: var(--ea-text-primary);
  background: #fff;
}

.knowledge-insufficient__inner {
  width: min(822px, calc(100% - 40px));
  margin: 0 auto;
  padding: 84px 0 76px;
  text-align: center;
}

.knowledge-insufficient__header {
  display: flex;
  align-items: center;
  flex-direction: column;
}

.knowledge-insufficient__status-icon {
  display: inline-flex;
  width: 76px;
  height: 76px;
  align-items: center;
  justify-content: center;
  color: var(--ea-primary);
  font-size: 38px;
  border: 1.5px solid var(--ea-primary);
  border-radius: 50%;
  background: #fff;
}

.knowledge-insufficient__header h1 {
  margin: 36px 0 0;
  color: #0b1222;
  font-size: 38px;
  font-weight: 700;
  line-height: 1.25;
  letter-spacing: 0.01em;
}

.knowledge-insufficient__header p {
  margin: 20px 0 0;
  color: var(--ea-text-secondary);
  font-size: 16px;
  line-height: 28px;
}

.knowledge-insufficient__summary {
  margin-top: 32px;
  padding: 0 28px;
  text-align: left;
  border: 1px solid var(--ea-border);
  border-radius: 10px;
  background: #fff;
  box-shadow: var(--ea-shadow-soft);
}

.knowledge-insufficient__summary article {
  display: grid;
  min-height: 82px;
  align-items: center;
  grid-template-columns: 30px 220px minmax(0, 1fr);
  gap: 18px;
  border-bottom: 1px solid var(--ea-border-light);
}

.knowledge-insufficient__summary article:last-child {
  border-bottom: 0;
}

.knowledge-insufficient__summary .el-icon {
  color: #51698d;
  font-size: 28px;
}

.knowledge-insufficient__summary strong {
  color: #111827;
  font-size: 17px;
  font-weight: 600;
}

.knowledge-insufficient__summary p {
  margin: 0;
  color: #5f7190;
  font-size: 15px;
  line-height: 24px;
}

.knowledge-insufficient__actions {
  display: flex;
  margin-top: 45px;
  align-items: center;
  justify-content: center;
  gap: 28px;
}

.knowledge-insufficient__actions button {
  height: 54px;
  padding: 0 28px;
  font-size: 16px;
  font-weight: 500;
  border-radius: 6px;
}

.knowledge-insufficient__primary {
  min-width: 228px;
  color: #fff;
  background: var(--ea-primary);
}

.knowledge-insufficient__primary:hover {
  background: var(--ea-primary-hover);
}

.knowledge-insufficient__secondary {
  min-width: 240px;
  color: var(--ea-primary);
  border: 1px solid var(--ea-primary);
  background: #fff;
}

.knowledge-insufficient__link {
  min-width: 150px;
  color: var(--ea-primary);
  background: transparent;
}

.knowledge-insufficient__overlay {
  position: fixed;
  z-index: 1100;
  inset: 0;
  display: grid;
  padding: 24px;
  place-items: center;
  background: rgba(15, 23, 42, 0.35);
}

.knowledge-insufficient__dialog {
  position: relative;
  width: min(620px, 100%);
  padding: 32px;
  text-align: left;
  border: 1px solid var(--ea-border);
  border-radius: 12px;
  background: #fff;
  box-shadow: 0 24px 70px rgba(15, 23, 42, 0.18);
}

.knowledge-insufficient__dialog h2 {
  margin: 0;
  color: #111827;
  font-size: 23px;
}

.knowledge-insufficient__dialog-note {
  margin: 12px 0 22px;
  color: var(--ea-text-secondary);
  font-size: 14px;
  line-height: 22px;
}

.knowledge-insufficient__dialog dl,
.knowledge-insufficient__dialog dd {
  margin: 0;
}

.knowledge-insufficient__dialog dl > div {
  display: grid;
  padding: 14px 0;
  grid-template-columns: 100px 1fr;
  gap: 18px;
  border-top: 1px solid var(--ea-border-light);
}

.knowledge-insufficient__dialog dt {
  color: #334155;
  font-weight: 600;
}

.knowledge-insufficient__dialog dd {
  color: #64748b;
  line-height: 22px;
}

.knowledge-insufficient__close {
  position: absolute;
  top: 20px;
  right: 20px;
  display: grid;
  width: 34px;
  height: 34px;
  color: #64748b;
  border-radius: 50%;
  place-items: center;
  background: #f8fafc;
}

@media (max-width: 760px) {
  .knowledge-insufficient__inner {
    padding-top: 48px;
  }

  .knowledge-insufficient__header h1 {
    font-size: 30px;
  }

  .knowledge-insufficient__header p br {
    display: none;
  }

  .knowledge-insufficient__summary article {
    padding: 20px 0;
    grid-template-columns: 28px 1fr;
    gap: 8px 14px;
  }

  .knowledge-insufficient__summary p {
    grid-column: 2;
  }

  .knowledge-insufficient__actions {
    align-items: stretch;
    flex-direction: column;
    gap: 12px;
  }

  .knowledge-insufficient__actions button {
    width: 100%;
  }

  .knowledge-insufficient__dialog dl > div {
    grid-template-columns: 1fr;
    gap: 6px;
  }
}
</style>
