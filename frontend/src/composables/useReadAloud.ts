import { computed, onBeforeUnmount, ref } from 'vue'
import { downloadStage14Artifact } from '@/api/stage14'
import { synthesizeReadAloud } from '@/api/tts'
import { ApiRequestError } from '@/api/request'

export type ReadAloudStatus = 'idle' | 'generating' | 'playing' | 'error'

export interface UseReadAloudOptions {
  /** 朗读来源标识,写入产物审计 meta,如 'course-detail:12'、'learning-report'。 */
  context: string
  /** 课程上下文;学情报告等无课程页面不传。 */
  courseId?: number
  /** 单次朗读字符上限(对齐后端 tts_max_chars_per_call 默认 2000),超长截断并提示。 */
  maxChars?: number
}

const DEFAULT_MAX_CHARS = 2000

/**
 * 通用内容朗读:从目标容器提取纯文本 → 服务端合成 → 认证下载 → 播放。
 *
 * 同意(consent)是显式 UI 动作,由控件层负责;本组合式函数假定调用前同意
 * 已成立。组件卸载时停止播放并释放 blob URL。
 */
export function useReadAloud(getText: () => string, options: UseReadAloudOptions) {
  const status = ref<ReadAloudStatus>('idle')
  const statusMessage = ref('')
  const truncated = ref(false)
  const provider = ref('')

  const isBusy = computed(() => status.value === 'generating')
  const isPlaying = computed(() => status.value === 'playing')

  let audio: HTMLAudioElement | null = null
  let objectUrl = ''

  function cleanupAudio() {
    if (audio) {
      audio.pause()
      audio.onended = null
      audio.onerror = null
      audio = null
    }
    if (objectUrl) {
      URL.revokeObjectURL(objectUrl)
      objectUrl = ''
    }
  }

  function stop() {
    cleanupAudio()
    status.value = 'idle'
    statusMessage.value = ''
  }

  function speakableText(): string {
    return (getText() ?? '').replace(/\s+/g, ' ').trim()
  }

  async function start(): Promise<void> {
    if (isBusy.value || isPlaying.value) return
    const raw = speakableText()
    if (!raw) {
      status.value = 'error'
      statusMessage.value = '当前没有可朗读的文本内容。'
      return
    }
    const maxChars = options.maxChars ?? DEFAULT_MAX_CHARS
    truncated.value = raw.length > maxChars
    const text = truncated.value ? raw.slice(0, maxChars) : raw

    status.value = 'generating'
    statusMessage.value = '正在生成朗读音频…'
    try {
      const results = await synthesizeReadAloud(text, options.context, options.courseId)
      const artifact = Array.isArray(results) ? results[0] : null
      if (!artifact || typeof artifact.download_url !== 'string' || !artifact.download_url) {
        throw new Error('服务端未返回音频下载地址。')
      }
      const download = await downloadStage14Artifact(artifact.download_url)
      if (!(download.blob instanceof Blob)) {
        throw new Error('服务端未返回可播放的音频文件。')
      }
      cleanupAudio()
      objectUrl = URL.createObjectURL(download.blob)
      provider.value = artifact.provider
      await playBlob()
    } catch (error) {
      cleanupAudio()
      status.value = 'error'
      statusMessage.value = readAloudErrorMessage(error)
    }
  }

  function playBlob(): Promise<void> {
    return new Promise((resolve, reject) => {
      audio = new Audio(objectUrl)
      audio.onended = () => {
        cleanupAudio()
        status.value = 'idle'
        statusMessage.value = ''
        resolve()
      }
      audio.onerror = () => {
        cleanupAudio()
        status.value = 'error'
        statusMessage.value = '音频播放失败,可能已被撤回或过期。'
        reject(new Error('read-aloud playback failed'))
      }
      status.value = 'playing'
      statusMessage.value = truncated.value
        ? `正在朗读(内容过长,已截断前 ${maxCharsOf(options)} 字)…`
        : '正在朗读…'
      audio.play().catch((error: unknown) => {
        cleanupAudio()
        status.value = 'error'
        statusMessage.value = '浏览器拒绝了音频自动播放,请重试。'
        reject(error instanceof Error ? error : new Error(String(error)))
      })
    })
  }

  onBeforeUnmount(stop)

  return {
    status,
    statusMessage,
    truncated,
    provider,
    isBusy,
    isPlaying,
    start,
    stop,
  }
}

function maxCharsOf(options: UseReadAloudOptions): number {
  return options.maxChars ?? DEFAULT_MAX_CHARS
}

export function readAloudErrorMessage(error: unknown): string {
  if (error instanceof ApiRequestError) {
    if (error.message.includes('feature_disabled')) {
      return `语音朗读功能当前不可用(${error.message})。`
    }
    if (error.status === 403) {
      return '需要先同意语音合成才能朗读。'
    }
    if (error.status === 400 && error.message.includes('budget')) {
      return '朗读内容超过单次长度限制,请缩小朗读范围。'
    }
    return error.message
  }
  return error instanceof Error ? error.message : '朗读失败,请稍后重试。'
}
