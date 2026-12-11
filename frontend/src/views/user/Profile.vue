<template>
  <section
    class="profile-page"
    aria-labelledby="profile-title"
  >
    <div class="profile-page__inner">
      <div
        v-if="isLoading"
        class="profile-state"
        role="status"
      >
        <el-icon class="profile-state__spinner">
          <Loading />
        </el-icon>
        <p>正在加载学习画像…</p>
      </div>

      <div
        v-else-if="errorState"
        class="profile-state profile-state--error"
        role="alert"
      >
        <h1>学习画像</h1>
        <p>{{ errorState.message }}</p>
        <button
          class="profile-primary-button"
          type="button"
          @click="handleErrorAction"
        >
          {{ errorState.actionLabel }}
        </button>
      </div>

      <template v-else-if="displayProfile">
        <header class="profile-heading">
          <h1 id="profile-title">学习画像</h1>
          <p>EduAgent 依据你的问卷和真实学习活动持续完善这些信息。</p>
        </header>

        <!-- ① 基础情况：4 列浅蓝胶囊卡片 -->
        <section class="section" aria-labelledby="section-basic">
          <h2 id="section-basic" class="section-title">
            基础情况
            <span v-if="formattedUpdatedAt" class="section-title__hint">
              更新于 {{ formattedUpdatedAt }}
            </span>
          </h2>
          <div class="basic-grid">
            <!-- Card 1：专业 -->
            <div class="basic-card">
              <span class="basic-card__label">专业</span>
              <span class="basic-card__value basic-card__value--text">
                {{ basicMajor || '尚未填写' }}
              </span>
            </div>

            <!-- Card 2：RAG 认知等级 + 进度条 + 徽章 -->
            <div class="basic-card">
              <span class="basic-card__label">RAG 认知等级</span>
              <span class="basic-card__value">
                {{ basicCurrentLevel || '尚未填写' }}
              </span>
              <div
                class="level-progress"
                :aria-label="`RAG 能力等级 ${filledSegments}/4`"
              >
                <span
                  v-for="seg in 4"
                  :key="seg"
                  class="level-progress__seg"
                  :class="{ 'level-progress__seg--filled': seg <= filledSegments }"
                />
              </div>
              <span v-if="levelLabel" class="level-badge">
                <span class="level-badge__dot" />
                {{ levelLabel }}
              </span>
            </div>

            <!-- Card 3：综合评分（大数字 / 尚未测量） -->
            <div class="basic-card">
              <span class="basic-card__label">综合评分</span>
              <span
                :class="[
                  'basic-card__value',
                  compositeScore !== null
                    ? 'basic-card__value--large'
                    : 'basic-card__value--empty',
                ]"
              >
                {{ compositeScore !== null ? compositeScore : '尚未测量' }}
              </span>
              <span v-if="compositeScore !== null" class="basic-card__suffix">
                / 100 · 来自能力维度平均分
              </span>
            </div>

            <!-- Card 4：学习目标 -->
            <div class="basic-card">
              <span class="basic-card__label">目标</span>
              <span class="basic-card__value basic-card__value--text basic-card__value--multi">
                {{ displayProfile.goal_summary || '尚未填写学习目标' }}
              </span>
            </div>
          </div>
        </section>

        <!-- ② 能力观察：雷达图 + 标签云 -->
        <section class="section" aria-labelledby="section-ability">
          <h2 id="section-ability" class="section-title">
            能力观察
            <span class="section-title__hint">基于最近学习活动综合评估</span>
          </h2>
          <div class="ability-grid">
            <!-- 左：5 维雷达图 -->
            <div class="ability-radar">
              <div class="ability-radar__title">RAG 知识结构</div>
              <RadarChart
                :dimensions="radarDimensions"
                :scores="radarScores"
                :meta="radarMeta"
                aria-label="RAG 五维能力雷达图"
              />
              <div class="ability-radar__foot">
                <span><strong>标签云</strong> · 轻标签画像更新</span>
                <span>{{ formattedUpdatedAt || '尚未记录' }}</span>
              </div>
            </div>

            <!-- 右：优势 / 短板 双组标签 -->
            <div class="ability-tags">
              <div>
                <h3 class="ability-tags__group-title">我的优势</h3>
                <div class="ability-tags__list">
                  <span
                    v-for="item in strongChips"
                    :key="`s-${item}`"
                    class="tag-chip tag-chip--blue"
                  >{{ item }}</span>
                  <span
                    v-if="!strongChips.length"
                    class="tag-chip tag-chip--grey"
                  >尚未测量</span>
                </div>
              </div>
              <div>
                <h3 class="ability-tags__group-title">有待提升</h3>
                <div class="ability-tags__list">
                  <template v-for="(item, idx) in weakChips" :key="`w-${idx}`">
                    <span
                      v-if="item.tone === 'warning'"
                      class="tag-chip tag-chip--warning"
                    >{{ item.label }}</span>
                    <span
                      v-else-if="item.tone === 'grey'"
                      class="tag-chip tag-chip--grey"
                    >{{ item.label }}</span>
                    <span
                      v-else
                      class="tag-chip tag-chip--blue"
                    >{{ item.label }}</span>
                  </template>
                  <span
                    v-if="!weakChipsRaw.length"
                    class="tag-chip tag-chip--grey"
                  >尚未测量</span>
                </div>
              </div>
            </div>
          </div>
        </section>

        <!-- ③ 画像来源：知识点标签 + 90 天热力图 -->
        <section class="section" aria-labelledby="section-source">
          <h2 id="section-source" class="section-title">
            画像来源
            <span class="section-title__hint">
              来源：{{ publicSourcesLabel }}
            </span>
          </h2>
          <div class="source-grid">
            <!-- 左：知识点标签云 + 学习偏好 -->
            <div class="source-tags">
              <div>
                <h3 class="source-tags__title">涉及的知识点</h3>
                <div class="source-tags__list">
                  <span
                    v-for="tag in sourceKnowledgeTags"
                    :key="tag"
                    class="source-tag"
                  >{{ tag }}</span>
                  <span
                    v-if="!sourceKnowledgeTags.length"
                    class="source-tag source-tag--empty"
                  >尚未记录</span>
                </div>
              </div>
              <div>
                <h3 class="source-tags__title">学习偏好</h3>
                <div class="source-tags__list">
                  <span
                    v-for="tag in preferenceChips"
                    :key="`pref-${tag}`"
                    class="source-tag"
                  >{{ tag }}</span>
                  <span
                    v-if="!preferenceChips.length"
                    class="source-tag source-tag--empty"
                  >暂无明确记录</span>
                </div>
              </div>
            </div>

            <!-- 右：90 天热力图 -->
            <div class="heatmap">
              <div class="heatmap__head">
                <h3 class="heatmap__title">最近 90 天</h3>
                <div class="heatmap__legend">
                  <span>少</span>
                  <div class="heatmap__legend-cells">
                    <span
                      v-for="lvl in 6"
                      :key="lvl"
                      class="heatmap__legend-cell"
                      :class="`heatmap__cell--lvl-${lvl - 1}`"
                    />
                  </div>
                  <span>多</span>
                </div>
              </div>
              <div v-if="activityCells.length" class="heatmap__grid">
                <span
                  v-for="(lvl, idx) in activityCells"
                  :key="idx"
                  class="heatmap__cell"
                  :class="`heatmap__cell--lvl-${lvl}`"
                  :title="`${activityCells.length - idx} 天前 · 强度 ${lvl}/5`"
                />
              </div>
              <div v-else class="heatmap__empty">
                暂无活跃度数据
              </div>
              <div v-if="activityCells.length" class="heatmap__summary">
                <div class="heatmap__summary-item">
                  <strong>{{ activeDays }}</strong>
                  <span>活跃天数</span>
                </div>
                <div class="heatmap__summary-item">
                  <strong>{{ totalEvents }}</strong>
                  <span>学习事件</span>
                </div>
                <div class="heatmap__summary-item">
                  <strong>{{ currentStreak }}</strong>
                  <span>当前连续</span>
                </div>
              </div>
            </div>
          </div>
        </section>

        <!-- ④ 提升建议 -->
        <section
          class="section"
          aria-labelledby="section-improve"
        >
          <h2
            id="section-improve"
            class="section-title"
          >
            提升建议
            <span class="section-title__hint">根据能力短板生成</span>
          </h2>
          <div
            v-if="improvementList.length"
            class="improve-list"
          >
            <article
              v-for="(item, idx) in improvementList"
              :key="`imp-${idx}`"
              class="improve-card"
            >
              <div class="improve-card__head">
                <span
                  class="improve-card__priority"
                  :class="`improve-card__priority--${item.priority}`"
                >{{ priorityLabel(item.priority) }}</span>
                <h3 class="improve-card__title">{{ item.title }}</h3>
              </div>
              <p class="improve-card__desc">{{ item.description }}</p>
            </article>
          </div>
          <p
            v-else
            class="improve-empty"
          >
            暂无明确记录
          </p>
        </section>

        <!-- 底部 CTA -->
        <div class="profile-actions">
          <button
            class="profile-primary-button"
            data-testid="improve-profile"
            type="button"
            @click="handleImproveProfile"
          >
            完善学习画像
          </button>
          <p class="profile-actions__note">暂无历史变更时间线视图</p>
        </div>
      </template>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { storeToRefs } from 'pinia'
