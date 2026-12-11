// 该文件仅用于后端未完成时的 service 层 mock fallback。
import { getCourseDetail } from '@/data/course-detail-mock'
import type { MockCourseDetail, PracticeTask as MockPracticeTask } from '@/data/course-detail-mock'
import type {
  CourseLearningPathResult,
  CoursePackage,
  CourseReviewReport,
  CourseSlidesResult,
  CourseTestItemsResult,
  PracticeGuide,
} from '../course'
import { createMockGenerationSource } from './mock-generation-source'

function cloneMock<T>(data: T): T {
  return JSON.parse(JSON.stringify(data)) as T
}

function resolveMock<T>(data: T): Promise<T> {
  return Promise.resolve(cloneMock(data))
}

function getMockDetail(courseId: number): MockCourseDetail {
  const detail = getCourseDetail(courseId)
  if (!detail) {
    throw new Error('课程不存在或已被移除')
  }
  return detail
}

function toContentHtml(points: string[]) {
  return `<ul>${points.map((point) => `<li>${point}</li>`).join('')}</ul>`
}

function toQuestionType(type: MockPracticeTask['type']) {
  const typeMap: Record<MockPracticeTask['type'], string> = {
    choice: 'single_choice',
    short_answer: 'short_answer',
    project: 'project',
  }
  return typeMap[type]
}

function toQuestionOptions(practice: MockPracticeTask) {
  return practice.options?.map((option) => option.label) ?? practice.deliverables ?? []
}

function toCoursePackage(detail: MockCourseDetail): CoursePackage {
  const { basicInfo } = detail

  return {
    course_id: basicInfo.id,
    title: basicInfo.title,
    domain: basicInfo.domain,
    topic: basicInfo.topic,
    difficulty: basicInfo.difficulty,
    summary: basicInfo.summary,
    status: 'published',
    review_status: 'passed',
    generation_source: createMockGenerationSource(),
    resources: {
      slides_count: detail.slides.length,
      has_practice_guide: detail.practices.length > 0,
      test_items_count: detail.practices.length,
      has_learning_path: detail.chapters.length > 0,
      has_review_report: true,
    },
    view: {
      basicInfo,
      chapters: detail.chapters,
      chapterContents: detail.chapterContents,
      resources: detail.resources,
    },
  }
}

function toCourseSlidesResult(detail: MockCourseDetail): CourseSlidesResult {
  return {
    course_id: detail.basicInfo.id,
    current_slide_no: Math.max(1, Math.round((detail.basicInfo.progress / 100) * detail.slides.length)),
    progress: detail.basicInfo.progress,
    slides: detail.slides.map((slide, index) => ({
      slide_no: index + 1,
      title: slide.title,
      content_html: toContentHtml(slide.points),
      layout_type: slide.layout,
    })),
    view_slides: detail.slides,
  }
}

function toPracticeGuide(detail: MockCourseDetail): PracticeGuide {
  const projectPractice = detail.practices.find((practice) => practice.type === 'project')

  return {
    practice_guide_id: detail.basicInfo.id,
    title: projectPractice?.title ?? `${detail.basicInfo.title} 实操指南`,
    objective: projectPractice?.description ?? detail.basicInfo.summary,
    prerequisites: detail.chapters.slice(0, 3).map((chapter) => chapter.title),
    steps: detail.practices.map((practice) => practice.title),
    acceptance_criteria: detail.practices.flatMap(
      (practice) => practice.deliverables ?? [practice.description],
    ),
    common_errors: detail.chapterContents
      .flatMap((content) => content.keyPoints)
      .slice(0, 4)
      .map((point) => `容易忽略：${point}`),
    tasks: detail.practices,
  }
}

function toCourseTestItemsResult(detail: MockCourseDetail): CourseTestItemsResult {
  return {
    course_id: detail.basicInfo.id,
    items: detail.practices.map((practice, index) => ({
      id: index + 1,
      question_type: toQuestionType(practice.type),
      question: practice.title,
      options: toQuestionOptions(practice),
      difficulty: detail.basicInfo.difficulty,
      score: practice.type === 'project' ? 40 : 30,
    })),
  }
}

function toCourseLearningPathResult(detail: MockCourseDetail): CourseLearningPathResult {
  const currentOrNextChapter =
    detail.chapters.find((chapter) => chapter.status === 'current') ??
    detail.chapters.find((chapter) => chapter.status === 'pending') ??
    detail.chapters[0]

  return {
    path_nodes: detail.chapters.map((chapter, index) => ({
      order: index + 1,
      title: chapter.title,
      status: chapter.status,
    })),
    next_recommendation: currentOrNextChapter?.summary ?? detail.basicInfo.summary,
    generation_source: createMockGenerationSource(),
  }
}

function toCourseReviewReport(detail: MockCourseDetail): CourseReviewReport {
  return {
    review_status: 'passed',
    risk_level: 'low',
    hallucination_risk: null,
    knowledge_coverage: null,
    difficulty_match: null,
    metrics_status: 'not_measured',
    summary: `${detail.basicInfo.title} 的 mock 审核报告已通过，内容覆盖课程大纲、课件、实操与资源推荐。`,
  }
}

export function getMockCoursePackage(courseId: number): Promise<CoursePackage> {
  return resolveMock(toCoursePackage(getMockDetail(courseId)))
}

export function getMockCourseSlides(courseId: number): Promise<CourseSlidesResult> {
  return resolveMock(toCourseSlidesResult(getMockDetail(courseId)))
}

export function getMockPracticeGuide(courseId: number): Promise<PracticeGuide> {
  return resolveMock(toPracticeGuide(getMockDetail(courseId)))
}

export function getMockCourseTestItems(courseId: number): Promise<CourseTestItemsResult> {
  return resolveMock(toCourseTestItemsResult(getMockDetail(courseId)))
}

export function getMockCourseLearningPath(courseId: number): Promise<CourseLearningPathResult> {
  return resolveMock(toCourseLearningPathResult(getMockDetail(courseId)))
}

export function getMockCourseReviewReport(courseId: number): Promise<CourseReviewReport> {
  return resolveMock(toCourseReviewReport(getMockDetail(courseId)))
}

export const courseMockAdapter = {
  getMockCoursePackage,
  getMockCourseSlides,
  getMockPracticeGuide,
  getMockCourseTestItems,
  getMockCourseLearningPath,
  getMockCourseReviewReport,
}
