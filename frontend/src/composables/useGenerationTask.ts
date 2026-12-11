import { computed, ref, type Ref } from 'vue'
import { useCourseGenerationStore } from '@/stores/courseGeneration'
import {
  cancelGenerationTask,
  createGenerationTask,
  getGenerationAgentProgress,
  getGenerationTask,
  getGenerationTaskEvents,
  getGenerationTaskResult,
  resumeGenerationTask,
  type GenerationAgentProgressResult,
  type GenerationOptions,
  type GenerationRuntimeEvent,
  type GenerationRuntimeEventsResult,
  type GenerationTask,
  type GenerationTaskResult,
} from '@/api/generation'
import { createGenerationIdempotencyKey } from '@/api/generation-idempotency'
import {
  confirmGoal,
  recognizeGoal,
  submitGoalClarification,
  type ConfirmGoalResult,
  type RecognizeGoalResult,
  type SubmitClarificationPayload,
  type SubmitClarificationResult,
} from '@/api/goals'
import type {
  GenerationFailurePublicV1,
  GenerationStageCode,
} from '@/types/generation-source'

type RequestOptions = { signal?: AbortSignal; idempotencyKey?: string }
type TaskSnapshot = Partial<GenerationTask> & Pick<GenerationTask, 'task_id' | 'status' | 'current_stage' | 'progress'>
type TaskResult = Partial<GenerationTaskResult> & Pick<GenerationTaskResult, 'task_id' | 'status' | 'course_id' | 'course_title'>
type CreatedTask = {
  task_id: number
  status?: string
  current_stage?: GenerationStageCode
}
type RecognizedGoal = Pick<
  RecognizeGoalResult,
  'learning_goal_id' | 'clarification_needed' | 'clarification_questions'
>

export type GenerationUserActionCode =
  | 'provide_clarification'
  | 'knowledge_insufficient'
  | 'check_recent_tasks'
  | 'login_again'
  | 'permission_denied'
  | 'task_not_found'
  | 'retry_polling'
  | 'generation_failed'
  | 'generation_cancelled'
  | 'request_conflict'
  | 'request_failed'
  | 'task_state_conflict'
  | 'offline_paused'
  | 'resume_failed'
  | 'invalid_task'

export interface GenerationUserAction {
  code: GenerationUserActionCode
  message: string
  retryable?: boolean
}

export interface GenerationSubmitRequest {
  rawInput: string
  clarificationAnswers?: Record<string, string>
  generationOptions: GenerationOptions
}

export interface PendingClarification {
  goalId: number
  questions: string[]
  generationOptions: GenerationOptions
}

export interface GenerationControllerDependencies {
  recognizeGoal: (payload: { raw_input: string }, options?: RequestOptions) => Promise<RecognizedGoal>
  submitClarification: (
    goalId: number,
    payload: SubmitClarificationPayload,
    options?: RequestOptions,
  ) => Promise<SubmitClarificationResult>
  confirmGoal: (goalId: number, options?: RequestOptions) => Promise<ConfirmGoalResult>
  createTask: (
    payload: { learning_goal_id: number; generation_options: GenerationOptions },
    options?: RequestOptions,
  ) => Promise<CreatedTask>
  getTask: (taskId: number, options?: RequestOptions) => Promise<TaskSnapshot>
  getProgress: (taskId: number, options?: RequestOptions) => Promise<GenerationAgentProgressResult>
  getEvents: (
    taskId: number,
    afterEventId?: number,
    options?: RequestOptions,
  ) => Promise<GenerationRuntimeEventsResult>
  getResult: (taskId: number, options?: RequestOptions) => Promise<TaskResult>
  resumeTask: (taskId: number, options?: RequestOptions) => Promise<TaskSnapshot>
  cancelTask: (taskId: number, options?: RequestOptions) => Promise<TaskSnapshot>
  wait: (milliseconds: number) => Promise<void>
}

export interface UseGenerationTaskOptions {
  routeTaskId: Ref<string | number | undefined>
  navigateToTask?: (taskId: number) => unknown | Promise<unknown>
  pollBaseMs?: number
  pollMaxMs?: number
  maxPollFailures?: number
  monitorBrowserLifecycle?: boolean
}

export type GenerationStopReason =
  | 'manual'
  | 'offline'
  | 'hidden'
  | 'route-change'
  | 'unmount'
  | 'auth-invalidated'
  | 'terminal'

interface PollingSession {
  taskId: number
  controller: AbortController
  stopped: boolean
  promise: Promise<void>
}

type MutationOperation = 'recognize' | 'clarification' | 'confirm' | 'create'
type RequestOperation = MutationOperation | 'cancel'

interface GoalMutationSession {
  controller: AbortController
  operation: MutationOperation
  routeIdentity: string | number | undefined
  stopped: boolean
}

interface CancelSession {
  taskId: number
  controller: AbortController
  stopped: boolean
  promise: Promise<void>
}

interface ResumeSession {
  taskId: number
  controller: AbortController
  stopped: boolean
  promise: Promise<void>
}

interface PendingTaskCreation {
  contractVersion: 'generation.create.retry.v1'
  idempotencyKey: string
  payload: {
    learning_goal_id: number
    generation_options: GenerationOptions
  }
}