import { Loading } from '@element-plus/icons-vue'
import { useRoute, useRouter } from 'vue-router'
import { profileApi, type ProfileUpdateLog } from '@/api/profile'
import { useProfileStore } from '@/stores/profile'
import { useUserStore } from '@/stores/user'
import { promptLoginRequired } from '@/utils/login-required'
import { localizeProfileDisplayLabel, localizeProfileLevelLabel, levelSegmentsFromLabel } from '@/utils/profile-display'
import type { ProfileResult, AbilityScore } from '@/types/profile'
import { resolveVisualFixture } from '@/utils/visual-fixture'
import RadarChart from '@/components/profile/RadarChart.vue'

const route = useRoute()
const router = useRouter()
const userStore = useUserStore()
const profileStore = useProfileStore()
const {
  profileData,
  profileLoading,
  profileError,
  needsQuestionnaire,
  needsLogin,
} = storeToRefs(profileStore)
const updateLogs = ref<ProfileUpdateLog[]>([])

/* ============================================================
   视觉示例数据 —— `?__visual=profile-complete` 启用
   ============================================================ */
const VISUAL_PROFILE: ProfileResult = {
  goal_summary: '掌握完整 RAG 工程开发流程：检索、增强、生成与评估',
  ability_profile: {
    strong_points: ['RAG 原理', 'Python', '向量数据库'],
    weak_points: ['部署优化', '企业知识运营', '尚未测量', '向量数据库'],
    ability_scores: [
      { dimension: '基础概念', score: 82 },
      { dimension: '架构设计', score: 70 },
      { dimension: '工程实践', score: 76 },
      { dimension: '工具使用', score: 68 },
      { dimension: '性能调优', score: 50 },
    ],
  },
  preference_tags: [
    { label: 'RAG 原理', type: 'method' },
    { label: 'Python', type: 'method' },
    { label: '向量数据库', type: 'method' },
    { label: '项目实践优先', type: 'method' },
  ],
  learning_path: [],
  improvement_suggestions: [
    {
      title: '补齐部署与调优实践',
      description: '性能调优维度得分偏低，建议通过小项目演练检索压测与缓存策略。',
      priority: 'high',
    },
    {
      title: '建立企业知识运营视角',
      description: '结合文档治理与引用验收流程，理解真实企业知识库的运营闭环。',
      priority: 'medium',
    },
  ],
  recommended_courses: [],
  updated_at: '2026-08-10T08:00:00+08:00',
  basic_profile: {
    education_level: '',
    major: 'Python / 后端开发者',
    grade: '',
    skill_tags: ['Python', 'FastAPI', '向量数据库'],
    project_experience: '',
    target_level: '进阶能力',
    learning_preference: ['项目实践优先'],
    weekly_time: '',
    current_level: '有基础',
    recommended_difficulty: '',
    profile_source: 'questionnaire',
    last_diagnosis_at: '2026-08-10T08:00:00+08:00',
  },
}

