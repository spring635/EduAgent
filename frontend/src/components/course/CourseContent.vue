<template>
  <ContentCard class="course-content-card">
    <template #header>
      <div class="course-content-header">
        <span class="course-content-eyebrow">当前章节内容</span>
        <h3 class="course-content-title">{{ content.title }}</h3>
        <StatusTag
          v-if="content.contentType === 'summary'"
          label="摘要章节"
          type="warning"
          size="sm"
        />
      </div>
    </template>

    <div class="course-content">
      <p v-if="content.summaryNotice" class="course-content-notice">
        {{ content.summaryNotice }}
      </p>

      <section class="course-content-section">
        <h4 class="course-content-section-title">学习目标</h4>
        <ul class="course-content-list">
          <li v-for="goal in content.learningObjectives" :key="goal">{{ goal }}</li>
        </ul>
      </section>

      <section v-if="content.paragraphs.length > 0" class="course-content-section">
        <h4 class="course-content-section-title">正文内容</h4>
        <p v-for="paragraph in content.paragraphs" :key="paragraph" class="course-content-paragraph">
          {{ paragraph }}
        </p>
      </section>

      <section v-if="content.sections?.length" class="course-content-section">
        <h4 class="course-content-section-title">重点讲解</h4>
        <div class="course-content-sections">
          <article
            v-for="section in content.sections"
            :key="section.title"
            class="course-content-subsection"
          >
            <h5>{{ section.title }}</h5>
            <p>{{ section.explanation }}</p>
            <p v-if="section.whyItMatters">
              <strong>为什么重要：</strong>{{ section.whyItMatters }}
            </p>
            <p v-if="section.usageScenario">
              <strong>使用场景：</strong>{{ section.usageScenario }}
            </p>
            <p v-if="section.example">
              <strong>示例：</strong>{{ section.example }}
            </p>
            <ul v-if="section.commonMistakes.length" class="course-content-inline-list">
              <li v-for="mistake in section.commonMistakes" :key="mistake">{{ mistake }}</li>
            </ul>
          </article>
        </div>
      </section>

      <section class="course-content-section">
        <h4 class="course-content-section-title">重点知识</h4>
        <div class="course-content-points">
          <StatusTag
            v-for="point in content.keyPoints"
            :key="point"
            :label="point"
            type="info"
          />
        </div>
      </section>

      <section class="course-content-example">
        <div>
          <h4 class="course-content-section-title">示例说明</h4>
          <h5 class="course-content-example-title">
            {{ content.caseStudy?.title || content.example.title }}
          </h5>
          <p class="course-content-example-desc">
            {{ content.caseStudy?.description || content.example.description }}
          </p>
          <p v-if="content.caseStudy?.expectedResult" class="course-content-example-desc">
            预期结果：{{ content.caseStudy.expectedResult }}
          </p>
        </div>
        <ol class="course-content-steps">
          <li
            v-for="step in content.caseStudy?.steps?.length ? content.caseStudy.steps : content.example.steps"
            :key="step"
          >
            {{ step }}
          </li>
        </ol>
      </section>

      <section v-if="content.handsOnTask?.title" class="course-content-task">
        <div>
          <h4 class="course-content-section-title">实操任务</h4>
          <h5 class="course-content-example-title">{{ content.handsOnTask.title }}</h5>
          <p class="course-content-example-desc">{{ content.handsOnTask.description }}</p>
        </div>
        <div class="course-content-task-grid">
          <div>
            <span class="course-content-mini-title">步骤</span>
            <ol class="course-content-steps">
              <li v-for="step in content.handsOnTask.steps" :key="step">{{ step }}</li>
            </ol>
          </div>
          <div>
            <span class="course-content-mini-title">交付物</span>
            <ul class="course-content-inline-list">
              <li v-for="item in content.handsOnTask.deliverables" :key="item">{{ item }}</li>
            </ul>
          </div>
          <div>
            <span class="course-content-mini-title">验收标准</span>
            <ul class="course-content-inline-list">
              <li v-for="item in content.handsOnTask.acceptanceCriteria" :key="item">{{ item }}</li>
            </ul>
          </div>
        </div>
      </section>

      <section v-if="content.checkQuestions?.length" class="course-content-section">
        <h4 class="course-content-section-title">检查问题</h4>
        <ul class="course-content-list">
          <li v-for="question in content.checkQuestions" :key="question">{{ question }}</li>
        </ul>
      </section>

      <section v-if="content.summary" class="course-content-section">
        <h4 class="course-content-section-title">本章总结</h4>
        <p class="course-content-paragraph">{{ content.summary }}</p>
        <p v-if="content.nextStepSuggestion" class="course-content-next">
          {{ content.nextStepSuggestion }}
        </p>
      </section>
    </div>
  </ContentCard>
