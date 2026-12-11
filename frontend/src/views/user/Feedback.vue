<template>
  <section class="course-feedback-page">
    <div class="course-feedback-shell">
      <header class="course-feedback-hero">
        <h1>课程反馈</h1>
        <p>你的反馈会帮助 EduAgent 持续改善后续课程。</p>
      </header>

      <div v-if="membershipState === 'loading'" class="feedback-access-state" role="status">
        正在确认课程学习记录…
      </div>

      <div v-else-if="membershipState !== 'allowed'" class="feedback-access-state" role="alert">
        <h2>{{ membershipState === 'denied' ? '暂不能提交课程反馈' : '课程信息暂不可用' }}</h2>
        <p>{{ membershipMessage }}</p>
        <button v-if="membershipState === 'error'" type="button" @click="validateCourseAccess">重新检查</button>
      </div>

      <section v-else-if="decisionReceipt" class="feedback-receipt" aria-live="polite">
        <h2>已持久化的决策回执</h2>
        <dl>
          <div>
            <dt>反馈事件</dt>
            <dd>{{ decisionReceipt.event_ids.length ? decisionReceipt.event_ids.join('、') : '未返回事件编号' }}</dd>
          </div>
          <div>
            <dt>知识状态</dt>
            <dd>{{ decisionReceipt.knowledge_status === 'knowledge_insufficient' ? '知识证据不足' : '知识证据已关联' }}</dd>
          </div>
          <div>
            <dt>画像投影</dt>
            <dd>{{ decisionReceipt.profile_projection_changed ? '已更新' : '本次未变更' }}</dd>
          </div>
          <div>
            <dt>下一步建议</dt>
            <dd>{{ decisionReceipt.recommendation_id ? `建议 #${decisionReceipt.recommendation_id}` : '尚未生成正式建议' }}</dd>
          </div>
        </dl>
        <button class="feedback-submit" type="button" data-testid="feedback-next-step" @click="handleNextStep">
          查看下一步
        </button>
      </section>

      <form
        v-else
        class="feedback-card"
        novalidate
        @submit.prevent="handleSubmitFeedback"
      >
        <section class="feedback-section">
          <h2 id="feedback-difficulty-title">
            1. 你觉得当前课程难度：
          </h2>
          <div
            class="feedback-choice-grid"
            role="radiogroup"
            aria-labelledby="feedback-difficulty-title"
          >
            <label
              v-for="option in difficultyOptions"
              :key="option.value"
              class="feedback-choice"
              :class="{ 'feedback-choice--selected': difficultyFeedback === option.value }"
              :data-testid="`difficulty-${option.value}`"
              @click="difficultyFeedback = option.value"
            >
              <input
                v-model="difficultyFeedback"
                type="radio"
                name="difficulty"
                :value="option.value"
              >
              <span>{{ option.label }}</span>
            </label>
          </div>
        </section>

        <section class="feedback-section">
          <h2 id="feedback-practice-title">
            2. 你觉得实践内容：
          </h2>
          <div
            class="feedback-choice-grid"
            role="radiogroup"
            aria-labelledby="feedback-practice-title"
          >
            <label
              v-for="option in practiceOptions"
              :key="option.value"
              class="feedback-choice"
              :class="{ 'feedback-choice--selected': practiceAmount === option.value }"
              :data-testid="`practice-${option.value}`"
              @click="practiceAmount = option.value"
            >
              <input
                v-model="practiceAmount"
                type="radio"
                name="practice-amount"
                :value="option.value"
              >
              <span>{{ option.label }}</span>
            </label>
          </div>
        </section>

        <section class="feedback-section feedback-section--rating">
          <h2 id="feedback-goal-title">
            3. 课程是否帮助你达到学习目标：
          </h2>
          <div
            class="feedback-rating-grid"
            role="radiogroup"
            aria-labelledby="feedback-goal-title"
          >
            <label
              v-for="rating in 5"
              :key="rating"
              class="feedback-rating"
              :class="{ 'feedback-rating--selected': goalRating === rating }"
              :data-testid="`goal-rating-${rating}`"
              @click="goalRating = rating"
            >
              <input
                v-model.number="goalRating"
                type="radio"
                name="goal-rating"
                :value="rating"
              >
              <span class="feedback-rating-number">{{ rating }}</span>
              <Star
                class="feedback-rating-icon"
                aria-hidden="true"
              />
            </label>
          </div>
          <div
            class="feedback-rating-scale"
            aria-hidden="true"
          >
            <span>完全没有帮助</span>
            <span>非常有帮助</span>
          </div>
        </section>

        <section class="feedback-section feedback-section--comment">
          <h2 id="feedback-comment-title">
            4. 其他建议：
          </h2>
          <textarea
            v-model="feedbackText"
            class="feedback-comment"
            data-testid="feedback-comment"
            maxlength="5000"
            placeholder="请分享你的建议或想法..."
            aria-labelledby="feedback-comment-title"
          />
        </section>

        <button
          class="feedback-submit"
          data-testid="submit-feedback"
          type="button"
          :disabled="submitting"
          @click="handleSubmitFeedback"
        >
          {{ submitting ? '提交中...' : '提交反馈' }}
        </button>
      </form>
    </div>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { Star } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import { useRoute, useRouter } from 'vue-router'