/* 90 天活跃度伪随机（最近 7 天加权） */
function buildVisualActivity(): number[] {
  const cells: number[] = []
  for (let i = 89; i >= 0; i--) {
    const seed = (i * 17 + 31) % 100
    let level = 0
    if (seed < 22) level = 1
    else if (seed < 46) level = 2
    else if (seed < 68) level = 3
    else if (seed < 86) level = 4
    else level = 5
    if (i < 7 && level < 3) level = Math.min(5, level + 2)
    cells.push(level)
  }
  return cells
}

const VISUAL_ACTIVITY = buildVisualActivity()

/* ============================================================
   渲染模式判定
   ============================================================ */
const visualFixture = computed(() => resolveVisualFixture(route.query?.__visual))
const usesVisualProfile = computed(() => visualFixture.value === 'profile-complete')
const displayProfile = computed(() => (usesVisualProfile.value ? VISUAL_PROFILE : profileData.value))
const isLoading = computed(() => !usesVisualProfile.value && profileLoading.value)

/* ============================================================
   基础情况
   ============================================================ */
const basicMajor = computed(() => {
  const basic = displayProfile.value?.basic_profile
  return basic?.major?.trim() || basic?.education_level?.trim() || ''
})

const basicCurrentLevel = computed(() => (
  localizeProfileLevelLabel(displayProfile.value?.basic_profile?.current_level?.trim() || '')
))

