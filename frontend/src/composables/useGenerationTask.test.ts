import { ref } from 'vue'
import { describe, expect, it, vi } from 'vitest'
import {
  useGenerationTask,
  type GenerationControllerDependencies,
} from './useGenerationTask'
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

  it('loads final agent progress when restoring an already completed task', async () => {
    const finalProgress = {
      task_id: 17,
      agents: [{
        contract_version: '1.0' as const,
        stage_code: 'decision' as const,
        agent_key: 'decision',
        agent_name: '学习决策',
        display_name: '学习决策',
        status: 'success' as const,
        summary: '',
        source: 'llm' as const,
        fallback_used: false,
        fallback_reason: '',
        started_at: '',
        ended_at: '',
        duration_ms: 0,
        input_summary: '',
        output_summary: '',
        error_message: '',
        model_provider: '',
        model_name: '',
        execution_mode: 'live' as const,
        attempt_count: 1,
        retry_count: 0,
        repair_count: 0,
        partial_output: false,
        partial_recovered: false,
        output_complete: true,
        origin_task_id: null,
        origin_source: null,
        origin_content_sha256: null,
        profile_summary: null,
        profile_weak_points: [],
        profile_evidence_sources: [],
        scores: [],
        disputes: [],
        votes: [],
        arbitration: null,
        collaboration_summary: '',
      }],
    }
    const deps = dependencies({
      getTask: vi.fn().mockResolvedValue(task('completed')),
      getProgress: vi.fn().mockResolvedValue(finalProgress),
    })
    const controller = useGenerationTask({ routeTaskId: ref('17') }, deps)

    await controller.restoreFromRoute()

    expect(deps.getProgress).toHaveBeenCalledWith(17, expect.any(Object))
    expect(controller.progress.value).toEqual(finalProgress)
    expect(deps.getResult).toHaveBeenCalledTimes(1)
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

  it('dismisses pending clarification without confirming or creating a task', async () => {
    const deps = dependencies({
      recognizeGoal: vi.fn().mockResolvedValue({
        learning_goal_id: 3,
        clarification_needed: true,
        clarification_questions: ['目标深度？'],
      }),
    })
    const controller = useGenerationTask({ routeTaskId: ref('0') }, deps)

    await controller.submitGoal(submitRequest())
    expect(controller.pendingClarification.value?.goalId).toBe(3)

    controller.dismissClarification()

    expect(controller.pendingClarification.value).toBeNull()
    expect(controller.userAction.value).toBeNull()
    expect(deps.submitClarification).not.toHaveBeenCalled()
    expect(deps.confirmGoal).not.toHaveBeenCalled()
    expect(deps.createTask).not.toHaveBeenCalled()
  })

  it('stops on the typed knowledge-insufficient block regardless of raw task status', async () => {
    const getResult = vi.fn()
    const deps = dependencies({
      getTask: vi.fn().mockResolvedValue({
        ...task('completed'),
        learning_goal: '掌握 RAG 工程开发',
        knowledge_gap: {
          blocks_learning: true,
          searched_topics: ['RAG'],
          supported_topics: [],
          missing_topics: ['工程实践'],
          retrieved_evidence_count: 0,
        },
      }),
      getResult,
    })
    const controller = useGenerationTask({ routeTaskId: ref('17') }, deps)

    await controller.restoreFromRoute()

    expect(controller.userAction.value?.code).toBe('knowledge_insufficient')
    expect(controller.task.value?.knowledge_gap?.blocks_learning).toBe(true)
    expect(getResult).not.toHaveBeenCalled()
  })

  it('refreshes final agent progress and explains incomplete output on failure', async () => {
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
    }
    const deps = dependencies({
      getTask: vi.fn().mockResolvedValue(failedTask),
      getProgress: vi.fn().mockResolvedValue(finalProgress),
    })
    const controller = useGenerationTask({ routeTaskId: ref('17') }, deps)

    await controller.restoreFromRoute()

    expect(deps.getProgress).toHaveBeenCalledTimes(1)
    expect(controller.progress.value).toEqual(finalProgress)
    expect(controller.userAction.value?.message).toContain('课程未发布')
    expect(controller.userAction.value?.retryable).toBeUndefined()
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
