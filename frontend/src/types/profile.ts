/**
 * 学习画像问卷相关类型定义
 */

/** 问卷题目类型 */
export type QuestionType = 'single' | 'multiple' | 'text'

/** 问卷题目 */
export interface QuestionnaireQuestion {
  key: string
  title: string
  type: QuestionType
  required: boolean
  options?: string[]
  placeholder?: string
}

/** 问卷配置 */
export interface QuestionnaireConfig {
  version: string
  questions: QuestionnaireQuestion[]
}

/** 问卷答案 */
export interface QuestionnaireAnswers {
  education_level: string          // 学历阶段
  major: string                    // 专业方向
  current_level: string            // 当前基础水平
  interest_fields: string[]        // 感兴趣领域
  weekly_time: string              // 每周可投入学习时间
  learning_preference: string[]    // 偏好的学习方式
  expected_outcome: string         // 期望学习成果
  career_direction: string         // 职业发展方向
  need_practice: string            // 是否需要项目实战
  need_certificate: string         // 是否需要考试或证书导向
}

/** 能力维度评分 */
export interface AbilityScore {
  dimension: string
  score: number  // 0-100
}

/** 能力画像 */
export interface AbilityProfile {
  strong_points: string[]       // 优势能力
  weak_points: string[]         // 能力短板
  ability_scores: AbilityScore[] // 能力维度评分
}

/** 学习偏好标签 */
export interface LearningPreferenceTag {
  label: string
  type: 'method' | 'time' | 'output' | 'style'
}

/** 推荐学习路径节点 */
export interface LearningPathNode {
  order: number
  title: string
  description: string
  status: 'current' | 'pending'
  recommended_duration: string
}

/** 推荐课程方向 */
export interface RecommendedCourseDirection {
  title: string
  domain: string
  difficulty: string
  reason: string
}

/** 提升建议 */
export interface ImprovementSuggestion {
  title: string
  description: string
  priority: 'high' | 'medium' | 'low'
}

/** 后端已公开、可直接向学习者展示的基础画像事实。 */
export interface ProfileBasicFacts {
  education_level: string
  major: string
  grade: string
  skill_tags: string[]
  project_experience: string
  target_level: string
  learning_preference: string[]
  weekly_time: string
  current_level: string
  recommended_difficulty: string
  profile_source: string
  last_diagnosis_at: string
}

/** 画像结果 */
export interface ProfileResult {
  goal_summary: string                    // 学习目标摘要
  ability_profile: AbilityProfile         // 能力画像
  preference_tags: LearningPreferenceTag[] // 学习偏好标签
  learning_path: LearningPathNode[]       // 推荐学习路径
  improvement_suggestions: ImprovementSuggestion[] // 提升建议
  recommended_courses: RecommendedCourseDirection[] // 推荐课程方向
  updated_at: string
  basic_profile?: ProfileBasicFacts
}