/* 能力等级推断：与 store.inferLevel 逻辑一致 */
const RADAR_DIMS = ['基础概念', '架构设计', '工程实践', '工具使用', '性能调优'] as const

/* API 层已把 ability_scores 净化为数值；这里再兜底过滤一次非有限值，防止 NaN 上屏 */
const numericAbilityScores = computed<AbilityScore[]>(() => (
  (displayProfile.value?.ability_profile.ability_scores ?? [])
    .filter((s) => s && Number.isFinite(s.score))
))

function inferLevelFromScores(scores: AbilityScore[]): { label: string; filled: number } | null {
  if (!scores.length) {
    return null
  }
  const avg = scores.reduce((sum, s) => sum + s.score, 0) / scores.length
  if (avg >= 80) return { label: '高阶能力', filled: 4 }
  if (avg >= 60) return { label: '进阶能力', filled: 3 }
  if (avg >= 40) return { label: '基础能力', filled: 2 }
  return { label: '入门能力', filled: 1 }
}

const levelInfo = computed(() => {
  const inferred = inferLevelFromScores(numericAbilityScores.value)
  if (inferred) return inferred
  // 无数值评分时退回基础画像的档位文案（如 seed 画像的 current_level），不再凭空展示“入门能力”
  const fallbackSource = displayProfile.value?.basic_profile?.current_level?.trim() || ''
  return {
    label: localizeProfileLevelLabel(fallbackSource),
    filled: levelSegmentsFromLabel(fallbackSource),
  }
})

const levelLabel = computed(() => levelInfo.value.label)
const filledSegments = computed(() => levelInfo.value.filled)

const compositeScore = computed<number | null>(() => {
  const scores = numericAbilityScores.value
  if (!scores.length) return null
  const avg = scores.reduce((sum, s) => sum + s.score, 0) / scores.length
  return Math.round(avg)
})

/* ============================================================
   能力观察：雷达图数据
   ============================================================ */
// 雷达图直接渲染后端返回的真实维度与评分（维度标签已在 API 层本地化）；
// 无任何数值评分时退回默认 5 维占位。
const radarDimensions = computed<string[]>(() => {
  const dims = numericAbilityScores.value.map((s) => s.dimension)
  return dims.length ? dims : [...RADAR_DIMS]
})

const radarScores = computed<number[]>(() => {
  if (!numericAbilityScores.value.length) return RADAR_DIMS.map(() => 0)
  return numericAbilityScores.value.map((s) => s.score)
})

const radarMeta = computed<Record<string, { trend: number; confidence: number }>>(() => {
  if (!usesVisualProfile.value) return {}
  return {
    基础概念: { trend: 5, confidence: 78 },
    架构设计: { trend: 3, confidence: 65 },
    工程实践: { trend: -2, confidence: 82 },
    工具使用: { trend: 8, confidence: 60 },
    性能调优: { trend: 0, confidence: 45 },
  } as Record<string, { trend: number; confidence: number }>
})

/* 优势 / 短板标签 */
const strongChips = computed(() => {
  const arr = displayProfile.value?.ability_profile.strong_points ?? []
  return arr.filter((s) => s && s !== '尚未测量').slice(0, 8)
})

/* 学习偏好标签（后端 preference_tags，此前未在页面展示） */
const preferenceChips = computed<string[]>(() => (
  (displayProfile.value?.preference_tags ?? [])
    .map((tag) => localizeProfileDisplayLabel(tag?.label?.trim() || ''))
    .filter(Boolean)
    .slice(0, 8)
))

/* 提升建议（后端 improvement_suggestions，为空时展示占位而非编造内容） */
const improvementList = computed(() => (
  displayProfile.value?.improvement_suggestions ?? []
))

function priorityLabel(priority: string) {
  if (priority === 'high') return '高优先级'
  if (priority === 'medium') return '中优先级'
  return '低优先级'
}

interface ChipItem { label: string; tone: 'warning' | 'grey' | 'blue' }

const weakChipsRaw = computed<string[]>(() => {
  return (displayProfile.value?.ability_profile.weak_points ?? [])
    .filter((s) => s && s.trim())
    .slice(0, 8)
})

