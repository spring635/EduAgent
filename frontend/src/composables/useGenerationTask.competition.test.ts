import { ref } from 'vue'
import { describe, expect, it, vi } from 'vitest'
import {
  useGenerationTask,
  type GenerationControllerDependencies,
} from './useGenerationTask'
import type { GenerationRuntimeSummary } from '@/api/generation'
import { generationSourceFixture } from '@/test/generation-source-fixture'

type TaskSnapshot = Awaited<ReturnType<GenerationControllerDependencies['getTask']>>
type TaskResult = Awaited<ReturnType<GenerationControllerDependencies['getResult']>>

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason?: unknown) => void
  const promise = new Promise<T>((resolvePromise, rejectPromise) => {
    resolve = resolvePromise
    reject = rejectPromise
  })
  return { promise, resolve, reject }
}

function task(status: 'created' | 'running' | 'completed' | 'failed' | 'cancelled'): TaskSnapshot {
  return {
    task_id: 17,
    status,
    current_stage: status === 'completed' ? 'completed' : 'planning',
    progress: status === 'completed' ? 100 : 35,
    created_at: '2026-07-14T00:00:00Z',
    updated_at: '2026-07-14T00:00:01Z',
  }
}

function runtime(
  overrides: Partial<GenerationRuntimeSummary> = {},
): GenerationRuntimeSummary {
  return {
    contract_version: 'generation.runtime.v1',
    lifecycle: 'running',
    checkpoint: null,
    attempt_count: 1,
    recovery_count: 0,
    heartbeat_at: '2026-07-30T12:00:00Z',
    deadline_at: '2026-07-30T12:10:00Z',
    budget: {
      provider_requests: { used: 1, limit: 12 },
      model_repairs: { used: 0, limit: 3 },
    },
    can_cancel: true,
    can_resume: false,
    ...overrides,
  }
}

function dependencies(
  overrides: Partial<GenerationControllerDependencies> = {},
): GenerationControllerDependencies {
  return {
    recognizeGoal: vi.fn().mockResolvedValue({
      learning_goal_id: 3,
      clarification_needed: false,
      clarification_questions: [],
    }),
    submitClarification: vi.fn().mockResolvedValue({
      goal_id: 3,
      clarification_needed: false,
      clarification_answers: {},
    }),
    confirmGoal: vi.fn().mockResolvedValue({ goal_id: 3, confirmed: true }),
    createTask: vi.fn().mockResolvedValue({
      task_id: 17,
      status: 'created',
      current_stage: 'target_recognition' as const,
    }),
    getTask: vi.fn().mockResolvedValue(task('completed')),
    getProgress: vi.fn().mockResolvedValue({ task_id: 17, agents: [] }),
    getEvents: vi.fn().mockResolvedValue({
      task_id: 17,
      events: [],
      next_after_event_id: 0,
      has_more: false,
    }),
    getResult: vi.fn().mockResolvedValue({
      task_id: 17,
      status: 'completed',
      course_id: 9,
      course_title: 'RAG',
    }),
    resumeTask: vi.fn().mockResolvedValue(task('running')),
    cancelTask: vi.fn().mockResolvedValue(task('cancelled')),
    wait: vi.fn().mockResolvedValue(undefined),
    ...overrides,
  }
}

function submitRequest() {
  return {
    rawInput: '学习 RAG',
    generationOptions: {
      need_courseware: true,
      need_practice_guide: true,
      need_test_items: true,
      need_learning_path: true,
      need_review_report: true,
    },
  }
}

function apiError(status: number) {
  return Object.assign(new Error(`request failed (${status})`), { status })
}

