<template>
  <HomeSectionCard
    title="学习画像状态"
    :icon="UserFilled"
    tone="blue"
  >
    <template #extra>
      <span class="learning-profile-card__updated">{{ updatedText }}</span>
    </template>

    <div class="learning-profile-card">
      <div class="learning-profile-card__score">
        <svg v-if="measured" class="learning-profile-card__ring" viewBox="0 0 120 120" role="img" aria-label="综合评分">
          <defs>
            <linearGradient id="learningProfileRing" x1="0%" y1="0%" x2="100%" y2="100%">
              <stop offset="0%" stop-color="#1f72ff" />
              <stop offset="56%" stop-color="#2a7cff" />
              <stop offset="100%" stop-color="#20d1ab" />
            </linearGradient>
          </defs>
          <circle cx="60" cy="60" r="48" class="learning-profile-card__ring-track" />
          <circle
            cx="60"
            cy="60"
            r="48"
            class="learning-profile-card__ring-value"
            :stroke-dasharray="ringLength"
            :stroke-dashoffset="ringOffset"
          />
        </svg>
        <div class="learning-profile-card__score-text">
          <strong>{{ measured ? score : '—' }}</strong>
          <span>{{ measured ? '综合评分' : '尚未测量' }}</span>
        </div>
      </div>

      <div v-if="measured && metrics.length" class="learning-profile-card__metrics">
        <div v-for="metric in metrics" :key="metric.label" class="learning-profile-card__metric">
          <div class="learning-profile-card__metric-head">
            <span class="learning-profile-card__metric-label">
              <el-icon :class="`learning-profile-card__metric-icon learning-profile-card__metric-icon--${metric.tone}`">
                <component :is="metric.icon" />
              </el-icon>
              {{ metric.label }}
            </span>
            <span :class="`learning-profile-card__metric-level learning-profile-card__metric-level--${metric.tone}`">
              {{ metric.level }}
            </span>
          </div>
          <div class="learning-profile-card__metric-bar">
            <span
              :class="`learning-profile-card__metric-fill learning-profile-card__metric-fill--${metric.tone}`"
              :style="{ width: `${Math.min(100, Math.max(0, metric.value))}%` }"
            />
          </div>
        </div>
      </div>
      <p v-else class="learning-profile-card__unmeasured">完成画像问卷或有效学习活动后，此处才会显示已测量指标。</p>
    </div>

    <p class="learning-profile-card__note">
      <el-icon><StarFilled /></el-icon>
      {{ note }}
    </p>
  </HomeSectionCard>
</template>

<script setup lang="ts">
import { computed, type Component } from 'vue'
import { StarFilled, UserFilled } from '@element-plus/icons-vue'
import HomeSectionCard from './HomeSectionCard.vue'

interface LearningProfileMetric {
  label: string
  value: number
  level: string
  icon: Component
  tone: 'blue' | 'cyan' | 'green'
}

const props = withDefaults(defineProps<{
  score: number
  measured?: boolean
  updatedText?: string
  metrics: LearningProfileMetric[]
  note?: string
}>(), {
  updatedText: '尚未测量',
  measured: true,
  note: '画像指标仅在后端返回有效测量结果后展示。',
})

const ringLength = 2 * Math.PI * 48
const ringOffset = computed(() => ringLength * (1 - Math.min(100, Math.max(0, props.score)) / 100))
</script>

<style scoped lang="scss">
.learning-profile-card {
  display: grid;
  grid-template-columns: minmax(150px, 0.82fr) minmax(0, 1.18fr);
  align-items: center;
  gap: 18px;
}

.learning-profile-card__updated {
  color: #8b94ab;
  font-size: 13px;
  font-weight: 500;
}

.learning-profile-card__score {
  position: relative;
  display: flex;
  align-items: center;
  justify-content: center;
  min-width: 0;
}

.learning-profile-card__ring {
  width: min(100%, 150px);
  aspect-ratio: 1;
  transform: rotate(-90deg);
}

.learning-profile-card__ring-track,
.learning-profile-card__ring-value {
  fill: none;
  stroke-width: 12;
}

.learning-profile-card__ring-track {
  stroke: #d8e5ff;
}

.learning-profile-card__ring-value {
  stroke: url(#learningProfileRing);
  stroke-linecap: round;
  transition: stroke-dashoffset 0.65s ease;
}

.learning-profile-card__score-text {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  color: #071947;
  pointer-events: none;

  strong {
    font-size: 40px;
    font-weight: 900;
    line-height: 1;
  }

  span {
    margin-top: 8px;
    color: #77839f;
    font-size: 14px;
    font-weight: 700;
  }
}

.learning-profile-card__metrics {
  display: flex;
  flex-direction: column;
  gap: 13px;
}

.learning-profile-card__metric-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 7px;
}

.learning-profile-card__metric-label {
  display: inline-flex;
  align-items: center;
  min-width: 0;
  gap: 8px;
  color: #283855;
  font-size: 15px;
  font-weight: 700;
}

.learning-profile-card__metric-icon {
  flex: 0 0 auto;
  font-size: 17px;
}

.learning-profile-card__metric-icon--blue,
.learning-profile-card__metric-level--blue {
  color: #1f72ff;
}

.learning-profile-card__metric-icon--cyan,
.learning-profile-card__metric-level--cyan {
  color: #12c7be;
}

.learning-profile-card__metric-icon--green,
.learning-profile-card__metric-level--green {
  color: #21c593;
}

.learning-profile-card__metric-level {
  flex: 0 0 auto;
  font-size: 14px;
  font-weight: 800;
}

.learning-profile-card__metric-bar {
  height: 5px;
  overflow: hidden;
  border-radius: 999px;
  background: #e8eef9;
}

.learning-profile-card__metric-fill {
  display: block;
  height: 100%;
  border-radius: inherit;
}

.learning-profile-card__metric-fill--blue {
  background: linear-gradient(90deg, #2274ff 0%, #347fff 100%);
}

.learning-profile-card__metric-fill--cyan,
.learning-profile-card__metric-fill--green {
  background: linear-gradient(90deg, #1fd0b4 0%, #1bc6a4 100%);
}

.learning-profile-card__note {
  display: flex;
  align-items: center;
  gap: 9px;
  min-height: 40px;
  margin-top: 14px;
  padding: 0 16px;
  color: #77839f;
  font-size: 14px;
  font-weight: 600;
  border-radius: 10px;
  background: linear-gradient(90deg, rgba(246, 249, 255, 0.95), rgba(255, 255, 255, 0.72));

  .el-icon {
    color: #2477ff;
  }
}

@media (max-width: 720px) {
  .learning-profile-card {
    grid-template-columns: 1fr;
  }

  .learning-profile-card__ring {
    width: 156px;
  }
}
</style>