const weakChips = computed<ChipItem[]>(() => {
  return weakChipsRaw.value.map((label) => {
    if (label === '尚未测量') return { label, tone: 'grey' as const }
    // 警告词：部署/调优/性能/监控/告警
    if (/(部署|调优|性能|监控|告警|压测|优化)/.test(label)) {
      return { label, tone: 'warning' as const }
    }
    return { label, tone: 'blue' as const }
  })
})

/* ============================================================
   画像来源
   ============================================================ */
const sourceKnowledgeTags = computed(() => {
  const basic = displayProfile.value?.basic_profile
  const skills = basic?.skill_tags ?? []
  const dims = (displayProfile.value?.ability_profile.ability_scores ?? [])
    .map((s) => s.dimension)
    .filter(Boolean)
  const merged = [...new Set([...dims, ...skills])]
  return merged.slice(0, 8)
})

function toPublicSourceLabel(source: string) {
  const normalized = source.trim().toLowerCase()
  if (!normalized) return ''
  if (normalized === 'questionnaire' || normalized.startsWith('questionnaire_')) return '问卷'
  if (normalized.startsWith('feedback_loop')) return '实际学习活动'
  if (normalized === 'seed') return '示例画像'
  return '画像更新记录'
}

const publicSourcesLabel = computed(() => {
  const sources = [
    toPublicSourceLabel(displayProfile.value?.basic_profile?.profile_source || ''),
    ...updateLogs.value.map((log) => toPublicSourceLabel(log.update_type)),
  ].filter(Boolean)
  const unique = [...new Set(sources)]
  if (usesVisualProfile.value) unique.push('实际学习活动')
  return unique.length ? unique.join('、') : '暂无来源记录'
})

/* ============================================================
   90 天热力图
   ============================================================ */
const activityCells = computed<number[]>(() => {
  if (usesVisualProfile.value) return VISUAL_ACTIVITY
  // 真实数据场景：当前 store 没有活跃度数据，返回空 → 显示空态
  return []
})

const activeDays = computed(() => activityCells.value.filter((v) => v > 0).length)
const totalEvents = computed(() => activityCells.value.reduce((sum, v) => sum + v, 0))
const currentStreak = computed(() => {
  const cells = activityCells.value
  let streak = 0
  for (let i = cells.length - 1; i >= 0; i--) {
    if (cells[i] > 0) streak += 1
    else break
  }
  return streak
})

/* ============================================================
   时间格式化
   ============================================================ */
function formatDateOnly(value: string) {
  const matched = value.match(/^\d{4}-\d{2}-\d{2}/)
  if (matched) return matched[0]
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ''
  return new Intl.DateTimeFormat('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).format(date).replace(/\//g, '-')
}

const formattedUpdatedAt = computed(() => (
  displayProfile.value?.updated_at ? formatDateOnly(displayProfile.value.updated_at) : ''
))

/* ============================================================
   错误状态
   ============================================================ */
const errorState = computed(() => {
  if (usesVisualProfile.value || displayProfile.value || isLoading.value) return null
  if (needsLogin.value) {
    return { message: '登录后即可查看和完善你的学习画像。', actionLabel: '去登录' }
  }
  if (needsQuestionnaire.value) {
    return { message: '完成首次学习问卷后，EduAgent 会生成你的学习画像。', actionLabel: '开始填写' }
  }
  if (profileError.value) {
    return { message: '暂时无法加载学习画像，请稍后重试。', actionLabel: '重新加载' }
  }
  return null
})

/* ============================================================
   行为
   ============================================================ */
async function loadProfilePage() {
  if (usesVisualProfile.value) return
  if (!userStore.ensureValidSession()) {
    profileStore.showLoginRequired()
    return
  }
  const profile = await profileStore.refreshProfile()
  if (!profile) return
  try {
    const response = await profileApi.getProfileUpdateLogs({ page: 1, page_size: 100 })
    updateLogs.value = response.items
  } catch {
    updateLogs.value = []
  }
}

function handleImproveProfile() {
  if (needsLogin.value) {
    void promptLoginRequired(router, route, { message: '完善学习画像需要登录后才能使用。' })
    return
  }
  void router.push('/questionnaire')
}

function handleErrorAction() {
  if (needsLogin.value) {
    void promptLoginRequired(router, route, { message: '查看学习画像需要登录后才能使用。' })
    return
  }
  if (needsQuestionnaire.value) {
    void router.push('/questionnaire')
    return
  }
  void loadProfilePage()
}

onMounted(() => {
  void loadProfilePage()
})
</script>

<style scoped lang="scss">
/* ============================================================
   页面容器
   ============================================================ */
.profile-page {
  min-height: calc(100vh - var(--ea-header-height));
  color: var(--ea-text-primary);
  background: #fff;
}

.profile-page__inner {
  width: min(var(--ea-user-page-max-width), calc(100% - 48px));
  min-height: calc(100vh - var(--ea-header-height));
  margin: 0 auto;
  padding: 46px 0 26px;
}

.profile-heading h1,
.profile-state h1 {
  margin: 0;
  color: #111827;
  font-size: 38px;
  font-weight: 700;
  line-height: 1.28;
  letter-spacing: -0.8px;
}

.profile-heading p {
  margin: 10px 0 0;
  color: var(--ea-text-secondary);
  font-size: 16px;
  line-height: 1.65;
}

/* ============================================================
   通用 section
   ============================================================ */
.section {
  margin-top: 44px;
}

.section-title {
  display: flex;
  align-items: center;
  gap: 13px;
  margin: 0 0 22px;
  color: #111827;
  font-size: 20px;
  font-weight: 650;
  line-height: 28px;
}

.section-title::before {
  width: 5px;
  height: 25px;
  flex: 0 0 auto;
  border-radius: 3px;
  background: var(--ea-primary);
  content: '';
}

.section-title__hint {
  margin-left: auto;
  color: var(--ea-text-tertiary);
  font-size: 13px;
  font-weight: 400;
}

/* ============================================================
   ① 基础情况卡片
   ============================================================ */
.basic-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 16px;
}