import {
  learningApi,
  type DifficultyFeedback,
  type FeedbackDecisionReceipt,
} from '@/api/learning'
import { useUserStore } from '@/stores/user'
import { promptLoginRequired } from '@/utils/login-required'

type PracticeAmount = 'too_little' | 'suitable' | 'too_much'

const route = useRoute()
const router = useRouter()
const userStore = useUserStore()

const difficultyFeedback = ref<DifficultyFeedback | null>(null)
const practiceAmount = ref<PracticeAmount | null>(null)
const goalRating = ref(0)
const feedbackText = ref('')
const submitting = ref(false)
const membershipState = ref<'loading' | 'allowed' | 'denied' | 'error'>('loading')
const membershipMessage = ref('')
const decisionReceipt = ref<FeedbackDecisionReceipt | null>(null)

onMounted(() => {
  void validateCourseAccess()
})

const difficultyOptions: Array<{ value: DifficultyFeedback; label: string }> = [
  { value: 'too_easy', label: '偏简单' },
  { value: 'suitable', label: '合适' },
  { value: 'too_hard', label: '偏困难' },
]

const practiceOptions: Array<{ value: PracticeAmount; label: string }> = [
  { value: 'too_little', label: '太少' },
  { value: 'suitable', label: '合适' },
  { value: 'too_much', label: '太多' },
]

function practiceContentRating(value: PracticeAmount) {
  return value === 'suitable' ? 5 : 3
}

async function validateCourseAccess() {
  const courseId = Number(route.params.courseId)
  decisionReceipt.value = null
  if (!Number.isInteger(courseId) || courseId <= 0) {
    membershipState.value = 'denied'
    membershipMessage.value = '课程参数无效，请返回课程重新选择。'
    return
  }
  if (!userStore.ensureValidSession()) {
    // Authenticated routes normally stop this state before the page mounts; keep
    // the form reachable for an expired-session submit so the existing redirect
    // remains the single authoritative authentication action.
    membershipState.value = 'allowed'
    return
  }
  membershipState.value = 'loading'
  membershipMessage.value = ''
  try {
    const result = await learningApi.getLearningRecords({ course_id: courseId, page: 1, page_size: 1 })
    const ownsCourse = result.items.some((record) => record.courseId === courseId)
    membershipState.value = ownsCourse ? 'allowed' : 'denied'
    membershipMessage.value = ownsCourse ? '' : '尚未找到该课程的学习记录，暂不能提交反馈。'
  } catch {
    membershipState.value = 'error'
    membershipMessage.value = '暂时无法确认课程学习记录，请稍后重试。'
  }
}

