<template>
  <section
    class="generation-failure"
    aria-labelledby="generation-failure-title"
  >
    <div class="generation-failure__inner">
      <header class="generation-failure__header">
        <el-icon
          class="generation-failure__icon"
          aria-hidden="true"
        >
          <Warning />
        </el-icon>

        <h1 id="generation-failure-title">
          课程生成没有完成
        </h1>
        <p>{{ displayMessage }}</p>
        <p>已完成的学习目标和画像信息不会丢失。</p>
      </header>

      <div class="generation-failure__actions">
        <button
          type="button"
          class="generation-failure__primary"
          data-testid="regenerate-course"
          :disabled="submitting"
          @click="handleRegenerate"
        >
          <el-icon
            v-if="submitting"
            class="generation-failure__spinner"
            aria-hidden="true"
          >
            <Loading />
          </el-icon>
          {{ submitting ? '正在重新生成…' : '重新生成' }}
        </button>

        <button
          type="button"
          class="generation-failure__secondary"
          data-testid="adjust-failed-goal"
          :disabled="submitting"
          @click="emit('adjust-goal', goal)"
        >
          修改学习目标
        </button>

        <button
          type="button"
          class="generation-failure__link"
          data-testid="back-from-failure"
          :disabled="submitting"
          @click="emit('back-to-generation')"
        >
          返回
        </button>
      </div>

      <details
        class="generation-failure__preserved"
        data-testid="preserved-content"
      >
        <summary>
          <el-icon
            class="generation-failure__preserved-icon"
            aria-hidden="true"
          >
            <InfoFilled />
          </el-icon>
          <span>
            <strong>已保留的内容</strong>
            <small>学习目标和学习者画像信息已保存，可用于重新生成课程。</small>
          </span>
          <el-icon
            class="generation-failure__preserved-arrow"
            aria-hidden="true"
          >
            <ArrowRight />
          </el-icon>
        </summary>
        <div class="generation-failure__preserved-detail">
          <strong>学习目标</strong>
          <p>{{ goal || '当前任务未返回可展示的学习目标，请先修改学习目标。' }}</p>
          <span>学习者画像将在重新生成时继续使用。</span>
        </div>
      </details>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { ArrowRight, InfoFilled, Loading, Warning } from '@element-plus/icons-vue'

const props = withDefaults(defineProps<{
  goal: string
  submitting: boolean
  message?: string
}>(), {
  message: '',
})

const emit = defineEmits<{
  regenerate: [goal: string]
  'adjust-goal': [goal: string]
  'back-to-generation': []
}>()

const displayMessage = computed(() => (
  props.message.trim()
  || '生成过程中出现了异常，你可以重新尝试，本次未生成完整课程。'
))

function handleRegenerate() {
  if (props.submitting) return
  const goal = props.goal.trim()
  if (!goal) {
    emit('adjust-goal', '')
    return
  }
  emit('regenerate', goal)
}
</script>

<style scoped lang="scss">
.generation-failure {
  min-height: calc(100vh - var(--ea-header-height) - var(--ea-footer-min-height));
  color: var(--ea-text-primary);
  background: #fff;
}

.generation-failure__inner {
  width: min(924px, calc(100% - 40px));
  margin: 0 auto;
  padding: 112px 0 107px;
}

.generation-failure__header {
  display: flex;
  align-items: center;
  text-align: center;
  flex-direction: column;
}

.generation-failure__icon {
  width: 82px;
  height: 82px;
  color: var(--ea-primary);
  font-size: 82px;
}

.generation-failure__icon :deep(svg) {
  transform: translateY(4px) scale(1.12);
}

.generation-failure__header h1 {
  margin: 41px 0 0;
  color: #0b1222;
  font-size: 40px;
  font-weight: 700;
  line-height: 1.3;
  letter-spacing: 0.105em;
}

.generation-failure__header p {
  margin: 19px 0 0;
  color: var(--ea-text-secondary);
  font-size: 20px;
  line-height: 30px;
  letter-spacing: 0.03em;
}

.generation-failure__header p + p {
  margin-top: 21px;
}

