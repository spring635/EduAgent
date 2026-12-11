<template>
  <ContentCard>
    <div class="learning-input-form">
      <h3 class="form-title">告诉我你想学习什么</h3>
      <p class="form-desc">输入你的学习目标，AI 将自动规划内容、生成课件并提供实操指导</p>

      <div class="form-group">
        <label class="form-label">学习主题</label>
        <el-input
          v-model="localForm.topic"
          placeholder="例如：RAG 应用开发"
          size="large"
        />
      </div>

      <div class="form-group">
        <label class="form-label">学习目标</label>
        <el-input
          v-model="localForm.goal"
          type="textarea"
          :rows="2"
          placeholder="例如：我想学习 RAG 应用开发，并完成一个知识库问答 Demo"
          resize="none"
        />
      </div>

      <div class="form-group">
        <label class="form-label">当前基础</label>
        <el-select v-model="localForm.level" placeholder="请选择当前水平" size="large">
          <el-option label="零基础" value="beginner" />
          <el-option label="入门阶段" value="elementary" />
          <el-option label="中等基础" value="intermediate" />
          <el-option label="进阶水平" value="advanced" />
        </el-select>
      </div>

      <div class="form-row">
        <div class="form-group form-group-half">
          <label class="form-label">学习难度</label>
          <el-select v-model="localForm.difficulty" placeholder="选择难度" size="large">
            <el-option label="入门" value="beginner" />
            <el-option label="中级" value="intermediate" />
            <el-option label="进阶" value="advanced" />
          </el-select>
        </div>
        <div class="form-group form-group-half">
          <label class="form-label">预计学习时长</label>
          <el-select v-model="localForm.duration" placeholder="选择时长" size="large">
            <el-option label="4 小时内" value="4h" />
            <el-option label="4-8 小时" value="8h" />
            <el-option label="8-16 小时" value="16h" />
            <el-option label="16 小时以上" value="16h+" />
          </el-select>
        </div>
      </div>

      <div class="form-group">
        <label class="form-label">偏好学习方式</label>
        <div class="preference-tags">
          <el-tag
            v-for="pref in preferences"
            :key="pref.value"
            :type="localForm.preferences.includes(pref.value) ? 'primary' : 'info'"
            :effect="localForm.preferences.includes(pref.value) ? 'dark' : 'plain'"
            class="preference-tag"
            @click="togglePreference(pref.value)"
          >
            {{ pref.label }}
          </el-tag>
        </div>
      </div>

      <div class="form-actions">
        <ActionButton
          type="primary"
          size="lg"
          :icon="MagicStick"
          :loading="loading"
          :disabled="!localForm.topic || !localForm.goal"
          @click="handleGenerate"
        >
          生成课程
        </ActionButton>
      </div>
    </div>
  </ContentCard>
</template>

<script setup lang="ts">
import { reactive } from 'vue'
import { MagicStick } from '@element-plus/icons-vue'
import { ContentCard, ActionButton } from '@/components/common'

/** 学习需求表单数据 */
interface LearningForm {
  topic: string
  goal: string
  level: string
  difficulty: string
  duration: string
  preferences: string[]
}

defineProps<{
  loading?: boolean
}>()

const emit = defineEmits<{
  generate: [form: LearningForm]
}>()

/** 初始表单数据 */
const defaultForm: LearningForm = {
  topic: '',
  goal: '',
  level: '',
  difficulty: '',
  duration: '',
  preferences: [],
}

const localForm = reactive<LearningForm>({ ...defaultForm })

/** 可选的学习偏好 */
const preferences = [
  { label: '项目实操', value: 'practice' },
  { label: '概念理解', value: 'theory' },
  { label: '视频学习', value: 'video' },
  { label: '图文教程', value: 'article' },
  { label: '互动练习', value: 'interactive' },
]

/** 切换学习偏好 */
const togglePreference = (value: string) => {
  const idx = localForm.preferences.indexOf(value)
  if (idx === -1) {
    localForm.preferences.push(value)
  } else {
    localForm.preferences.splice(idx, 1)
  }
}

/** 点击生成课程 */
const handleGenerate = () => {
  emit('generate', { ...localForm })
}

/** 重置表单 */
defineExpose({
  reset: () => {
    Object.assign(localForm, { ...defaultForm })
  },
})
</script>

<style scoped lang="scss">
.learning-input-form {
  max-width: 800px;
}

.form-title {
  font-size: 24px;
  font-weight: 700;
  color: var(--text-primary);
  margin-bottom: var(--space-xs);
}

.form-desc {
  font-size: 14px;
  color: var(--text-secondary);
  margin-bottom: var(--space-md);
  line-height: 1.6;
}

.form-group {
  margin-bottom: var(--space-md);
}

.form-label {
  display: block;
  font-size: 14px;
  font-weight: 600;
  color: var(--text-primary);
  margin-bottom: var(--space-base);
}

.form-row {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: var(--space-md);
}

.form-group-half {
  margin-bottom: var(--space-md);
}

.preference-tags {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-base);
}

.preference-tag {
  cursor: pointer;
  font-size: 14px;
  padding: 6px 16px;
  border-radius: var(--radius-pill);
  user-select: none;
}

.form-actions {
  margin-top: var(--space-lg);
}
</style>