.basic-card {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-height: 132px;
  padding: 20px 22px;
  background: var(--ea-primary-soft-2);
  border: 1px solid var(--ea-border-light);
  border-radius: var(--ea-radius-md);
  transition: transform 0.18s ease, box-shadow 0.18s ease;
}

.basic-card:hover {
  transform: translateY(-2px);
  box-shadow: var(--ea-shadow-card);
}

.basic-card__label {
  color: var(--ea-text-tertiary);
  font-size: 13px;
  font-weight: 500;
  letter-spacing: 0.02em;
}

.basic-card__value {
  color: var(--ea-text-primary);
  font-size: 24px;
  font-weight: 700;
  line-height: 1.3;
}

.basic-card__value--text {
  font-size: 18px;
  font-weight: 600;
  line-height: 1.45;
}

.basic-card__value--multi {
  display: -webkit-box;
  -webkit-line-clamp: 2;
  line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.basic-card__value--large {
  font-size: 60px;
  font-weight: 800;
  line-height: 1;
  background: linear-gradient(135deg, #0754fe 0%, #20d1ab 100%);
  -webkit-background-clip: text;
  background-clip: text;
  color: transparent;
}

.basic-card__value--empty {
  color: var(--ea-text-tertiary);
  font-size: 22px;
  font-weight: 600;
}

.basic-card__suffix {
  color: var(--ea-text-tertiary);
  font-size: 12px;
  font-weight: 500;
  margin-top: -4px;
}

/* 进度条 */
.level-progress {
  display: flex;
  gap: 6px;
  align-items: center;
}

.level-progress__seg {
  flex: 1;
  height: 8px;
  border-radius: 999px;
  background: var(--ea-border);
}

.level-progress__seg--filled {
  background: linear-gradient(90deg, #0754fe 0%, #347fff 100%);
}

.level-badge {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  align-self: flex-start;
  padding: 4px 10px;
  color: var(--ea-primary);
  font-size: 12px;
  font-weight: 600;
  border-radius: 999px;
  background: #fff;
  border: 1px solid var(--ea-primary-soft);
}

.level-badge__dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--ea-primary);
}

/* ============================================================
   ② 能力观察
   ============================================================ */
.ability-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  gap: 24px;
  align-items: stretch;
}

.ability-radar {
  display: flex;
  flex-direction: column;
  gap: 14px;
  align-items: center;
  padding: 28px;
  background: var(--ea-bg-white);
  border: 1px solid var(--ea-border-light);
  border-radius: var(--ea-radius-card);
  box-shadow: var(--ea-shadow-xs);
}

.ability-radar__title {
  align-self: flex-start;
  color: var(--ea-text-primary);
  font-size: 16px;
  font-weight: 600;
}

.ability-radar__foot {
  display: flex;
  align-items: center;
  align-self: stretch;
  justify-content: space-between;
  padding: 12px 14px;
  color: var(--ea-text-tertiary);
  font-size: 13px;
  border-radius: 10px;
  background: var(--ea-bg-muted);

  strong {
    color: var(--ea-text-secondary);
    font-weight: 600;
  }
}