.generation-failure__actions {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 22px;
  margin-top: 45px;
}

.generation-failure__actions button {
  display: inline-flex;
  height: 54px;
  align-items: center;
  justify-content: center;
  font-size: 17px;
  font-weight: 500;
  border-radius: 7px;
}

.generation-failure__primary {
  min-width: 170px;
  padding: 0 30px;
  gap: 8px;
  color: #fff;
  background: var(--ea-primary);
}

.generation-failure__primary:hover:not(:disabled) {
  background: var(--ea-primary-hover);
}

.generation-failure__secondary {
  min-width: 194px;
  padding: 0 30px;
  color: #111827;
  border: 1px solid var(--ea-border-strong);
  background: #fff;
}

.generation-failure__secondary:hover:not(:disabled) {
  color: var(--ea-primary);
  border-color: #98b7ff;
}

.generation-failure__link {
  min-width: 102px;
  padding: 0 24px;
  color: var(--ea-primary);
  background: transparent;
}

.generation-failure__actions button:disabled {
  cursor: not-allowed;
  opacity: 0.55;
}

.generation-failure__spinner {
  animation: generation-failure-spin 0.8s linear infinite;
}

.generation-failure__preserved {
  margin-top: 69px;
  border: 1px solid var(--ea-border-strong);
  border-radius: 8px;
  background: #fff;
}

.generation-failure__preserved summary {
  display: grid;
  min-height: 104px;
  padding: 0 34px;
  align-items: center;
  grid-template-columns: 48px minmax(0, 1fr) 20px;
  gap: 24px;
  cursor: pointer;
  list-style: none;
}

.generation-failure__preserved summary::-webkit-details-marker {
  display: none;
}

.generation-failure__preserved summary:focus-visible {
  outline: 3px solid rgba(7, 84, 254, 0.18);
  outline-offset: 3px;
}

.generation-failure__preserved-icon {
  width: 44px;
  height: 44px;
  color: var(--ea-primary);
  font-size: 44px;
}

.generation-failure__preserved span {
  display: grid;
  gap: 8px;
}

.generation-failure__preserved summary > span {
  transform: translateY(1px);
}

.generation-failure__preserved strong {
  color: #111827;
  font-size: 16px;
  font-weight: 600;
}

.generation-failure__preserved small {
  color: var(--ea-text-secondary);
  font-size: 15px;
  line-height: 1.4;
  letter-spacing: 0.04em;
}

.generation-failure__preserved-arrow {
  color: var(--ea-text-secondary);
  font-size: 17px;
  transition: transform 0.18s ease;
}

.generation-failure__preserved[open] .generation-failure__preserved-arrow {
  transform: rotate(90deg);
}

.generation-failure__preserved-detail {
  padding: 20px 100px 24px;
  border-top: 1px solid var(--ea-border-light);
}

.generation-failure__preserved-detail p {
  margin: 8px 0;
  color: var(--ea-text-secondary);
  font-size: 14px;
  line-height: 1.6;
}

.generation-failure__preserved-detail span {
  color: var(--ea-text-tertiary);
  font-size: 13px;
}

@keyframes generation-failure-spin {
  to { transform: rotate(360deg); }
}

@media (max-width: 720px) {
  .generation-failure__inner {
    padding: 68px 0 80px;
  }

  .generation-failure__header h1 {
    font-size: 30px;
  }

  .generation-failure__header p {
    font-size: 15px;
  }

  .generation-failure__actions {
    display: grid;
    gap: 12px;
    grid-template-columns: 1fr;
  }

  .generation-failure__actions button {
    width: 100%;
  }

  .generation-failure__preserved {
    margin-top: 48px;
  }

  .generation-failure__preserved summary {
    min-height: 92px;
    padding: 0 20px;
    grid-template-columns: 40px minmax(0, 1fr) 18px;
    gap: 14px;
  }

  .generation-failure__preserved-icon {
    width: 36px;
    height: 36px;
    font-size: 36px;
  }

  .generation-failure__preserved-detail {
    padding: 18px 20px 22px;
  }
}
</style>
