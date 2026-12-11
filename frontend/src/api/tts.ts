import { api } from './request'
import type { ApiRequestOptions } from './request'

export interface TtsConsentResult {
  consent_granted: boolean
  consent_version: string
}

export interface SlideSpeechAudio {
  artifact_uuid: string
  action_id: string
  download_url: string
  duration_seconds: number
  text_hash: string
  provider: string
}

/** Record or withdraw narration consent (withdrawal deletes prior audio). */
export function setTtsConsent(
  granted: boolean,
  options?: ApiRequestOptions,
) {
  return api.post<TtsConsentResult>(
    '/tts/consent',
    { granted },
    options,
  )
}

/** Synthesize narration for one immersive page (SiliconFlow cloud TTS). */
export function synthesizeSlideAudio(
  courseId: number,
  slideNo: number,
  options?: ApiRequestOptions,
) {
  return api.post<SlideSpeechAudio[]>(
    `/tts/courses/${courseId}/slides/${slideNo}/speech-audio`,
    undefined,
    { ...options, timeout: 180000 },
  )
}

export interface ReadAloudAudio {
  artifact_uuid: string
  action_id: string
  download_url: string
  duration_seconds: number
  text_hash: string
  provider: string
}

/** Synthesize narration for arbitrary page text (generic read-aloud). */
export function synthesizeReadAloud(
  text: string,
  context: string,
  courseId?: number,
  options?: ApiRequestOptions,
) {
  return api.post<ReadAloudAudio[]>(
    '/tts/read-aloud',
    { text, context, course_id: courseId ?? null },
    { ...options, timeout: 180000 },
  )
}