.ability-tags {
  display: flex;
  flex-direction: column;
  gap: 22px;
  padding: 28px;
  background: var(--ea-bg-white);
  border: 1px solid var(--ea-border-light);
  border-radius: var(--ea-radius-card);
  box-shadow: var(--ea-shadow-xs);
}

.ability-tags__group-title {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 0 0 12px;
  color: var(--ea-text-secondary);
  font-size: 14px;
  font-weight: 600;
}

.ability-tags__group-title::before {
  width: 4px;
  height: 14px;
  border-radius: 2px;
  background: var(--ea-primary);
  content: '';
}

.ability-tags__list {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.tag-chip {
  display: inline-flex;
  align-items: center;
  padding: 6px 12px;
  font-size: 13px;
  font-weight: 500;
  border-radius: 999px;
  transition: transform 0.15s ease, box-shadow 0.15s ease;
}

.tag-chip:hover {
  transform: translateY(-1px);
  box-shadow: var(--ea-shadow-xs);
}

.tag-chip--blue {
  color: var(--ea-primary);
  background: var(--ea-primary-soft);
}

.tag-chip--warning {
  color: var(--ea-warning);
  background: #fff4e0;
}

.tag-chip--grey {
  color: var(--ea-text-secondary);
  background: var(--ea-bg-muted);
}

/* ============================================================
   ③ 画像来源
   ============================================================ */
.source-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.4fr) minmax(0, 1fr);
  gap: 24px;
  align-items: stretch;
}

.source-tags {
  display: flex;
  flex-direction: column;
  gap: 20px;
  padding: 24px 28px;
  background: var(--ea-bg-white);
  border: 1px solid var(--ea-border-light);
  border-radius: var(--ea-radius-card);
  box-shadow: var(--ea-shadow-xs);
}

.source-tags__title {
  margin: 0 0 14px;
  color: var(--ea-text-secondary);
  font-size: 14px;
  font-weight: 600;
}

.source-tags__list {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.source-tag {
  display: inline-flex;
  align-items: center;
  padding: 7px 14px;
  color: var(--ea-text-secondary);
  font-size: 13px;
  font-weight: 500;
  border-radius: 999px;
  background: var(--ea-bg-muted);
  transition: background 0.18s ease, color 0.18s ease;
}

.source-tag:hover {
  color: var(--ea-primary);
  background: var(--ea-primary-soft);
}

.source-tag--empty {
  color: var(--ea-text-tertiary);
  font-style: italic;
}

/* 热力图 */
.heatmap {
  padding: 24px 28px;
  background: var(--ea-bg-white);
  border: 1px solid var(--ea-border-light);
  border-radius: var(--ea-radius-card);
  box-shadow: var(--ea-shadow-xs);
}

.heatmap__head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  margin-bottom: 16px;
}

.heatmap__title {
  color: var(--ea-text-primary);
  font-size: 14px;
  font-weight: 600;
}

.heatmap__legend {
  display: flex;
  gap: 6px;
  align-items: center;
  color: var(--ea-text-tertiary);
  font-size: 12px;
}

.heatmap__legend-cells {
  display: flex;
  gap: 3px;
}

.heatmap__legend-cell {
  width: 10px;
  height: 10px;
  border-radius: 2px;
}

.heatmap__grid {
  display: grid;
  grid-template-rows: repeat(7, 1fr);
  grid-auto-flow: column;
  grid-auto-columns: 12px;
  gap: 4px;
  justify-content: start;
}

.heatmap__cell {
  width: 12px;
  height: 12px;
  border-radius: 3px;
  transition: transform 0.12s ease;
  display: block;
}

.heatmap__cell:hover {
  transform: scale(1.4);
  box-shadow: 0 0 0 2px rgba(7, 84, 246, 0.18);
}