describe('useGenerationTask', () => {
  it('calls clarification, confirm, then task creation in that order', async () => {
    const calls: string[] = []
    const deps = dependencies({
      recognizeGoal: vi.fn().mockResolvedValue({
        learning_goal_id: 3,
        clarification_needed: true,
        clarification_questions: ['目标深度？'],
      }),
      submitClarification: vi.fn(async () => {
        calls.push('clarification')
        return {
          goal_id: 3,
          clarification_needed: false,
          clarification_answers: { '目标深度？': '完成 Demo' },
        }
      }),
      confirmGoal: vi.fn(async () => {
        calls.push('confirm')
        return { goal_id: 3, confirmed: true }
      }),
      createTask: vi.fn(async () => {
        calls.push('task')
        return {
          task_id: 17,
          status: 'created',
          current_stage: 'target_recognition' as const,
        }
      }),
    })
    const navigateToTask = vi.fn()
    const controller = useGenerationTask(
      { routeTaskId: ref(), navigateToTask },
      deps,
    )

    await controller.submitGoal({
      rawInput: '学习 RAG 知识库问答',
      clarificationAnswers: { '目标深度？': '完成最小 Demo' },
      generationOptions: {
        need_courseware: true,
        need_practice_guide: true,
        need_test_items: true,
        need_learning_path: true,
        need_review_report: true,
      },
    })

    expect(calls).toEqual(['clarification', 'confirm', 'task'])
    expect(deps.submitClarification).toHaveBeenCalledWith(
      3,
      { answers: { '目标深度？': '完成最小 Demo' } },
      expect.any(Object),
    )
    expect(navigateToTask).toHaveBeenCalledWith(17)
  })

  it('uses an in-flight submit lock and never retries POST task creation', async () => {
    const pending = deferred<{
      task_id: number
      status: 'created'
      current_stage: 'target_recognition'
    }>()
    const createTask = vi.fn(() => pending.promise)
    const deps = dependencies({ createTask })
    const controller = useGenerationTask({ routeTaskId: ref() }, deps)
    const request = {
      rawInput: '学习 RAG',
      generationOptions: {
        need_courseware: true,
        need_practice_guide: true,
        need_test_items: true,
        need_learning_path: true,
        need_review_report: true,
      },
    }

    const first = controller.submitGoal(request)
    const second = controller.submitGoal(request)
    await vi.waitFor(() => expect(createTask).toHaveBeenCalledTimes(1))
    pending.resolve({ task_id: 17, status: 'created', current_stage: 'target_recognition' })
    await Promise.all([first, second])

    createTask.mockRejectedValueOnce(Object.assign(new Error('network'), { status: 0 }))
    await expect(controller.submitGoal(request)).resolves.toBeUndefined()
    expect(createTask).toHaveBeenCalledTimes(2)
    expect(controller.userAction.value?.code).toBe('check_recent_tasks')
  })

  it('reuses one persisted idempotency key for a safe retry after an ambiguous create', async () => {
    const createTask = vi.fn()
      .mockRejectedValueOnce(Object.assign(new Error('network'), { status: 0 }))
      .mockResolvedValueOnce({
        task_id: 17,
        status: 'created',
        current_stage: 'target_recognition',
      })
    const navigateToTask = vi.fn()
    const controller = useGenerationTask(
      { routeTaskId: ref(), navigateToTask },
      dependencies({ createTask }),
    )

    await controller.submitGoal(submitRequest())

    const firstOptions = createTask.mock.calls[0][1] as { idempotencyKey?: string }
    expect(firstOptions.idempotencyKey).toMatch(
      /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i,
    )
    expect(controller.userAction.value).toMatchObject({
      code: 'check_recent_tasks',
      retryable: true,
    })
    expect(sessionStorage.getItem('eduagent.generation.pending-create.v1')).toContain(
      firstOptions.idempotencyKey,
    )

    await controller.retry()

    const secondOptions = createTask.mock.calls[1][1] as { idempotencyKey?: string }
    expect(secondOptions.idempotencyKey).toBe(firstOptions.idempotencyKey)
    expect(createTask.mock.calls[1][0]).toEqual(createTask.mock.calls[0][0])
    expect(navigateToTask).toHaveBeenCalledWith(17)
    expect(sessionStorage.getItem('eduagent.generation.pending-create.v1')).toBeNull()
  })

  it('restores a pending create retry from session storage after a page reload', async () => {
    const firstCreate = vi.fn().mockRejectedValue(Object.assign(new Error('network'), { status: 0 }))
    const first = useGenerationTask(
      { routeTaskId: ref('0') },
      dependencies({ createTask: firstCreate }),
    )
    await first.submitGoal(submitRequest())
    const originalKey = (firstCreate.mock.calls[0][1] as { idempotencyKey?: string }).idempotencyKey

    const secondCreate = vi.fn().mockResolvedValue({
      task_id: 17,
      status: 'created',
      current_stage: 'target_recognition',
    })
    const second = useGenerationTask(
      { routeTaskId: ref('0') },
      dependencies({ createTask: secondCreate }),
    )
    await second.restoreFromRoute()
    expect(second.userAction.value).toMatchObject({
      code: 'check_recent_tasks',
      retryable: true,
    })

    await second.retry()

    expect(secondCreate).toHaveBeenCalledWith(
      expect.any(Object),
      expect.objectContaining({ idempotencyKey: originalKey }),
    )
  })

  it('aborts goal recognition on a route change and discards a late mock response', async () => {
    const recognition = deferred<{
      learning_goal_id: number
      clarification_needed: boolean
      clarification_questions: string[]
    }>()
    let signal: AbortSignal | undefined
    const deps = dependencies({
      recognizeGoal: vi.fn((_payload, options) => {
        signal = options?.signal
        return recognition.promise
      }),
    })
    const navigateToTask = vi.fn()
    const controller = useGenerationTask(
      { routeTaskId: ref<string | number | undefined>('0'), navigateToTask },
      deps,
    )

    const submission = controller.submitGoal(submitRequest())
    await vi.waitFor(() => expect(deps.recognizeGoal).toHaveBeenCalledTimes(1))
    controller.stop('route-change')

    expect(signal?.aborted).toBe(true)
    recognition.resolve({
      learning_goal_id: 3,
      clarification_needed: true,
      clarification_questions: ['目标深度？'],
    })
    await expect(submission).resolves.toBeUndefined()
    await Promise.resolve()

    expect(controller.pendingClarification.value).toBeNull()
    expect(deps.confirmGoal).not.toHaveBeenCalled()
    expect(deps.createTask).not.toHaveBeenCalled()
    expect(navigateToTask).not.toHaveBeenCalled()
  })

  it('invalidates an active goal mutation when route restoration observes a new task', async () => {
    const routeTaskId = ref<string | number | undefined>('0')
    const recognition = deferred<{
      learning_goal_id: number
      clarification_needed: boolean
      clarification_questions: string[]
    }>()
    const polling = deferred<TaskSnapshot>()
    let signal: AbortSignal | undefined
    const deps = dependencies({
      recognizeGoal: vi.fn((_payload, options) => {
        signal = options?.signal
        return recognition.promise
      }),
      getTask: vi.fn(() => polling.promise),
    })
    const controller = useGenerationTask({ routeTaskId }, deps)

    const submission = controller.submitGoal(submitRequest())
    await vi.waitFor(() => expect(deps.recognizeGoal).toHaveBeenCalledTimes(1))
    routeTaskId.value = '17'
    const restore = controller.restoreFromRoute()

    expect(signal?.aborted).toBe(true)
    recognition.resolve({
      learning_goal_id: 3,
      clarification_needed: false,
      clarification_questions: [],
    })
    await expect(submission).resolves.toBeUndefined()
    expect(deps.confirmGoal).not.toHaveBeenCalled()
    expect(deps.createTask).not.toHaveBeenCalled()

    controller.stop('route-change')
    polling.resolve(task('completed'))
    await restore
  })

  it.each(['unmount', 'auth-invalidated', 'terminal'] as const)(
    'aborts an active goal mutation for the %s lifecycle reason',
    async (reason) => {
      const recognition = deferred<{
        learning_goal_id: number
        clarification_needed: boolean
        clarification_questions: string[]
      }>()
      let signal: AbortSignal | undefined
      const deps = dependencies({
        recognizeGoal: vi.fn((_payload, options) => {
          signal = options?.signal
          return recognition.promise
        }),
      })
      const controller = useGenerationTask({ routeTaskId: ref('0') }, deps)

      const submission = controller.submitGoal(submitRequest())
      await vi.waitFor(() => expect(deps.recognizeGoal).toHaveBeenCalledTimes(1))
      controller.stop(reason)

      expect(signal?.aborted).toBe(true)
      recognition.resolve({
        learning_goal_id: 3,
        clarification_needed: false,
        clarification_questions: [],
      })
      await expect(submission).resolves.toBeUndefined()
      expect(deps.confirmGoal).not.toHaveBeenCalled()
      expect(deps.createTask).not.toHaveBeenCalled()
    },
  )

  it('does not continue after a late clarification response from an invalidated mutation', async () => {
    const clarification = deferred<{
      goal_id: number
      clarification_needed: boolean
      clarification_answers: Record<string, string>
    }>()
    const deps = dependencies({
      recognizeGoal: vi.fn().mockResolvedValue({
        learning_goal_id: 3,
        clarification_needed: true,
        clarification_questions: ['目标深度？'],
      }),
      submitClarification: vi.fn(() => clarification.promise),
    })
    const controller = useGenerationTask({ routeTaskId: ref('0') }, deps)

    await controller.submitGoal(submitRequest())
    const continuation = controller.continueAfterClarification({ '目标深度？': '完成 Demo' })
    await vi.waitFor(() => expect(deps.submitClarification).toHaveBeenCalledTimes(1))
    controller.stop('route-change')
    clarification.resolve({
      goal_id: 3,
      clarification_needed: false,
      clarification_answers: { '目标深度？': '完成 Demo' },
    })
    await expect(continuation).resolves.toBeUndefined()

    expect(deps.confirmGoal).not.toHaveBeenCalled()
    expect(deps.createTask).not.toHaveBeenCalled()
  })

  it('does not create a task after a late confirm response from an invalidated mutation', async () => {
    const confirmation = deferred<{ goal_id: number; confirmed: boolean }>()
    const deps = dependencies({ confirmGoal: vi.fn(() => confirmation.promise) })
    const controller = useGenerationTask({ routeTaskId: ref('0') }, deps)

    const submission = controller.submitGoal(submitRequest())
    await vi.waitFor(() => expect(deps.confirmGoal).toHaveBeenCalledTimes(1))
    controller.stop('unmount')
    confirmation.resolve({ goal_id: 3, confirmed: true })
    await expect(submission).resolves.toBeUndefined()

    expect(deps.createTask).not.toHaveBeenCalled()
  })

  it('does not navigate after a late create response from an invalidated mutation', async () => {
    const creation = deferred<{
      task_id: number
      status: 'created'
      current_stage: 'target_recognition'
    }>()
    const navigateToTask = vi.fn()
    const deps = dependencies({ createTask: vi.fn(() => creation.promise) })
    const controller = useGenerationTask(
      { routeTaskId: ref('0'), navigateToTask },
      deps,
    )

    const submission = controller.submitGoal(submitRequest())
    await vi.waitFor(() => expect(deps.createTask).toHaveBeenCalledTimes(1))
    controller.stop('auth-invalidated')
    creation.resolve({ task_id: 17, status: 'created', current_stage: 'target_recognition' })
    await expect(submission).resolves.toBeUndefined()

    expect(navigateToTask).not.toHaveBeenCalled()
  })

  it.each([
    [401, 'login_again'],
    [403, 'permission_denied'],
    [404, 'task_not_found'],
    [409, 'request_conflict'],
    [503, 'request_failed'],
    [0, 'request_failed'],
  ] as const)('maps goal mutation HTTP %s without rejecting', async (status, action) => {
    const controller = useGenerationTask(
      { routeTaskId: ref('0') },
      dependencies({ recognizeGoal: vi.fn().mockRejectedValue(apiError(status)) }),
    )

    await expect(controller.submitGoal(submitRequest())).resolves.toBeUndefined()

    expect(controller.userAction.value?.code).toBe(action)
  })

  it.each([
    ['recognize', 'request_failed'],
    ['clarification', 'request_failed'],
    ['confirm', 'request_failed'],
    ['create', 'check_recent_tasks'],
    ['cancel', 'request_failed'],
  ] as const)('maps a %s 5xx failure without an unhandled rejection', async (operation, action) => {
    const failure = apiError(503)
    const deps = dependencies()
    if (operation === 'recognize') {
      deps.recognizeGoal = vi.fn().mockRejectedValue(failure)
    } else if (operation === 'clarification') {
      deps.recognizeGoal = vi.fn().mockResolvedValue({
        learning_goal_id: 3,
        clarification_needed: true,
        clarification_questions: ['目标深度？'],
      })
      deps.submitClarification = vi.fn().mockRejectedValue(failure)
    } else if (operation === 'confirm') {
      deps.confirmGoal = vi.fn().mockRejectedValue(failure)
    } else if (operation === 'create') {
      deps.createTask = vi.fn().mockRejectedValue(failure)
    } else {
      deps.cancelTask = vi.fn().mockRejectedValue(failure)
    }
    const controller = useGenerationTask({ routeTaskId: ref(operation === 'cancel' ? '17' : '0') }, deps)

    if (operation === 'clarification') {
      await controller.submitGoal(submitRequest())
      await expect(
        controller.continueAfterClarification({ '目标深度？': '完成 Demo' }),
      ).resolves.toBeUndefined()
    } else if (operation === 'cancel') {
      await expect(controller.cancel()).resolves.toBeUndefined()
    } else {
      await expect(controller.submitGoal(submitRequest())).resolves.toBeUndefined()
    }

    expect(controller.userAction.value?.code).toBe(action)
  })

  it('restores from the route, polls single-flight, and fetches one result', async () => {
    const firstPoll = deferred<ReturnType<typeof task>>()
    const getTask = vi
      .fn()
      .mockImplementationOnce(() => firstPoll.promise)
      .mockResolvedValueOnce(task('completed'))
    const deps = dependencies({ getTask })
    const controller = useGenerationTask(
      { routeTaskId: ref('17'), pollBaseMs: 10, pollMaxMs: 40 },
      deps,
    )

    const firstRestore = controller.restoreFromRoute()
    const secondRestore = controller.restoreFromRoute()
    await Promise.resolve()
    expect(getTask).toHaveBeenCalledTimes(1)
    firstPoll.resolve(task('running'))
    await Promise.all([firstRestore, secondRestore])

    expect(getTask).toHaveBeenCalledTimes(2)
    expect(deps.getProgress).toHaveBeenCalledTimes(2)
    expect(deps.getResult).toHaveBeenCalledTimes(1)
    expect(controller.result.value?.course_id).toBe(9)
    expect(controller.isPolling.value).toBe(false)
  })

  it('reads append-only runtime events by cursor and removes duplicate deliveries', async () => {
    const getTask = vi.fn()
      .mockResolvedValueOnce(task('running'))
      .mockResolvedValueOnce(task('completed'))
    const getEvents = vi.fn()
      .mockResolvedValueOnce({
        task_id: 17,
        events: [
          {
            event_id: 1,
            event_type: 'task_claimed',
            stage_code: 'target_recognition',
            reason_code: null,
            created_at: '2026-07-30T12:00:00Z',
            metadata: {},
          },
          {
            event_id: 2,
            event_type: 'checkpoint_saved',
            stage_code: 'target_recognition',
            reason_code: null,
            created_at: '2026-07-30T12:00:01Z',
            metadata: { sequence: 1 },
          },
        ],
        next_after_event_id: 2,
        has_more: false,
      })
      .mockResolvedValueOnce({
        task_id: 17,
        events: [
          {
            event_id: 2,
            event_type: 'checkpoint_saved',
            stage_code: 'target_recognition',
            reason_code: null,
            created_at: '2026-07-30T12:00:01Z',
            metadata: { sequence: 1 },
          },
          {
            event_id: 3,
            event_type: 'task_completed',
            stage_code: 'completed',
            reason_code: null,
            created_at: '2026-07-30T12:00:02Z',
            metadata: {},
          },
        ],
        next_after_event_id: 3,
        has_more: false,
      })
    const controller = useGenerationTask(
      { routeTaskId: ref('17'), pollBaseMs: 1 },
      dependencies({ getTask, getEvents }),
    )

    await controller.restoreFromRoute()

    expect(getEvents.mock.calls.map((call) => call[1])).toEqual([0, 2])
    expect(controller.events.value.map((event) => event.event_id)).toEqual([1, 2, 3])
  })

  it('pauses an active poll offline and automatically restores it online', async () => {
    const pending = deferred<TaskSnapshot>()
    const getTask = vi.fn()
      .mockImplementationOnce((_taskId, options?: { signal?: AbortSignal }) => {
        options?.signal?.addEventListener('abort', () => {
          pending.reject(new DOMException('Aborted', 'AbortError'))
        }, { once: true })
        return pending.promise
      })
      .mockResolvedValueOnce(task('completed'))
    const controller = useGenerationTask(
      {
        routeTaskId: ref('17'),
        pollBaseMs: 1,
        monitorBrowserLifecycle: true,
      },
      dependencies({ getTask }),
    )

    const initialRestore = controller.restoreFromRoute()
    await vi.waitFor(() => expect(getTask).toHaveBeenCalledTimes(1))
    window.dispatchEvent(new Event('offline'))
    await initialRestore

    expect(controller.isOffline.value).toBe(true)
    expect(controller.userAction.value?.code).toBe('offline_paused')
    expect(controller.isPolling.value).toBe(false)

    window.dispatchEvent(new Event('online'))
    await vi.waitFor(() => expect(controller.result.value?.status).toBe('completed'))

    expect(controller.isOffline.value).toBe(false)
    expect(getTask).toHaveBeenCalledTimes(2)
    controller.stop('unmount')
  })

  it('pauses while hidden and resumes polling when the page becomes visible', async () => {
    let visibility: DocumentVisibilityState = 'visible'
    Object.defineProperty(document, 'visibilityState', {
      configurable: true,
      get: () => visibility,
    })
    const pending = deferred<TaskSnapshot>()
    const getTask = vi.fn()
      .mockImplementationOnce((_taskId, options?: { signal?: AbortSignal }) => {
        options?.signal?.addEventListener('abort', () => {
          pending.reject(new DOMException('Aborted', 'AbortError'))
        }, { once: true })
        return pending.promise
      })
      .mockResolvedValueOnce(task('completed'))
    const controller = useGenerationTask(
      {
        routeTaskId: ref('17'),
        pollBaseMs: 1,
        monitorBrowserLifecycle: true,
      },
      dependencies({ getTask }),
    )

    const initialRestore = controller.restoreFromRoute()
    await vi.waitFor(() => expect(getTask).toHaveBeenCalledTimes(1))
    visibility = 'hidden'
    document.dispatchEvent(new Event('visibilitychange'))
    await initialRestore
    expect(controller.isPageVisible.value).toBe(false)
    expect(controller.isPolling.value).toBe(false)

    visibility = 'visible'
    document.dispatchEvent(new Event('visibilitychange'))
    await vi.waitFor(() => expect(controller.result.value?.status).toBe('completed'))

    expect(controller.isPageVisible.value).toBe(true)
    expect(getTask).toHaveBeenCalledTimes(2)
    controller.stop('unmount')
  })

  it('manually reschedules only a task marked can_resume', async () => {
    const resumable = {
      ...task('running'),
      runtime: runtime({ lifecycle: 'recovering', can_resume: true }),
    }
    const getProgress = vi.fn(
      (_taskId: number, options?: { signal?: AbortSignal }) => new Promise<never>((_resolve, reject) => {
        options?.signal?.addEventListener('abort', () => {
          reject(new DOMException('Aborted', 'AbortError'))
        }, { once: true })
      }),
    )
    const resumeTask = vi.fn().mockResolvedValue({
      ...resumable,
      status: 'created',
      runtime: runtime({ lifecycle: 'queued', can_resume: false }),
    })
    const controller = useGenerationTask(
      { routeTaskId: ref('17') },
      dependencies({
        getTask: vi.fn().mockResolvedValue(resumable),
        getProgress,
        resumeTask,
      }),
    )

    const restore = controller.restoreFromRoute()
    await vi.waitFor(() => expect(controller.task.value?.runtime?.can_resume).toBe(true))
    await controller.resume()

    expect(resumeTask).toHaveBeenCalledWith(17, expect.any(Object))
    expect(controller.task.value?.runtime?.lifecycle).toBe('queued')
    expect(controller.isResuming.value).toBe(false)

    controller.stop('unmount')
    await restore
  })

  it('discards a late resume response after polling reaches a terminal result', async () => {
    const pollWait = deferred<void>()
    const resumePending = deferred<TaskSnapshot>()
    const resumable = {
      ...task('running'),
      runtime: runtime({ can_resume: true }),
    }
    const getTask = vi.fn()
      .mockResolvedValueOnce(resumable)
      .mockResolvedValueOnce(task('completed'))
    const controller = useGenerationTask(
      { routeTaskId: ref('17') },
      dependencies({
        getTask,
        wait: vi.fn(() => pollWait.promise),
        resumeTask: vi.fn(() => resumePending.promise),
      }),
    )

    const restore = controller.restoreFromRoute()
    await vi.waitFor(() => expect(controller.task.value?.runtime?.can_resume).toBe(true))
    const resume = controller.resume()
    pollWait.resolve()
    await restore

    resumePending.resolve({
      ...task('created'),
      runtime: runtime({ lifecycle: 'queued', can_resume: false }),
    })
    await resume

    expect(controller.task.value?.status).toBe('completed')
    expect(controller.result.value?.status).toBe('completed')
  })

  it('starts a fresh polling session on task route changes and discards stale source state', async () => {
    const routeTaskId = ref<string | number | undefined>('17')
    const getTask = vi.fn(async (taskId: number): Promise<TaskSnapshot> => {
      if (taskId === 17) {
        return {
          ...task('running'),
          task_id: 17,
          generation_source: generationSourceFixture({ content_source: 'seed' }),
        }
      }
      return {
        ...task('completed'),
        task_id: 18,
        generation_source: generationSourceFixture({ content_source: 'real_llm' }),
      }
    })
    const getProgress = vi.fn(
      (taskId: number, requestOptions?: { signal?: AbortSignal }) => {
        if (taskId !== 17) return Promise.resolve({ task_id: taskId, agents: [] })
        return new Promise<never>((_resolve, reject) => {
          requestOptions?.signal?.addEventListener('abort', () => {
            reject(new DOMException('Aborted', 'AbortError'))
          }, { once: true })
        })
      },
    )
    const getResult = vi.fn(async (taskId: number): Promise<TaskResult> => ({
      task_id: taskId,
      status: 'completed' as const,
      course_id: 18,
      course_title: 'RAG task 18',
      generation_source: generationSourceFixture({ content_source: 'real_llm' }),
    }))
    const controller = useGenerationTask(
      { routeTaskId },
      dependencies({ getTask, getProgress, getResult }),
    )

    const task17Restore = controller.restoreFromRoute()
    await vi.waitFor(() => expect(getProgress).toHaveBeenCalledWith(17, expect.any(Object)))

    routeTaskId.value = '18'
    controller.stop('route-change')
    const task18Restore = controller.restoreFromRoute()
    await Promise.all([task17Restore, task18Restore])

    expect(getTask).toHaveBeenCalledWith(18, expect.any(Object))
    expect(getResult).toHaveBeenCalledWith(18, expect.any(Object))
    expect(controller.task.value?.task_id).toBe(18)
    expect(controller.result.value?.task_id).toBe(18)
    expect(controller.progress.value).toEqual({ task_id: 18, agents: [] })
    expect(controller.sourceSummary.value?.content_source).toBe('real_llm')
  })

  it('uses finite bounded backoff for recoverable 5xx responses', async () => {
    const wait = vi.fn().mockResolvedValue(undefined)
    const getTask = vi
      .fn()
      .mockRejectedValueOnce(Object.assign(new Error('unavailable'), { status: 503 }))
      .mockRejectedValueOnce(Object.assign(new Error('unavailable'), { status: 503 }))
      .mockResolvedValueOnce(task('completed'))
    const controller = useGenerationTask(
      { routeTaskId: ref('17'), pollBaseMs: 10, pollMaxMs: 20, maxPollFailures: 2 },
      dependencies({ getTask, wait }),
    )

    await controller.restoreFromRoute()

    expect(wait.mock.calls.map(([delay]) => delay)).toEqual([10, 20])
    expect(getTask).toHaveBeenCalledTimes(3)
  })

  it('keeps finite backoff across repeated progress failures', async () => {
    const wait = vi.fn().mockResolvedValue(undefined)
    const getTask = vi
      .fn()
      .mockResolvedValueOnce(task('running'))
      .mockResolvedValueOnce(task('running'))
      .mockResolvedValueOnce(task('completed'))
    const getProgress = vi
      .fn()
      .mockRejectedValueOnce(Object.assign(new Error('progress unavailable'), { status: 503 }))
      .mockRejectedValueOnce(Object.assign(new Error('progress unavailable'), { status: 503 }))
    const deps = dependencies({ getTask, getProgress, wait })
    const controller = useGenerationTask(
      { routeTaskId: ref('17'), pollBaseMs: 10, pollMaxMs: 20, maxPollFailures: 2 },
      deps,
    )

    await controller.restoreFromRoute()

    expect(wait.mock.calls.map(([delay]) => delay)).toEqual([10, 20])
    expect(getProgress).toHaveBeenCalledTimes(3)
    expect(deps.getResult).toHaveBeenCalledTimes(1)
  })

  it('fetches a completed result once and requires manual retry after failure', async () => {
    const wait = vi.fn().mockResolvedValue(undefined)
    const getTask = vi
      .fn()
      .mockResolvedValueOnce(task('completed'))
      .mockRejectedValueOnce(Object.assign(new Error('stale extra poll'), { status: 404 }))
    const getResult = vi
      .fn()
      .mockRejectedValueOnce(Object.assign(new Error('result unavailable'), { status: 503 }))
    const controller = useGenerationTask(
      { routeTaskId: ref('17'), pollBaseMs: 10, maxPollFailures: 2 },
      dependencies({ getTask, getResult, wait }),
    )

    await controller.restoreFromRoute()

    expect(getTask).toHaveBeenCalledTimes(1)
    expect(getResult).toHaveBeenCalledTimes(1)
    expect(wait).not.toHaveBeenCalled()
    expect(controller.userAction.value?.code).toBe('retry_polling')
    expect(controller.userAction.value?.retryable).toBe(true)
  })

  it.each([
    [401, 'login_again'],
    [403, 'permission_denied'],
    [404, 'task_not_found'],
  ] as const)('maps HTTP %s to an explicit user action', async (status, action) => {
    const controller = useGenerationTask(
      { routeTaskId: ref('17') },
      dependencies({
        getTask: vi.fn().mockRejectedValue(Object.assign(new Error('request failed'), { status })),
      }),
    )

    await controller.restoreFromRoute()

    expect(controller.userAction.value?.code).toBe(action)
    expect(controller.isPolling.value).toBe(false)
  })

  it('cancels the backend task and exposes a recoverable terminal state', async () => {
    const deps = dependencies()
    const controller = useGenerationTask({ routeTaskId: ref('17') }, deps)

    await controller.cancel()

    expect(deps.cancelTask).toHaveBeenCalledWith(17, expect.any(Object))
    expect(controller.task.value?.status).toBe('cancelled')
    expect(controller.userAction.value?.code).toBe('generation_cancelled')
    expect(controller.isPolling.value).toBe(false)
  })

  it('uses the current route task as the only cancel identity during an A to B transition', async () => {
    const routeTaskId = ref<string | number | undefined>('17')
    const getProgress = vi.fn(
      (_taskId: number, options?: { signal?: AbortSignal }) => new Promise<never>((_resolve, reject) => {
        options?.signal?.addEventListener('abort', () => {
          reject(new DOMException('Aborted', 'AbortError'))
        }, { once: true })
      }),
    )
    const cancelTask = vi.fn(async (taskId: number): Promise<TaskSnapshot> => ({
      ...task('cancelled'),
      task_id: taskId,
    }))
    const controller = useGenerationTask(
      { routeTaskId },
      dependencies({
        getTask: vi.fn().mockResolvedValue(task('running')),
        getProgress,
        cancelTask,
      }),
    )

    const restore = controller.restoreFromRoute()
    await vi.waitFor(() => expect(getProgress).toHaveBeenCalledTimes(1))
    routeTaskId.value = '18'
    await controller.cancel()
    controller.stop('route-change')
    await restore

    expect(cancelTask).toHaveBeenCalledWith(18, expect.any(Object))
    expect(cancelTask).not.toHaveBeenCalledWith(17, expect.any(Object))
  })

  it('uses an independent cancel controller and discards a late response after route invalidation', async () => {
    const cancellation = deferred<TaskSnapshot>()
    let signal: AbortSignal | undefined
    const deps = dependencies({
      cancelTask: vi.fn((_taskId, options) => {
        signal = options?.signal
        return cancellation.promise
      }),
    })
    const controller = useGenerationTask({ routeTaskId: ref('17') }, deps)

    const cancel = controller.cancel()
    await vi.waitFor(() => expect(deps.cancelTask).toHaveBeenCalledTimes(1))
    controller.stop('route-change')

    expect(signal?.aborted).toBe(true)
    cancellation.resolve(task('cancelled'))
    await expect(cancel).resolves.toBeUndefined()
    await Promise.resolve()

    expect(controller.task.value).toBeNull()
    expect(controller.userAction.value?.code).not.toBe('generation_cancelled')
  })

  it('replaces an in-flight cancel when the route changes to a different task', async () => {
    const routeTaskId = ref<string | number | undefined>('17')
    const firstCancellation = deferred<TaskSnapshot>()
    let firstSignal: AbortSignal | undefined
    const cancelTask = vi.fn(
      (taskId: number, options?: { signal?: AbortSignal }): Promise<TaskSnapshot> => {
        if (taskId === 17) {
          firstSignal = options?.signal
          return firstCancellation.promise
        }
        return Promise.resolve({ ...task('cancelled'), task_id: taskId })
      },
    )
    const controller = useGenerationTask(
      { routeTaskId },
      dependencies({ cancelTask }),
    )

    const first = controller.cancel()
    await vi.waitFor(() => expect(cancelTask).toHaveBeenCalledWith(17, expect.any(Object)))
    routeTaskId.value = '18'
    const second = controller.cancel()

    expect(firstSignal?.aborted).toBe(true)
    await expect(second).resolves.toBeUndefined()
    expect(cancelTask).toHaveBeenCalledWith(18, expect.any(Object))

    firstCancellation.resolve(task('cancelled'))
    await expect(first).resolves.toBeUndefined()
    expect(controller.task.value?.task_id).toBe(18)
  })

  it.each([
    [401, 'login_again'],
    [403, 'permission_denied'],
    [404, 'task_not_found'],
    [503, 'request_failed'],
    [0, 'request_failed'],
  ] as const)('maps cancel HTTP %s without rejecting', async (status, action) => {
    const controller = useGenerationTask(
      { routeTaskId: ref('17') },
      dependencies({ cancelTask: vi.fn().mockRejectedValue(apiError(status)) }),
    )

    await expect(controller.cancel()).resolves.toBeUndefined()

    expect(controller.userAction.value?.code).toBe(action)
    expect(controller.task.value?.status).not.toBe('cancelled')
  })

  it('treats cancel 409 as a terminal-state conflict and resumes polling', async () => {
    const snapshot = deferred<TaskSnapshot>()
    const deps = dependencies({
      cancelTask: vi.fn().mockRejectedValue(apiError(409)),
      getTask: vi.fn(() => snapshot.promise),
    })
    const controller = useGenerationTask({ routeTaskId: ref('17') }, deps)

    await expect(controller.cancel()).resolves.toBeUndefined()
    await vi.waitFor(() => expect(deps.getTask).toHaveBeenCalledWith(17, expect.any(Object)))

    expect(controller.userAction.value?.code).toBe('task_state_conflict')
    expect(controller.task.value?.status).not.toBe('cancelled')

    snapshot.resolve(task('completed'))
    await vi.waitFor(() => expect(controller.result.value?.status).toBe('completed'))
    expect(deps.getResult).toHaveBeenCalledTimes(1)
  })

  it('does not report cancelled when the cancel response is already terminal', async () => {
    const deps = dependencies({
      cancelTask: vi.fn().mockResolvedValue(task('completed')),
      getTask: vi.fn().mockResolvedValue(task('completed')),
    })
    const controller = useGenerationTask({ routeTaskId: ref('17') }, deps)

    await controller.cancel()
    await vi.waitFor(() => expect(controller.result.value?.status).toBe('completed'))

    expect(controller.userAction.value?.code).not.toBe('generation_cancelled')
    expect(deps.getResult).toHaveBeenCalledTimes(1)
  })

  it('discards a late cancel response after polling has reached a terminal result', async () => {
    const resultPending = deferred<TaskResult>()
    const cancelPending = deferred<TaskSnapshot>()
    const deps = dependencies({
      getTask: vi.fn().mockResolvedValue(task('completed')),
      getResult: vi.fn(() => resultPending.promise),
      cancelTask: vi.fn(() => cancelPending.promise),
    })
    const controller = useGenerationTask({ routeTaskId: ref('17') }, deps)

    const restore = controller.restoreFromRoute()
    await vi.waitFor(() => expect(deps.getResult).toHaveBeenCalledTimes(1))
    const cancel = controller.cancel()
    await vi.waitFor(() => expect(deps.cancelTask).toHaveBeenCalledTimes(1))
    resultPending.resolve({
      task_id: 17,
      status: 'completed',
      course_id: 9,
      course_title: 'RAG completed result',
    })
    cancelPending.resolve(task('cancelled'))
    await Promise.all([restore, cancel])

    expect(controller.task.value?.status).toBe('completed')
    expect(controller.result.value?.status).toBe('completed')
    expect(controller.userAction.value?.code).not.toBe('generation_cancelled')
  })

  it('clears pending clarification when moving to a task route', async () => {
    const routeTaskId = ref<string | number | undefined>('0')
    const deps = dependencies({
      recognizeGoal: vi.fn().mockResolvedValue({
        learning_goal_id: 3,
        clarification_needed: true,
        clarification_questions: ['目标深度？'],
      }),
    })
    const controller = useGenerationTask({ routeTaskId }, deps)

    await controller.submitGoal({
      rawInput: '学习 RAG',
      generationOptions: {
        need_courseware: true,
        need_practice_guide: true,
        need_test_items: true,
        need_learning_path: true,
        need_review_report: true,
      },
    })
    expect(controller.pendingClarification.value?.goalId).toBe(3)

    routeTaskId.value = '17'
    controller.stop('route-change')
    await controller.restoreFromRoute()

    expect(controller.pendingClarification.value).toBeNull()
  })

  it('refreshes final agent progress and shows the safe terminal failure receipt', async () => {
    const finalProgress = {
      task_id: 17,
      agents: [
        {
          stage_code: 'correction',
          agent_key: 'correction',
          agent_name: '质量修正 Agent',
          status: 'failed',
        },
      ],
    }
    const failedTask = {
      ...task('failed'),
      current_stage: 'failed',
      generation_source: {
        error_code: 'partial_output_incomplete',
      },
      failure: {
        contract_version: 'generation.failure.v1',
        category: 'quality',
        stage_code: 'quality_gate',
        reason_code: 'phase4_rag_quality_rejected',
        retryable: false,
        recommended_action: 'edit_goal',
        fallback_used: true,
        quality_reason_codes: ['missing_assessment_dimension'],
        rollback_completed: true,
        artifacts_persisted: false,
      },
    }
    const deps = dependencies({
      getTask: vi.fn().mockResolvedValue(failedTask),
      getProgress: vi.fn().mockResolvedValue(finalProgress),
    })
    const controller = useGenerationTask({ routeTaskId: ref('17') }, deps)

    await controller.restoreFromRoute()

    expect(deps.getProgress).toHaveBeenCalledTimes(1)
    expect(controller.progress.value).toEqual(finalProgress)
    expect(controller.userAction.value?.message).toContain('质量门')
    expect(controller.userAction.value?.message).toContain('课程未发布')
    expect(controller.userAction.value?.message).toContain('已回滚')
    expect(controller.userAction.value?.retryable).toBe(false)
  })

  it('does not abort manually and never re-aborts a settled terminal session', async () => {
    const abortSpy = vi.spyOn(AbortController.prototype, 'abort')
    const controller = useGenerationTask(
      { routeTaskId: ref('17') },
      dependencies(),
    )

    controller.stop('manual')
    expect(abortSpy).not.toHaveBeenCalled()
    await controller.restoreFromRoute()
    expect(abortSpy).toHaveBeenCalledTimes(1)

    controller.stop('route-change')
    controller.stop('unmount')
    controller.stop('auth-invalidated')
    expect(abortSpy).toHaveBeenCalledTimes(1)
  })

  it.each(['unmount', 'auth-invalidated'] as const)(
    'aborts an active request for the %s lifecycle reason',
    async (reason) => {
      let signal: AbortSignal | undefined
      const getTask = vi.fn(
        (_taskId: number, requestOptions?: { signal?: AbortSignal }) => {
          signal = requestOptions?.signal
          return new Promise<never>((_resolve, reject) => {
            signal?.addEventListener('abort', () => {
              reject(new DOMException('Aborted', 'AbortError'))
            }, { once: true })
          })
        },
      )
      const controller = useGenerationTask(
        { routeTaskId: ref('17') },
        dependencies({ getTask }),
      )

      const restore = controller.restoreFromRoute()
      await vi.waitFor(() => expect(getTask).toHaveBeenCalledTimes(1))
      controller.stop(reason)
      await restore

      expect(signal?.aborted).toBe(true)
      expect(controller.isPolling.value).toBe(false)
    },
  )

  it('lets an in-flight request settle without aborting when polling is stopped manually', async () => {
    const pending = deferred<ReturnType<typeof task>>()
    let signal: AbortSignal | undefined
    const getTask = vi.fn(
      (_taskId: number, requestOptions?: { signal?: AbortSignal }) => {
        signal = requestOptions?.signal
        return pending.promise
      },
    )
    const controller = useGenerationTask(
      { routeTaskId: ref('17') },
      dependencies({ getTask }),
    )

    const restore = controller.restoreFromRoute()
    await vi.waitFor(() => expect(getTask).toHaveBeenCalledTimes(1))
    controller.stop('manual')
    expect(signal?.aborted).toBe(false)
    pending.resolve(task('completed'))
    await restore

    expect(signal?.aborted).toBe(false)
    expect(controller.result.value).toBeNull()
  })
})