const PENDING_CREATION_STORAGE_KEY = 'eduagent.generation.pending-create.v1'

const defaultDependencies: GenerationControllerDependencies = {
  recognizeGoal,
  submitClarification: submitGoalClarification,
  confirmGoal,
  createTask: createGenerationTask,
  getTask: getGenerationTask,
  getProgress: getGenerationAgentProgress,
  getEvents: getGenerationTaskEvents,
  getResult: getGenerationTaskResult,
  resumeTask: resumeGenerationTask,
  cancelTask: cancelGenerationTask,
  wait: (milliseconds) => new Promise((resolve) => window.setTimeout(resolve, milliseconds)),
}

export function useGenerationTask(
  options: UseGenerationTaskOptions,
  dependencies: GenerationControllerDependencies = defaultDependencies,
) {
  const task = ref<TaskSnapshot | null>(null)
  const progress = ref<GenerationAgentProgressResult | null>(null)
  const events = ref<GenerationRuntimeEvent[]>([])
  const result = ref<TaskResult | null>(null)
  const isPolling = ref(false)
  const isSubmitting = ref(false)
  const isCancelling = ref(false)
  const isResuming = ref(false)
  const isOffline = ref(isNavigatorOffline())
  const isPageVisible = ref(isDocumentVisible())
  const userAction = ref<GenerationUserAction | null>(null)
  const pendingClarification = ref<PendingClarification | null>(null)
  const pendingCreation = ref<PendingTaskCreation | null>(readPendingCreation())
  const courseGenStore = useCourseGenerationStore()

  const sourceSummary = computed(() => {
    const routeTaskId = parseTaskId(options.routeTaskId.value)
    if (typeof routeTaskId !== 'number') return null
    if (result.value?.task_id === routeTaskId) {
      return result.value.generation_source ?? null
    }
    if (task.value?.task_id === routeTaskId) {
      return task.value.generation_source ?? null
    }
    return null
  })

  const pollBaseMs = Math.max(1, options.pollBaseMs ?? 1000)
  const pollMaxMs = Math.max(pollBaseMs, options.pollMaxMs ?? 5000)
  const maxPollFailures = Math.max(0, options.maxPollFailures ?? 3)
  let submitPromise: Promise<CreatedTask | undefined> | undefined
  let activeSession: PollingSession | undefined
  let activeMutation: GoalMutationSession | undefined
  let activeCancel: CancelSession | undefined
  let activeResume: ResumeSession | undefined
  let eventCursor = 0
  let eventsSupported = true
  let lifecycleListenersAttached = false

  if (options.monitorBrowserLifecycle ?? dependencies === defaultDependencies) {
    attachLifecycleListeners()
  }

  function submitGoal(request: GenerationSubmitRequest) {
    if (submitPromise) return submitPromise
    const mutation = startGoalMutation('recognize')
    const promise = runSubmit(request, mutation)
      .catch((error) => handleGoalMutationError(mutation, error))
      .finally(() => finishGoalMutation(mutation))
    submitPromise = promise
    return promise
  }

  async function runSubmit(
    request: GenerationSubmitRequest,
    mutation: GoalMutationSession,
  ) {
    const rawInput = request.rawInput.trim()
    if (!rawInput) return undefined
    isSubmitting.value = true
    userAction.value = null
    pendingClarification.value = null
    const requestOptions = { signal: mutation.controller.signal }
    const recognized = await managedRequest(
      mutation,
      'recognize',
      dependencies.recognizeGoal({ raw_input: rawInput }, requestOptions),
    )
    if (!isCurrentGoalMutation(mutation)) return undefined

    if (
      recognized.clarification_needed
      && !hasClarificationAnswers(recognized.clarification_questions, request.clarificationAnswers)
    ) {
      pendingClarification.value = {
        goalId: recognized.learning_goal_id,
        questions: recognized.clarification_questions,
        generationOptions: request.generationOptions,
      }
      userAction.value = {
        code: 'provide_clarification',
        message: '请补充以下信息后再创建生成任务。',
      }
      return undefined
    }

    return finishGoalSequence(
      recognized.learning_goal_id,
      request.generationOptions,
      recognized.clarification_needed ? request.clarificationAnswers : undefined,
      requestOptions,
      mutation,
    )
  }

  function continueAfterClarification(answers: Record<string, string>) {
    const pending = pendingClarification.value
    if (!pending || submitPromise) return submitPromise ?? Promise.resolve(undefined)
    isSubmitting.value = true
    userAction.value = null
    const mutation = startGoalMutation('clarification')
    const promise = finishGoalSequence(
      pending.goalId,
      pending.generationOptions,
      answers,
      { signal: mutation.controller.signal },
      mutation,
    )
      .catch((error) => handleGoalMutationError(mutation, error))
      .finally(() => finishGoalMutation(mutation))
    submitPromise = promise
    return promise
  }

  function dismissClarification() {
    if (isSubmitting.value) return
    pendingClarification.value = null
    if (userAction.value?.code === 'provide_clarification') {
      userAction.value = null
    }
  }

  async function finishGoalSequence(
    goalId: number,
    generationOptions: GenerationOptions,
    clarificationAnswers: Record<string, string> | undefined,
    requestOptions: RequestOptions,
    mutation: GoalMutationSession,
  ) {
    if (clarificationAnswers) {
      await managedRequest(
        mutation,
        'clarification',
        dependencies.submitClarification(
          goalId,
          { answers: clarificationAnswers },
          requestOptions,
        ),
      )
      if (!isCurrentGoalMutation(mutation)) return undefined
    }
    await managedRequest(
      mutation,
      'confirm',
      dependencies.confirmGoal(goalId, requestOptions),
    )
    if (!isCurrentGoalMutation(mutation)) return undefined

    const creation = createPendingTaskCreation({
      learning_goal_id: goalId,
      generation_options: generationOptions,
    })
    pendingCreation.value = creation
    writePendingCreation(creation)
    const created = await managedRequest(
      mutation,
      'create',
      dependencies.createTask(
        creation.payload,
        {
          ...requestOptions,
          idempotencyKey: creation.idempotencyKey,
        },
      ),
    )
    if (!isCurrentGoalMutation(mutation)) return undefined

    clearPendingCreation(creation.idempotencyKey)
    pendingClarification.value = null
    courseGenStore.setLastActiveTask(created.task_id, created.status ?? 'created')
    await options.navigateToTask?.(created.task_id)
    return created
  }

  function startGoalMutation(operation: MutationOperation) {
    if (activeMutation) stopGoalMutation(activeMutation)
    const mutation: GoalMutationSession = {
      controller: new AbortController(),
      operation,
      routeIdentity: options.routeTaskId.value,
      stopped: false,
    }
    activeMutation = mutation
    return mutation
  }

  async function managedRequest<T>(
    mutation: GoalMutationSession,
    operation: MutationOperation,
    request: Promise<T>,
  ) {
    mutation.operation = operation
    return abortable(request, mutation.controller.signal)
  }

  function isCurrentGoalMutation(mutation: GoalMutationSession) {
    return activeMutation === mutation
      && !mutation.stopped
      && options.routeTaskId.value === mutation.routeIdentity
  }

  function stopGoalMutation(mutation: GoalMutationSession) {
    mutation.stopped = true
    if (!mutation.controller.signal.aborted) mutation.controller.abort()
  }

  function stopActiveGoalMutation() {
    if (activeMutation) stopGoalMutation(activeMutation)
  }

  function finishGoalMutation(mutation: GoalMutationSession) {
    if (activeMutation === mutation) activeMutation = undefined
    isSubmitting.value = false
    submitPromise = undefined
  }

  function handleGoalMutationError(mutation: GoalMutationSession, error: unknown) {
    if (isAbortError(error) || !isCurrentGoalMutation(mutation)) return undefined
    if (mutation.operation === 'create' && statusOf(error) === 409) {
      const idempotencyKey = pendingCreation.value?.idempotencyKey
      if (idempotencyKey) clearPendingCreation(idempotencyKey)
    }
    userAction.value = mutationErrorAction(mutation.operation, error)
    if (statusOf(error) === 401) {
      stopActiveSession('auth-invalidated')
      stopActiveCancel()
    }
    stopGoalMutation(mutation)
    return undefined
  }

  function retry() {
    if (pendingCreation.value && userAction.value?.code === 'check_recent_tasks') {
      return retryPendingTaskCreation()
    }
    return retryPolling()
  }

  function retryPendingTaskCreation() {
    const creation = pendingCreation.value ?? readPendingCreation()
    if (!creation || submitPromise) return submitPromise ?? Promise.resolve(undefined)
    pendingCreation.value = creation
    isSubmitting.value = true
    userAction.value = null
    const mutation = startGoalMutation('create')
    const promise = managedRequest(
      mutation,
      'create',
      dependencies.createTask(creation.payload, {
        signal: mutation.controller.signal,
        idempotencyKey: creation.idempotencyKey,
      }),
    )
      .then(async (created) => {
        if (!isCurrentGoalMutation(mutation)) return undefined
        clearPendingCreation(creation.idempotencyKey)
        courseGenStore.setLastActiveTask(created.task_id, created.status ?? 'created')
        await options.navigateToTask?.(created.task_id)
        return created
      })
      .catch((error) => handleGoalMutationError(mutation, error))
      .finally(() => finishGoalMutation(mutation))
    submitPromise = promise
    return promise
  }

  function restoreFromRoute(initialAction?: GenerationUserAction) {
    if (activeMutation && options.routeTaskId.value !== activeMutation.routeIdentity) {
      stopGoalMutation(activeMutation)
    }
    const taskId = parseTaskId(options.routeTaskId.value)
    if (activeCancel && taskId !== activeCancel.taskId) {
      stopCancelSession(activeCancel)
    }
    if (activeResume && taskId !== activeResume.taskId) {
      stopResumeSession(activeResume)
    }
    if (taskId === null) {
      stopActiveSession('route-change')
      clearRouteState()
      restorePendingCreationAction()
      return Promise.resolve()
    }
    if (taskId === undefined) {
      stopActiveSession('route-change')
      clearRouteState()
      userAction.value = {
        code: 'invalid_task',
        message: '任务地址无效，请从课程生成页重新开始。',
      }
      return Promise.resolve()
    }

    if (isOffline.value) {
      stopActiveSession('offline')
      userAction.value = offlinePausedAction()
      return Promise.resolve()
    }
    if (!isPageVisible.value) {
      stopActiveSession('hidden')
      return Promise.resolve()
    }

    const current = activeSession
    if (current && current.taskId === taskId && !current.stopped) {
      if (initialAction) userAction.value = initialAction
      return current.promise
    }

    const sameTask = task.value?.task_id === taskId
    const predecessor = current?.promise.catch(() => undefined)
    if (current) stopSession(current, 'route-change')
    if (!sameTask) {
      clearRouteState()
    }
    if (initialAction) userAction.value = initialAction

    const session: PollingSession = {
      taskId,
      controller: new AbortController(),
      stopped: false,
      promise: Promise.resolve(),
    }
    activeSession = session
    session.promise = (predecessor ?? Promise.resolve())
      .then(async () => {
        if (!isCurrentSession(session)) return
        await runPolling(session, initialAction)
      })
      .finally(() => {
        if (activeSession === session) {
          activeSession = undefined
          isPolling.value = false
        }
      })
    return session.promise
  }

  async function runPolling(
    session: PollingSession,
    initialAction?: GenerationUserAction,
  ) {
    const taskId = session.taskId
    const requestOptions = { signal: session.controller.signal }
    isPolling.value = true
    userAction.value = initialAction ?? null
    let consecutiveFailures = 0

    while (isCurrentSession(session)) {
      try {
        const snapshot = await dependencies.getTask(taskId, requestOptions)
        if (!isCurrentSession(session)) return
        task.value = snapshot
        // 同步到全局 store，用于导航跳转等跨页面场景
        if (snapshot.status === 'created' || snapshot.status === 'running') {
          courseGenStore.setLastActiveTask(snapshot.task_id, snapshot.status)
        } else {
          courseGenStore.clearLastActiveTask()
        }
        await refreshEvents(session, requestOptions)
        if (!isCurrentSession(session)) return

        if (snapshot.knowledge_gap?.blocks_learning === true) {
          userAction.value = {
            code: 'knowledge_insufficient',
            message: '当前知识依据不足，本次未生成可直接学习的正式课程。',
          }
          stopSession(session, 'terminal')
          return
        }

        if (snapshot.status === 'created' || snapshot.status === 'running') {
          const latestProgress = await dependencies.getProgress(taskId, requestOptions)
          if (!isCurrentSession(session)) return
          progress.value = latestProgress
          consecutiveFailures = 0
          await abortable(dependencies.wait(pollBaseMs), session.controller.signal)
          if (!isCurrentSession(session)) return
          continue
        }

        if (snapshot.status === 'completed') {
          try {
            const finalProgress = await dependencies.getProgress(taskId, requestOptions)
            if (!isCurrentSession(session)) return
            progress.value = finalProgress
          } catch (error) {
            if (isAbortError(error) || !isCurrentSession(session)) return
          }
          if (!isCurrentSession(session)) return

          try {
            const finalResult = await dependencies.getResult(taskId, requestOptions)
            if (!isCurrentSession(session)) return
            result.value = finalResult
            userAction.value = null
            stopSession(session, 'terminal')
          } catch (error) {
            if (isAbortError(error) || !isCurrentSession(session)) return
            handleCompletedResultError(session, error)
          }
          return
        }

        try {
          const finalProgress = await dependencies.getProgress(taskId, requestOptions)
          if (!isCurrentSession(session)) return
          progress.value = finalProgress
        } catch (error) {
          if (isAbortError(error) || !isCurrentSession(session)) return
        }
        if (!isCurrentSession(session)) return
        userAction.value = snapshot.status === 'cancelled'
          ? {
              code: 'generation_cancelled',
              message: '任务已取消。你可以修改目标后重新创建任务。',
            }
          : failedTaskAction(snapshot)
        stopSession(session, 'terminal')
        return
      } catch (error) {
        if (isAbortError(error) || !isCurrentSession(session)) return
        const status = statusOf(error)
        if (status === 401) {
          userAction.value = { code: 'login_again', message: '登录已失效，请重新登录后返回此任务。' }
          stopSession(session, 'auth-invalidated')
          return
        }
        if (status === 403) {
          userAction.value = { code: 'permission_denied', message: '你没有权限查看此生成任务。' }
          stopSession(session, 'terminal')
          return
        }
        if (status === 404) {
          userAction.value = { code: 'task_not_found', message: '任务不存在或当前账号无法访问。' }
          stopSession(session, 'terminal')
          return
        }
        if (status >= 500 || status === 0) {
          consecutiveFailures += 1
          if (consecutiveFailures <= maxPollFailures) {
            const delay = Math.min(
              pollBaseMs * 2 ** (consecutiveFailures - 1),
              pollMaxMs,
            )
            await abortable(dependencies.wait(delay), session.controller.signal)
            if (!isCurrentSession(session)) return
            continue
          }
          userAction.value = {
            code: 'retry_polling',
            message: '服务暂时不可用，自动重试已停止。请稍后手动重试。',
            retryable: true,
          }
          stopSession(session, 'manual')
          return
        }
        userAction.value = {
          code: 'retry_polling',
          message: error instanceof Error ? error.message : '读取任务状态失败。',
          retryable: true,
        }
        stopSession(session, 'manual')
        return
      }
    }
  }

  async function refreshEvents(
    session: PollingSession,
    requestOptions: RequestOptions,
  ) {
    if (!eventsSupported) return
    try {
      let pageCount = 0
      let hasMore = false
      do {
        const previousCursor = eventCursor
        const page = await dependencies.getEvents(session.taskId, eventCursor, requestOptions)
        if (!isCurrentSession(session)) return
        appendRuntimeEvents(page)
        hasMore = page.has_more && eventCursor > previousCursor
        pageCount += 1
      } while (hasMore && pageCount < 10)
    } catch (error) {
      if (isAbortError(error)) throw error
      if (statusOf(error) === 404) eventsSupported = false
    }
  }

  function appendRuntimeEvents(page: GenerationRuntimeEventsResult) {
    const knownIds = new Set(events.value.map((event) => event.event_id))
    const nextEvents = page.events
      .filter((event) => !knownIds.has(event.event_id))
      .sort((left, right) => left.event_id - right.event_id)
    if (nextEvents.length > 0) {
      events.value = [...events.value, ...nextEvents].slice(-200)
    }
    eventCursor = Math.max(
      eventCursor,
      page.next_after_event_id,
      ...page.events.map((event) => event.event_id),
    )
  }

  function resume() {
    const taskId = parseTaskId(options.routeTaskId.value)
    if (
      typeof taskId !== 'number'
      || taskId < 1
      || !task.value?.runtime?.can_resume
    ) {
      return Promise.resolve(undefined)
    }
    if (activeResume && !activeResume.stopped) {
      if (activeResume.taskId === taskId) return activeResume.promise
      stopResumeSession(activeResume)
    }

    const resumeSession: ResumeSession = {
      taskId,
      controller: new AbortController(),
      stopped: false,
      promise: Promise.resolve(),
    }
    activeResume = resumeSession
    isResuming.value = true
    resumeSession.promise = runResume(resumeSession).finally(() => {
      if (activeResume === resumeSession) {
        activeResume = undefined
        isResuming.value = false
      }
    })
    return resumeSession.promise
  }

  async function runResume(resumeSession: ResumeSession) {
    try {
      const resumed = await abortable(
        dependencies.resumeTask(resumeSession.taskId, {
          signal: resumeSession.controller.signal,
        }),
        resumeSession.controller.signal,
      )
      if (!isCurrentResume(resumeSession)) return
      task.value = resumed
      userAction.value = null
      courseGenStore.setLastActiveTask(resumed.task_id, resumed.status)
      if (!activeSession || activeSession.stopped) {
        void restoreFromRoute().catch(() => undefined)
      }
    } catch (error) {
      if (isAbortError(error) || !isCurrentResume(resumeSession)) return
      if (statusOf(error) === 409) {
        userAction.value = {
          code: 'task_state_conflict',
          message: '任务状态已经变化，未重复调度；正在刷新当前状态。',
        }
        if (!activeSession || activeSession.stopped) {
          void restoreFromRoute(userAction.value).catch(() => undefined)
        }
        return
      }
      userAction.value = {
        code: 'resume_failed',
        message: statusOf(error) === 401
          ? '登录已失效，请重新登录后再恢复任务。'
          : '任务重新调度失败，请刷新状态后重试。',
        retryable: statusOf(error) !== 401,
      }
    }
  }

  function isCurrentResume(resumeSession: ResumeSession) {
    return activeResume === resumeSession
      && !resumeSession.stopped
      && parseTaskId(options.routeTaskId.value) === resumeSession.taskId
  }

  function stopResumeSession(resumeSession: ResumeSession) {
    resumeSession.stopped = true
    if (!resumeSession.controller.signal.aborted) resumeSession.controller.abort()
  }

  function stopActiveResume() {
    if (activeResume) stopResumeSession(activeResume)
  }

  function cancel() {
    const taskId = parseTaskId(options.routeTaskId.value)
    if (typeof taskId !== 'number' || taskId < 1) return Promise.resolve(undefined)
    if (activeCancel && !activeCancel.stopped) {
      if (activeCancel.taskId === taskId) return activeCancel.promise
      stopCancelSession(activeCancel)
    }

    const cancelSession: CancelSession = {
      taskId,
      controller: new AbortController(),
      stopped: false,
      promise: Promise.resolve(),
    }
    activeCancel = cancelSession
    isCancelling.value = true
    cancelSession.promise = runCancel(cancelSession).finally(() => {
      if (activeCancel === cancelSession) {
        activeCancel = undefined
        isCancelling.value = false
      }
    })
    return cancelSession.promise
  }

  async function runCancel(cancelSession: CancelSession) {
    let cancelled: TaskSnapshot
    try {
      cancelled = await abortable(
        dependencies.cancelTask(cancelSession.taskId, {
          signal: cancelSession.controller.signal,
        }),
        cancelSession.controller.signal,
      )
    } catch (error) {
      if (isAbortError(error) || !isCurrentCancel(cancelSession)) return
      if (statusOf(error) === 409) {
        handleCancelConflict(cancelSession)
        return
      }
      userAction.value = mutationErrorAction('cancel', error)
      if (statusOf(error) === 401) {
        stopActiveSession('auth-invalidated')
        stopActiveGoalMutation()
      }
      stopCancelSession(cancelSession)
      return
    }

    if (!isCurrentCancel(cancelSession)) return
    if (cancelled.status !== 'cancelled') {
      task.value = cancelled
      handleCancelConflict(cancelSession)
      return
    }

    task.value = cancelled
    userAction.value = {
      code: 'generation_cancelled',
      message: '任务已取消。你可以修改目标后重新创建任务。',
    }
    courseGenStore.clearLastActiveTask()
    if (activeSession) stopSession(activeSession, 'terminal')
    else {
      stopActiveGoalMutation()
      stopActiveResume()
    }
  }

  function isCurrentCancel(cancelSession: CancelSession) {
    return activeCancel === cancelSession
      && !cancelSession.stopped
      && parseTaskId(options.routeTaskId.value) === cancelSession.taskId
  }

  function stopCancelSession(cancelSession: CancelSession) {
    cancelSession.stopped = true
    if (!cancelSession.controller.signal.aborted) cancelSession.controller.abort()
  }

  function stopActiveCancel() {
    if (activeCancel) stopCancelSession(activeCancel)
  }

  function handleCancelConflict(cancelSession: CancelSession) {
    if (!isCurrentCancel(cancelSession)) return
    const conflictAction: GenerationUserAction = {
      code: 'task_state_conflict',
      message: '任务状态已经变化，取消未生效；正在刷新最终状态。',
    }
    userAction.value = conflictAction
    const polling = restoreFromRoute(conflictAction)
    void polling.catch(() => undefined)
  }

  function stop(reason: GenerationStopReason) {
    stopActiveSession(reason)
    if (reason !== 'manual') {
      stopActiveGoalMutation()
      stopActiveCancel()
      stopActiveResume()
    }
    if (reason === 'route-change') clearRouteState()
    if (reason === 'unmount') detachLifecycleListeners()
  }

  function retryPolling() {
    userAction.value = null
    return restoreFromRoute()
  }

  function isCurrentSession(session: PollingSession) {
    return activeSession === session
      && !session.stopped
      && parseTaskId(options.routeTaskId.value) === session.taskId
  }

  function stopSession(session: PollingSession, reason: GenerationStopReason) {
    session.stopped = true
    if (activeSession === session) isPolling.value = false
    if (reason !== 'manual' && !session.controller.signal.aborted) {
      session.controller.abort()
    }
    if (reason === 'terminal' || reason === 'auth-invalidated') {
      stopActiveGoalMutation()
      stopActiveCancel()
      stopActiveResume()
    }
  }

  function stopActiveSession(reason: GenerationStopReason) {
    if (activeSession) stopSession(activeSession, reason)
    else isPolling.value = false
  }

  function clearRouteState() {
    task.value = null
    progress.value = null
    events.value = []
    result.value = null
    userAction.value = null
    pendingClarification.value = null
    eventCursor = 0
    eventsSupported = true
  }

  function handleCompletedResultError(session: PollingSession, error: unknown) {
    const status = statusOf(error)
    if (status === 401) {
      userAction.value = { code: 'login_again', message: '登录已失效，请重新登录后返回此任务。' }
      stopSession(session, 'auth-invalidated')
      return
    }
    if (status === 403) {
      userAction.value = { code: 'permission_denied', message: '你没有权限查看此生成任务。' }
      stopSession(session, 'terminal')
      return
    }
    if (status === 404) {
      userAction.value = { code: 'task_not_found', message: '任务结果不存在或当前账号无法访问。' }
      stopSession(session, 'terminal')
      return
    }
    userAction.value = {
      code: 'retry_polling',
      message: '任务已完成，但结果读取失败。请手动重试。',
      retryable: true,
    }
    stopSession(session, 'manual')
  }

  function restorePendingCreationAction() {
    const stored = pendingCreation.value ?? readPendingCreation()
    if (!stored) return
    pendingCreation.value = stored
    userAction.value = {
      code: 'check_recent_tasks',
      message: '上一次创建请求的结果尚未确认。可以使用同一个幂等键安全重试，不会重复创建课程任务。',
      retryable: true,
    }
  }

  function clearPendingCreation(idempotencyKey: string) {
    if (pendingCreation.value?.idempotencyKey !== idempotencyKey) return
    pendingCreation.value = null
    removePendingCreation()
  }

  function attachLifecycleListeners() {
    if (lifecycleListenersAttached || typeof window === 'undefined') return
    window.addEventListener('offline', handleOffline)
    window.addEventListener('online', handleOnline)
    if (typeof document !== 'undefined') {
      document.addEventListener('visibilitychange', handleVisibilityChange)
    }
    lifecycleListenersAttached = true
  }

  function detachLifecycleListeners() {
    if (!lifecycleListenersAttached || typeof window === 'undefined') return
    window.removeEventListener('offline', handleOffline)
    window.removeEventListener('online', handleOnline)
    if (typeof document !== 'undefined') {
      document.removeEventListener('visibilitychange', handleVisibilityChange)
    }
    lifecycleListenersAttached = false
  }

  function handleOffline() {
    isOffline.value = true
    stopActiveSession('offline')
    if (typeof parseTaskId(options.routeTaskId.value) === 'number') {
      userAction.value = offlinePausedAction()
    }
  }

  function handleOnline() {
    isOffline.value = false
    if (!isPageVisible.value) return
    if (userAction.value?.code === 'offline_paused') userAction.value = null
    resumeClientPolling()
  }

  function handleVisibilityChange() {
    isPageVisible.value = isDocumentVisible()
    if (!isPageVisible.value) {
      stopActiveSession('hidden')
      return
    }
    if (!isOffline.value) resumeClientPolling()
  }

  function resumeClientPolling() {
    const taskId = parseTaskId(options.routeTaskId.value)
    if (typeof taskId !== 'number') return
    if (task.value && !['created', 'running'].includes(task.value.status)) return
    void restoreFromRoute().catch(() => undefined)
  }

  return {
    task,
    progress,
    events,
    result,
    sourceSummary,
    isPolling,
    isSubmitting,
    isCancelling,
    isResuming,
    isOffline,
    isPageVisible,
    userAction,
    pendingClarification,
    submitGoal,
    continueAfterClarification,
    dismissClarification,
    restoreFromRoute,
    retry,
    retryPolling,
    resume,
    cancel,
    stop,
  }
}

