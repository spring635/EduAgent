const PROFILE_DISPLAY_LABELS: Readonly<Record<string, string>> = {
  project_based: '项目驱动',
  step_by_step: '分步学习',
  slides: '课件学习',
  practice: '实操练习',
  test: '阶段测评',
  completed_acceptance_flow: '完整验收流程',
  // seed 画像 learning_preference 里的英文枚举
  code_first: '代码优先',
  compact_iterations: '短迭代',
  architecture: '架构讲解',
  code_lab: '代码实操',
  failure_tests: '失败测试',
}

/** 后端 ability_scores 中来自 seed / 反馈回路的英文维度 → 中文展示标签。 */
const PROFILE_DIMENSION_LABELS: Readonly<Record<string, string>> = {
  concept_understanding: '概念理解',
  implementation_configuration: '配置实施',
  troubleshooting: '排障定位',
  effect_evaluation: '效果评估',
  learning_progress: '学习进展',
  practice_ability: '实践能力',
  theory_assessment: '理论测评',
  frontend: '前端',
  backend: '后端',
  database: '数据库',
  ai_application: 'AI 应用',
}

/** current_level / 难度档位的英文枚举 → 中文展示标签。 */
const PROFILE_LEVEL_LABELS: Readonly<Record<string, string>> = {
  none: '零基础',
  novice: '零基础',
  introductory: '入门',
  beginner: '初级',
  basic: '基础',
  elementary: '基础',
  intermediate: '中级',
  advanced: '高级',
  expert: '专家',
  role_oriented: '岗位导向',
}

export function localizeProfileDisplayLabel(value: string): string {
  const normalized = value.trim()
  return PROFILE_DISPLAY_LABELS[normalized] || normalized
}

export function localizeProfileDimensionLabel(value: string): string {
  const normalized = value.trim()
  return PROFILE_DIMENSION_LABELS[normalized] || normalized
}

export function localizeProfileLevelLabel(value: string): string {
  const normalized = value.trim()
  return PROFILE_LEVEL_LABELS[normalized] || normalized
}

/** 将中文 / 英文档位文案映射到 1-4 段能力进度；无法识别时返回 0。 */
export function levelSegmentsFromLabel(value: string): number {
  const normalized = localizeProfileLevelLabel(value)
  if (/高阶|高级|专家/.test(normalized)) return 4
  if (/进阶|中级|中等/.test(normalized)) return 3
  if (/基础|初级/.test(normalized)) return 2
  if (/入门|零基础/.test(normalized)) return 1
  return 0
}
