import { describe, expect, it } from 'vitest'
import type { AxiosError } from 'axios'
import type { ApiResponse } from './types'
import { toApiRequestError } from './request'

describe('toApiRequestError', () => {
  it('preserves a FastAPI detail string so feature-disabled UI remains truthful', () => {
    const error = {
      message: 'Request failed with status code 400',
      response: {
        status: 400,
        data: { detail: 'feature_disabled: tts_enabled=false' },
      },
    } as unknown as AxiosError<ApiResponse<unknown>>

    const result = toApiRequestError(error)

    expect(result.status).toBe(400)
    expect(result.message).toBe('feature_disabled: tts_enabled=false')
  })
})