function isNavigatorOffline() {
  return typeof navigator !== 'undefined' && navigator.onLine === false
}

function isDocumentVisible() {
  return typeof document === 'undefined' || document.visibilityState !== 'hidden'
}

function offlinePausedAction(): GenerationUserAction {
  return {
    code: 'offline_paused',
    message: '网络已断开，任务仍保存在服务端；状态刷新已暂停，联网后会自动恢复。',
    retryable: false,
  }
}

function createPendingTaskCreation(
  payload: PendingTaskCreation['payload'],
): PendingTaskCreation {
  return {
    contractVersion: 'generation.create.retry.v1',
    idempotencyKey: createGenerationIdempotencyKey(),
    payload,
  }
}

function readPendingCreation(): PendingTaskCreation | null {
  if (typeof sessionStorage === 'undefined') return null
  try {
    const parsed = JSON.parse(
      sessionStorage.getItem(PENDING_CREATION_STORAGE_KEY) ?? 'null',
    ) as unknown
    if (!isPendingTaskCreation(parsed)) return null
    return parsed
  } catch {
    return null
  }
}

function writePendingCreation(creation: PendingTaskCreation) {
  if (typeof sessionStorage === 'undefined') return
  try {
    sessionStorage.setItem(PENDING_CREATION_STORAGE_KEY, JSON.stringify(creation))
  } catch {
    // A blocked session store does not weaken the in-memory idempotency guarantee.
  }
}