async function handleSubmitFeedback() {
  if (submitting.value) return

  if (!userStore.ensureValidSession()) {
    await promptLoginRequired(router, route, { message: '提交反馈需要登录后才能使用。' })
    return
  }

  const courseId = Number(route.params.courseId)
  if (!Number.isInteger(courseId) || courseId <= 0) {
    ElMessage.error('课程参数无效，请返回课程重新选择。')
    return
  }

  if (!difficultyFeedback.value || !practiceAmount.value || goalRating.value < 1) {
    ElMessage.warning('请先完成前三项反馈。')
    return
  }

  submitting.value = true
  try {
    const result = await learningApi.submitFeedback({
      course_id: courseId,
      difficulty_feedback: difficultyFeedback.value,
      content_rating: practiceContentRating(practiceAmount.value),
      usefulness_rating: goalRating.value,
      feedback_text: feedbackText.value.trim() || undefined,
    })
    ElMessage.success('反馈已提交，感谢你的建议。')
    if (result?.decision_receipt) {
      decisionReceipt.value = result.decision_receipt
    } else {
      await router.push('/learning-records')
    }
  } catch {
    ElMessage.error('反馈暂未提交，请稍后重试。')
  } finally {
    submitting.value = false
  }
}

async function handleNextStep() {
  const nextPage = decisionReceipt.value?.next_page
  await router.push(nextPage?.startsWith('/') && !nextPage.startsWith('//') ? nextPage : '/recommendations')
}
</script>

<style scoped lang="scss">
.course-feedback-page {
  min-height: calc(100vh - var(--ea-header-height));
  padding: 51px 24px 72px;
  background: #fff;
}

.course-feedback-shell {
  width: 100%;
  max-width: 860px;
  margin: 0 auto;
}

.course-feedback-hero {
  text-align: center;
}

.course-feedback-hero h1 {
  margin: 0;
  color: var(--ea-text-primary);
  font-size: 38px;
  font-weight: 700;
  line-height: 1.24;
  letter-spacing: 0.01em;
}

.course-feedback-hero p {
  margin: 12px 0 0;
  color: var(--ea-text-secondary);
  font-size: 16px;
  line-height: 1.7;
}

.feedback-card {
  width: 100%;
  max-width: 760px;
  margin: 20px auto 0;
  padding: 32px 34px 37px;
  border: 1px solid var(--ea-border);
  border-radius: 10px;
  background: #fff;
  box-shadow: var(--ea-shadow-card);
}

.feedback-section {
  margin: 0;
  padding: 0 0 19px;
  border-bottom: 1px solid var(--ea-border-light);
}

.feedback-section + .feedback-section {
  padding-top: 20px;
}

.feedback-section h2 {
  margin: 0 0 20px;
  color: var(--ea-text-primary);
  font-size: 15px;
  font-weight: 600;
  line-height: 1.5;
}

.feedback-choice-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 22px;
}

.feedback-choice,
.feedback-rating {
  cursor: pointer;
  user-select: none;
  transition:
    border-color 0.18s ease,
    background-color 0.18s ease,
    color 0.18s ease,
    box-shadow 0.18s ease;
}

.feedback-choice {
  display: flex;
  min-height: 54px;
  align-items: center;
  gap: 13px;
  padding: 0 16px;
  color: var(--ea-text-primary);
  font-size: 15px;
  font-weight: 500;
  border: 1px solid var(--ea-border-strong);
  border-radius: 8px;
  background: #fff;
}

.feedback-choice:hover,
.feedback-choice:focus-within,
.feedback-rating:hover,
.feedback-rating:focus-within {
  border-color: var(--ea-primary);
  outline: none;
}

.feedback-choice--selected,
.feedback-rating--selected {
  color: var(--ea-primary);
  border-color: var(--ea-primary);
  background: var(--ea-primary-soft-2);
  box-shadow: 0 0 0 1px rgb(7 84 254 / 5%);
}

.feedback-choice input,
.feedback-rating input {
  width: 18px;
  height: 18px;
  flex: 0 0 auto;
  margin: 0;
  cursor: pointer;
  accent-color: var(--ea-primary);
}

.feedback-section--rating {
  padding-bottom: 9px;
}

.feedback-rating-grid {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 12px;
}

.feedback-rating {
  position: relative;
  display: flex;
  min-height: 68px;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 5px;
  color: var(--ea-text-primary);
  border: 1px solid var(--ea-border-strong);
  border-radius: 8px;
  background: #fff;
}

.feedback-rating input {
  position: absolute;
  width: 1px;
  height: 1px;
  opacity: 0;
}

.feedback-rating-number {
  font-size: 14px;
  font-weight: 500;
  line-height: 1;
}

.feedback-rating-icon {
  width: 20px;
  height: 20px;
  color: var(--ea-text-tertiary);
}

