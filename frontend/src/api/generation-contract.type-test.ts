import type {
  GenerationAgentProgress,
  GenerationLivePreview,
  GenerationLivePreviewPage,
  GenerationRuntimeEvent,
  GenerationRuntimeSummary,
} from './generation'
import type { StageSourceSummary } from '@/types/generation-source'

type OptionalKeys<T> = {
  [Key in keyof T]-?: Record<string, never> extends Pick<T, Key> ? Key : never
}[keyof T]

type HasNoOptionalKeys<T> = OptionalKeys<T> extends never ? true : false
type Assert<Condition extends true> = Condition

export type GenerationAgentProgressHasFixedFields = Assert<
  HasNoOptionalKeys<GenerationAgentProgress>
>

export type GenerationRuntimeSummaryHasFixedFields = Assert<
  HasNoOptionalKeys<GenerationRuntimeSummary>
>

export type GenerationRuntimeEventHasFixedFields = Assert<
  HasNoOptionalKeys<GenerationRuntimeEvent>
>

export type StageSourceSummaryHasFixedFields = Assert<
  HasNoOptionalKeys<StageSourceSummary>
>

// Phase 1.4/3.x live-preview contract: the required core must stay fixed.
export type LivePreviewCoreFieldsFixed = Assert<
  'task_id' extends keyof GenerationLivePreview
    ? 'available' extends keyof GenerationLivePreview
      ? 'pages' extends keyof GenerationLivePreview
        ? true
        : false
      : false
    : false
>
export type LivePreviewPageHasFixedFields = Assert<
  HasNoOptionalKeys<GenerationLivePreviewPage>
>
export type EarlyPublishFieldKnown = Assert<
  'early_publish_course_id' extends keyof GenerationTaskLike ? true : false
>
interface GenerationTaskLike {
  early_publish_course_id?: number | null
}