function removePendingCreation() {
  if (typeof sessionStorage === 'undefined') return
  try {
    sessionStorage.removeItem(PENDING_CREATION_STORAGE_KEY)
  } catch {
    // Ignore blocked storage; the successful server response is authoritative.
  }
}

function isPendingTaskCreation(value: unknown): value is PendingTaskCreation {
  if (!value || typeof value !== 'object') return false
  const creation = value as Record<string, unknown>
  const payload = creation.payload
  if (!payload || typeof payload !== 'object') return false
  const typedPayload = payload as Record<string, unknown>
  const goalId = typedPayload.learning_goal_id
  const generationOptions = typedPayload.generation_options
  if (!Number.isInteger(goalId) || Number(goalId) < 1) return false
  if (!generationOptions || typeof generationOptions !== 'object') return false
  const requiredFlags = [
    'need_courseware',
    'need_practice_guide',
    'need_test_items',
    'need_learning_path',
    'need_review_report',
  ]
  return creation.contractVersion === 'generation.create.retry.v1'
    && typeof creation.idempotencyKey === 'string'
    && creation.idempotencyKey.length >= 16
    && requiredFlags.every(
      (flag) => typeof (generationOptions as Record<string, unknown>)[flag] === 'boolean',
    )
}

function parseTaskId(value: string | number | undefined): number | null | undefined {
  if (value === undefined || value === '' || value === 0 || value === '0') return null
  const parsed = typeof value === 'number' ? value : Number(value)
  return Number.isInteger(parsed) && parsed > 0 ? parsed : undefined
}