</template>

<script setup lang="ts">
import { ContentCard, StatusTag } from '@/components/common'
import type { CourseChapterContentView } from '@/api/course'

defineProps<{
  content: CourseChapterContentView
}>()
</script>

<style scoped lang="scss">
.course-content-header {
  display: flex;
  flex-direction: column;
  gap: var(--space-xs);
}

.course-content-eyebrow {
  font-size: 12px;
  font-weight: 600;
  color: var(--primary-color);
}

.course-content-title {
  font-size: 20px;
  font-weight: 600;
  color: var(--text-primary);
  line-height: 1.4;
}

.course-content-notice {
  margin: 0;
  padding: var(--space-base) var(--space-md);
  border-radius: var(--radius-base);
  background: #fff7ed;
  color: #9a3412;
  border: 1px solid #fed7aa;
  font-size: 14px;
  line-height: 1.6;
}

.course-content {
  display: flex;
  flex-direction: column;
  gap: var(--space-md);
}

.course-content-section {
  display: flex;
  flex-direction: column;
  gap: var(--space-base);
}

.course-content-section-title {
  font-size: 16px;
  font-weight: 600;
  color: var(--text-primary);
  margin: 0;
}

.course-content-list {
  display: grid;
  gap: var(--space-base);
  padding: 0;
  margin: 0;
  list-style: none;
}

.course-content-list li {
  position: relative;
  padding-left: 20px;
  font-size: 14px;
  color: var(--text-secondary);
  line-height: 1.6;

  &::before {
    content: '';
    position: absolute;
    top: 9px;
    left: 0;
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: var(--primary-color);
  }
}

.course-content-paragraph {
  margin: 0;
  font-size: 15px;
  color: var(--text-secondary);
  line-height: 1.8;
}

.course-content-sections {
  display: grid;
  gap: var(--space-base);
}

.course-content-subsection {
  padding: var(--space-base) 0;
  border-bottom: 1px solid var(--border-light);
}

.course-content-subsection:last-child {
  border-bottom: 0;
}

.course-content-subsection h5 {
  margin: 0 0 var(--space-xs);
  font-size: 15px;
  font-weight: 600;
  color: var(--text-primary);
}

.course-content-subsection p {
  margin: 0 0 var(--space-xs);
  font-size: 14px;
  line-height: 1.75;
  color: var(--text-secondary);
}

.course-content-points {
  display: flex;
  gap: var(--space-xs);
  flex-wrap: wrap;
}

.course-content-example {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 260px;
  gap: var(--space-md);
  padding: var(--space-md);
  border-radius: var(--radius-md);
  background: linear-gradient(135deg, var(--bg-light-blue), #f7fbff);
  border: 1px solid var(--border-light);
}

.course-content-example-title {
  margin: var(--space-base) 0 var(--space-xs);
  font-size: 15px;
  font-weight: 600;
  color: var(--text-primary);
}

.course-content-example-desc {
  margin: 0;
  font-size: 14px;
  line-height: 1.7;
  color: var(--text-secondary);
}

.course-content-steps {
  display: grid;
  gap: var(--space-xs);
  margin: 0;
  padding: var(--space-base) var(--space-base) var(--space-base) 28px;
  border-radius: var(--radius-base);
  background: rgba(255, 255, 255, 0.7);
}

.course-content-steps li {
  font-size: 13px;
  color: var(--text-secondary);
  line-height: 1.5;
}

.course-content-task {
  display: grid;
  gap: var(--space-md);
  padding: var(--space-md) 0;
  border-top: 1px solid var(--border-light);
  border-bottom: 1px solid var(--border-light);
}

.course-content-task-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: var(--space-base);
}

.course-content-mini-title {
  display: block;
  margin-bottom: var(--space-xs);
  font-size: 12px;
  font-weight: 600;
  color: var(--text-tertiary);
}

.course-content-inline-list {
  display: grid;
  gap: var(--space-xs);
  margin: 0;
  padding-left: 18px;
}

.course-content-inline-list li {
  font-size: 13px;
  color: var(--text-secondary);
  line-height: 1.5;
}

.course-content-next {
  margin: var(--space-xs) 0 0;
  font-size: 14px;
  color: var(--primary-color);
  line-height: 1.6;
}

@media (max-width: 720px) {
  .course-content-example,
  .course-content-task-grid {
    grid-template-columns: 1fr;
  }
}
</style>