.heatmap__cell--lvl-0 { background: #eef2f7; }
.heatmap__cell--lvl-1 { background: #d8e5ff; }
.heatmap__cell--lvl-2 { background: #9db9ff; }
.heatmap__cell--lvl-3 { background: #6b9afe; }
.heatmap__cell--lvl-4 { background: #2a7cff; }
.heatmap__cell--lvl-5 { background: #0754fe; }

.heatmap__empty {
  display: flex;
  align-items: center;
  justify-content: center;
  min-height: 84px;
  color: var(--ea-text-tertiary);
  font-size: 13px;
  border-radius: 8px;
  background: var(--ea-bg-muted);
}

.heatmap__summary {
  display: flex;
  gap: 18px;
  margin-top: 16px;
  padding-top: 14px;
  color: var(--ea-text-secondary);
  font-size: 12px;
  border-top: 1px dashed var(--ea-border);
}

.heatmap__summary-item strong {
  display: block;
  color: var(--ea-text-primary);
  font-size: 16px;
  font-weight: 700;
}

/* ============================================================
   ④ 提升建议
   ============================================================ */
.improve-list {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
}

.improve-card {
  padding: 20px 22px;
  background: var(--ea-bg-white);
  border: 1px solid var(--ea-border-light);
  border-radius: var(--ea-radius-card);
  box-shadow: var(--ea-shadow-xs);
  transition: transform 0.18s ease, box-shadow 0.18s ease;
}

.improve-card:hover {
  transform: translateY(-2px);
  box-shadow: var(--ea-shadow-card);
}

.improve-card__head {
  display: flex;
  gap: 10px;
  align-items: center;
}

.improve-card__priority {
  flex: 0 0 auto;
  padding: 3px 10px;
  font-size: 12px;
  font-weight: 600;
  border-radius: 999px;
}

.improve-card__priority--high {
  color: #b42318;
  background: #fee4e2;
}

.improve-card__priority--medium {
  color: var(--ea-primary);
  background: var(--ea-primary-soft);
}

.improve-card__priority--low {
  color: var(--ea-text-secondary);
  background: var(--ea-bg-muted);
}

.improve-card__title {
  margin: 0;
  color: var(--ea-text-primary);
  font-size: 15px;
  font-weight: 650;
  line-height: 1.4;
}

.improve-card__desc {
  margin: 10px 0 0;
  color: var(--ea-text-secondary);
  font-size: 13px;
  line-height: 1.7;
}

.improve-empty {
  display: flex;
  align-items: center;
  justify-content: center;
  min-height: 96px;
  margin: 0;
  color: var(--ea-text-tertiary);
  font-size: 14px;
  border: 1px dashed var(--ea-border);
  border-radius: var(--ea-radius-card);
  background: var(--ea-bg-muted);
}

/* ============================================================
   CTA
   ============================================================ */
.profile-actions {
  display: flex;
  flex-direction: column;
  gap: 12px;
  align-items: center;
  margin-top: 56px;
}

.profile-primary-button {
  min-width: 226px;
  height: 49px;
  padding: 0 28px;
  color: #fff;
  font-family: inherit;
  font-size: 17px;
  font-weight: 600;
  border: 1px solid var(--ea-primary);
  border-radius: 6px;
  background: var(--ea-primary);
  box-shadow: 0 5px 14px rgba(7, 92, 246, 0.15);
  cursor: pointer;
  transition: background-color 0.2s ease, box-shadow 0.2s ease, transform 0.2s ease;
}

.profile-primary-button:hover {
  background: var(--ea-primary-hover);
  box-shadow: 0 7px 17px rgba(7, 92, 246, 0.21);
  transform: translateY(-1px);
}

.profile-primary-button:focus-visible {
  outline: 3px solid rgba(7, 92, 246, 0.25);
  outline-offset: 3px;
}

.profile-actions__note {
  margin: 0;
  color: var(--ea-text-tertiary);
  font-size: 13px;
}

/* ============================================================
   错误态
   ============================================================ */
.profile-state {
  display: flex;
  min-height: 620px;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 16px;
  color: var(--ea-text-secondary);
  text-align: center;
}

.profile-state p {
  max-width: 520px;
  margin: 0;
  font-size: 16px;
  line-height: 1.7;
}

.profile-state__spinner {
  color: var(--ea-primary);
  font-size: 32px;
  animation: profile-spin 0.9s linear infinite;
}

.profile-state--error .profile-primary-button {
  margin-top: 8px;
}

@keyframes profile-spin {
  to { transform: rotate(360deg); }
}

/* ============================================================
   响应式
   ============================================================ */
@media (max-width: 1080px) {
  .basic-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .ability-grid, .source-grid { grid-template-columns: 1fr; }
  .improve-list { grid-template-columns: 1fr; }
}

@media (max-width: 900px) {
  .profile-page__inner {
    width: min(100% - 36px, 720px);
    padding-top: 32px;
  }
  .profile-heading h1,
  .profile-state h1 { font-size: 32px; }
  .section-title__hint { display: none; }
}

@media (max-width: 640px) {
  .profile-page__inner { width: calc(100% - 28px); }
  .basic-grid { grid-template-columns: 1fr; }
  .basic-card__value--large { font-size: 48px; }
  .ability-radar, .ability-tags, .source-tags, .heatmap { padding: 20px; }
  .profile-primary-button { width: 100%; }
}
</style>