function hasClarificationAnswers(
  questions: string[],
  answers: Record<string, string> | undefined,
) {
  if (!questions.length) return true
  return questions.every((question) => Boolean(answers?.[question]?.trim()))
}

function statusOf(error: unknown) {
  if (!error || typeof error !== 'object') return 0
  const status = Reflect.get(error, 'status')
  return typeof status === 'number' ? status : 0
}

function isAbortError(error: unknown) {
  if (!error || typeof error !== 'object') return false
  return Reflect.get(error, 'name') === 'AbortError'
    || Reflect.get(error, 'apiCode') === 'ERR_CANCELED'
}

function abortable<T>(request: Promise<T>, signal: AbortSignal): Promise<T> {
  if (signal.aborted) return Promise.reject(createAbortError())
  return new Promise<T>((resolve, reject) => {
    const onAbort = () => {
      cleanup()
      reject(createAbortError())
    }
    const cleanup = () => signal.removeEventListener('abort', onAbort)
    signal.addEventListener('abort', onAbort, { once: true })
    request.then(
      (value) => {
        cleanup()
        resolve(value)
      },
      (error) => {
        cleanup()
        reject(error)
      },
    )
  })
}

function createAbortError() {
  return Object.assign(new Error('Request aborted'), { name: 'AbortError' })
}