.feedback-rating--selected .feedback-rating-icon {
  color: var(--ea-primary);
}

.feedback-rating-scale {
  display: flex;
  justify-content: space-between;
  margin-top: 4px;
  color: var(--ea-text-tertiary);
  font-size: 12px;
  line-height: 1.5;
}

.feedback-section--comment {
  padding-bottom: 0;
  border-bottom: 0;
}

.feedback-section--comment h2 {
  margin-bottom: 13px;
}

.feedback-comment {
  display: block;
  width: 100%;
  min-height: 96px;
  resize: vertical;
  padding: 13px 15px;
  color: var(--ea-text-primary);
  font: inherit;
  font-size: 14px;
  line-height: 1.6;
  border: 1px solid var(--ea-border-strong);
  border-radius: 8px;
  outline: none;
  background: #fff;
  transition: border-color 0.18s ease, box-shadow 0.18s ease;
}

.feedback-comment::placeholder {
  color: var(--ea-text-placeholder);
}

.feedback-comment:hover {
  border-color: #b8c2d1;
}

.feedback-comment:focus {
  border-color: var(--ea-primary);
  box-shadow: 0 0 0 2px rgb(7 84 254 / 10%);
}

.feedback-submit {
  width: 100%;
  min-height: 48px;
  margin-top: 32px;
  padding: 0 22px;
  color: #fff;
  font: inherit;
  font-size: 15px;
  font-weight: 600;
  border: 0;
  border-radius: 7px;
  cursor: pointer;
  background: var(--ea-primary);
  transition: background-color 0.18s ease, opacity 0.18s ease;
}

.feedback-submit:hover:not(:disabled) {
  background: var(--ea-primary-hover);
}

.feedback-submit:focus-visible {
  outline: 3px solid rgb(7 84 254 / 20%);
  outline-offset: 2px;
}

.feedback-submit:disabled {
  cursor: wait;
  opacity: 0.65;
}

.feedback-access-state,
.feedback-receipt {
  width: 100%;
  max-width: 760px;
  margin: 20px auto 0;
  padding: 34px;
  color: var(--ea-text-secondary);
  text-align: center;
  border: 1px solid var(--ea-border);
  border-radius: 10px;
  background: #fff;
  box-shadow: var(--ea-shadow-card);
}

.feedback-access-state {
  display: flex;
  min-height: 260px;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
}

.feedback-access-state h2,
.feedback-receipt h2 {
  margin: 0;
  color: var(--ea-text-primary);
  font-size: 22px;
}

.feedback-access-state p { margin: 0; line-height: 1.7; }
.feedback-access-state button { height: 40px; padding: 0 18px; color: #fff; border-radius: 6px; background: var(--ea-primary); }

.feedback-receipt { text-align: left; }
.feedback-receipt dl { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; margin: 22px 0 0; }
.feedback-receipt dl > div { padding: 14px; border: 1px solid var(--ea-border); border-radius: 8px; background: var(--ea-bg-muted); }
.feedback-receipt dt { color: var(--ea-text-secondary); font-size: 12px; }
.feedback-receipt dd { margin: 7px 0 0; color: var(--ea-text-primary); font-weight: 600; }

@media (max-width: 900px) {
  .course-feedback-page {
    padding-top: 38px;
  }

  .course-feedback-hero h1 {
    font-size: 34px;
  }
}

@media (max-width: 700px) {
  .course-feedback-page {
    padding: 30px 16px 48px;
  }

  .course-feedback-hero h1 {
    font-size: 30px;
  }

  .course-feedback-hero p {
    font-size: 14px;
  }

  .feedback-card {
    padding: 24px 20px 26px;
  }

  .feedback-choice-grid {
    grid-template-columns: 1fr;
    gap: 10px;
  }

  .feedback-receipt dl { grid-template-columns: 1fr; }

  .feedback-rating-grid {
    gap: 7px;
  }

  .feedback-rating {
    min-height: 62px;
  }
}

@media (max-width: 420px) {
  .feedback-card {
    padding-right: 16px;
    padding-left: 16px;
  }

  .feedback-rating-grid {
    gap: 5px;
  }

  .feedback-rating {
    min-height: 58px;
  }
}
</style>