function mutationErrorAction(
  operation: RequestOperation,
  error: unknown,
): GenerationUserAction {
  const status = statusOf(error)
  if (status === 401) {
    return { code: 'login_again', message: '登录已失效，请重新登录后再继续。' }
  }
  if (status === 403) {
    return { code: 'permission_denied', message: '你没有权限执行此操作。' }
  }
  if (status === 404) {
    return { code: 'task_not_found', message: '学习目标或生成任务不存在，请刷新后重试。' }
  }
  if (status === 409) {
    return { code: 'request_conflict', message: '目标状态已经变化，请刷新后重新提交。' }
  }
  if (operation === 'create' && (status === 0 || status >= 500)) {
    return {
      code: 'check_recent_tasks',
      message: '任务创建结果不确定。可以使用同一个幂等键安全重试；若服务端已创建，将返回原任务。',
      retryable: true,
    }
  }
  return {
    code: 'request_failed',
    message: '请求未完成。请检查网络和服务状态后手动重试，页面不会自动重复提交。',
  }
}

function failedTaskAction(snapshot: TaskSnapshot): GenerationUserAction {
  if (snapshot.failure) return publicFailureAction(snapshot.failure)

  const errorCode = snapshot.generation_source?.error_code
  if (errorCode === 'partial_output_incomplete') {
    return {
      code: 'generation_failed',
      message: '生成的内容不完整，课程未发布。这通常因为知识库信息不足导致，或者内容在多次修正后仍未能通过质量检查。请确认知识库配置正确后，调整学习目标重新生成。',
    }
  }
  if (errorCode === 'provider_requests_budget_exceeded') {
    return {
      code: 'generation_failed',
      message: '本次生成已达到安全预算，课程未发布。请缩小学习目标后创建新的任务。',
    }
  }
  if (errorCode === 'runtime_budget_exceeded') {
    return {
      code: 'generation_failed',
      message: '本次生成已达到最长运行时间，课程未发布。请缩小学习目标后创建新的任务。',
    }
  }
  if (errorCode === 'model_repairs_budget_exceeded') {
    return {
      code: 'generation_failed',
      message: '模型输出未通过结构校验，课程未发布。请调整学习目标后创建新的任务。',
    }
  }
  return {
    code: 'generation_failed',
    message: '生成失败，课程未发布。请查看阶段状态并调整学习目标后创建新的任务。',
  }
}

function publicFailureAction(failure: GenerationFailurePublicV1): GenerationUserAction {
  const stage = failureStageLabel(failure.stage_code)
  const reason = failureReasonLabel(failure.reason_code)
  const rollback = failure.rollback_completed
    ? '不合格产物已回滚。'
    : '未产生可学习课程。'
  const fallback = failure.fallback_used ? '本次任务使用过规则回退。' : ''
  const qualityCodes = failure.quality_reason_codes.length > 0
    ? `质量校验原因：${failure.quality_reason_codes.join('、')}。`
    : ''
  const action = failureActionLabel(failure.recommended_action)

  return {
    code: 'generation_failed',
    message: `生成在“${stage}”阶段未通过：${reason}。课程未发布，${rollback}${qualityCodes}${fallback}${action}`,
    retryable: failure.retryable,
  }
}

function failureStageLabel(stage: GenerationFailurePublicV1['stage_code']): string {
  const labels: Record<GenerationFailurePublicV1['stage_code'], string> = {
    target_recognition: '目标识别',
    profile_diagnosis: '画像诊断',
    retrieval: '知识检索',
    planning: '课程规划',
    content_generation: '内容生成',
    assessment: '练习测评',
    review: '质量审核',
    decision: '协作决策',
    correction: '质量修正',
    package_build: '课程包构建',
    quality_gate: '质量门',
    persistence: '正式发布',
    completed: '完成确认',
    failed: '失败处理',
    cancelled: '任务取消',
    unknown: '未确认阶段',
  }
  return labels[stage] ?? '未确认阶段'
}

function failureReasonLabel(reason: string): string {
  const labels: Record<string, string> = {
    decision_missing_required_materials: '争议材料不足，未形成仲裁结论',
    knowledge_insufficient: '知识证据不足',
    phase4_rag_quality_rejected: '未通过正式质量校验',
    schema_validation_failed: '结构合同校验失败',
    model_repairs_budget_exceeded: '结构修复次数已用尽',
    provider_requests_budget_exceeded: '模型请求预算已用尽',
    runtime_budget_exceeded: '运行时间预算已用尽',
    runtime_deadline_exceeded: '任务已超过固定运行期限',
    recovery_checkpoint_missing: '没有可验证的恢复检查点',
    llm_timeout: '服务响应超时',
    llm_unavailable: '模型服务暂不可用',
    cancelled_by_user: '任务已取消',
    generation_cancelled: '任务已取消',
  }
  return labels[reason] ?? '生成未完成'
}

function failureActionLabel(action: GenerationFailurePublicV1['recommended_action']): string {
  const labels: Record<GenerationFailurePublicV1['recommended_action'], string> = {
    edit_goal: '请调整学习目标后创建新的任务。',
    retry_later: '服务恢复后可重新读取任务状态或稍后创建新的任务。',
    review_sources: '请检查知识来源后创建新的任务。',
    contact_admin: '请联系管理员并提供任务编号。',
    none: '无需执行额外操作。',
  }
  return labels[action]
}
