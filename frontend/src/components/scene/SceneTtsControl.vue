<template>
  <section class="scene-tts" data-testid="scene-tts-control" aria-label="本地语音讲解控制">
    <header class="scene-tts__header">
      <div>
        <span class="scene-tts__eyebrow">可撤回本地语音</span>
        <h3>语音讲解</h3>
      </div>
      <span class="scene-tts__scope">{{ scopeLabel }}</span>
    </header>

    <p class="scene-tts__description">
      默认未启用。只有你明确同意后，才能为当前 Scene 请求一次本地语音；服务端会强制单 Action、字符数和预算限制。
    </p>

    <p v-if="message" class="scene-tts__message" :class="{ 'scene-tts__message--error': isError }" role="status">
      {{ message }}
    </p>

    <div class="scene-tts__actions">
      <button
        v-if="!consentGranted"
        type="button"
        class="scene-tts__button"
        data-testid="tts-consent-grant"
        :disabled="busy"
        @click="setConsent(true)"
      >
        同意本地语音合成
      </button>
      <template v-else>
        <button
          type="button"
          class="scene-tts__button"
          data-testid="tts-generate"
          :disabled="busy"
          @click="generateAudio"
        >
          {{ generating ? '正在请求当前场景语音…' : '生成当前场景语音' }}
        </button>
        <button
          type="button"
          class="scene-tts__button scene-tts__button--ghost"
          data-testid="tts-consent-revoke"
          :disabled="busy"
          @click="setConsent(false)"
        >
          撤回同意并禁用现有音频
        </button>
      </template>
    </div>

    <div v-if="artifact" class="scene-tts__artifact">
      <div>
        <strong>当前场景语音已生成</strong>
        <span>provider：{{ artifact.provider }} · 时长：{{ artifact.duration_seconds.toFixed(1) }} 秒</span>
      </div>
      <button
        v-if="!audioUrl"
        type="button"
        class="scene-tts__button scene-tts__button--ghost"
        data-testid="tts-load-play"
        :disabled="busy"
        @click="loadAudio"
      >
        认证加载并播放
      </button>
    </div>

    <audio
      v-if="audioUrl"
      class="scene-tts__audio"
      :src="audioUrl"
      controls
      preload="none"
      data-testid="tts-audio"
    >
      当前浏览器不支持音频播放。
    </audio>

    <p class="scene-tts__footnote">
      撤回成功后，页面立即清除本地播放地址；服务端随后拒绝下载并删除或重试清理既有音频。
    </p>
  </section>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, ref } from 'vue'
import {
  downloadStage14Artifact,
  generateSceneSpeechAudio,
  recordTtsConsent,
  type SceneSpeechAudioResult,
  type Stage14DataScope,
} from '@/api/stage14'
import { ApiRequestError } from '@/api/request'

const props = defineProps<{
  courseId: number
  sceneId: string
  scope: Stage14DataScope
}>()

const consentGranted = ref(false)
const artifact = ref<SceneSpeechAudioResult | null>(null)
const audioUrl = ref('')
const message = ref('')
const isError = ref(false)
const busyOperation = ref<'consent' | 'generate' | 'download' | null>(null)

const busy = computed(() => busyOperation.value !== null)
const generating = computed(() => busyOperation.value === 'generate')
const scopeLabel = computed(() => ({
  formal: '正式范围',
  demo: 'Demo 演示范围',
  test: '测试范围',
}[props.scope]))

onBeforeUnmount(clearLocalAudio)

async function setConsent(granted: boolean) {
  if (busy.value) return
  busyOperation.value = 'consent'
  message.value = ''
  try {
    const result = await recordTtsConsent(granted)
    if (result.consent_granted !== granted) {
      throw new Error('服务端返回的语音同意状态不一致。')
    }
    consentGranted.value = granted
    if (granted) {
      isError.value = false
      message.value = '已记录本地语音同意。仍需点击“生成当前场景语音”才会发起一次请求。'
    } else {
      clearLocalAudio()
      artifact.value = null
      isError.value = false
      message.value = '已撤回同意：现有音频已在本页禁用，服务端将拒绝下载并执行清理。'
    }
  } catch (error) {
    isError.value = true
    message.value = ttsErrorMessage(error, granted ? '记录语音同意失败。' : '撤回语音同意失败。')
  } finally {
    busyOperation.value = null
  }
}

async function generateAudio() {
  if (!consentGranted.value || busy.value) return
  busyOperation.value = 'generate'
  message.value = ''
  try {
    const result = await generateSceneSpeechAudio(props.courseId, props.sceneId, props.scope)
    if (!Array.isArray(result) || result.length !== 1 || !isValidArtifact(result[0])) {
      throw new Error('服务端返回的语音产物不符合单 Action 合同，未提供下载或播放。')
    }
    clearLocalAudio()
    artifact.value = result[0]
    isError.value = false
    message.value = '当前场景语音已生成。请点击“认证加载并播放”取得一次受权限复核的音频流。'
  } catch (error) {
    isError.value = true
    message.value = ttsErrorMessage(error, '当前场景语音生成失败。')
  } finally {
    busyOperation.value = null
  }
}

async function loadAudio() {
  if (!artifact.value || busy.value) return
  busyOperation.value = 'download'
  message.value = ''
  try {
    const download = await downloadStage14Artifact(artifact.value.download_url)
    if (!(download.blob instanceof Blob)) {
      throw new Error('服务端未返回可播放的音频文件。')
    }
    clearLocalAudio()
    audioUrl.value = URL.createObjectURL(download.blob)
    isError.value = false
    message.value = '已通过认证下载加载音频；浏览器不会自动播放。'
  } catch (error) {
    isError.value = true
    message.value = ttsErrorMessage(error, '音频不可用，可能已撤回、过期或未通过完整性校验。')
  } finally {
    busyOperation.value = null
  }
}

function clearLocalAudio() {
  if (audioUrl.value) {
    URL.revokeObjectURL(audioUrl.value)
    audioUrl.value = ''
  }
}

function isValidArtifact(value: unknown): value is SceneSpeechAudioResult {
  if (!value || typeof value !== 'object') return false
  const candidate = value as Record<string, unknown>
  return typeof candidate.artifact_uuid === 'string'
    && typeof candidate.action_id === 'string'
    && typeof candidate.download_url === 'string'
    && typeof candidate.duration_seconds === 'number'
    && typeof candidate.text_hash === 'string'
    && typeof candidate.provider === 'string'
}

function ttsErrorMessage(error: unknown, fallback: string): string {
  if (error instanceof ApiRequestError) {
    if (error.message.includes('feature_disabled')) {
      return `功能当前不可用（${error.message}），未生成 fallback 音频。`
    }
    if (error.status === 400) {
      return `服务端拒绝了本次语音请求（可能为 feature_disabled 或单 Action 门禁）：${error.message}`
    }
    return error.message
  }
  return error instanceof Error ? error.message : fallback
}
</script>

<style scoped>
.scene-tts {
  display: grid;
  gap: 12px;
  margin-bottom: 14px;
  padding: 15px 16px;
  border: 1px solid #bfdbfe;
  border-radius: 12px;
  background:
    linear-gradient(135deg, rgba(239, 246, 255, 0.92), rgba(255, 255, 255, 0.96)),
    linear-gradient(90deg, rgba(37, 99, 235, 0.06) 1px, transparent 1px);
  background-size: auto, 22px 22px;
}

.scene-tts__header,
.scene-tts__actions,
.scene-tts__artifact {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.scene-tts__eyebrow {
  display: block;
  margin-bottom: 3px;
  color: #2563eb;
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.08em;
}

.scene-tts h3 { margin: 0; color: #1e3a5f; font-size: 16px; }
.scene-tts__scope { padding: 3px 8px; border-radius: 999px; background: #dbeafe; color: #1d4ed8; font-size: 12px; }
.scene-tts__description,
.scene-tts__footnote { margin: 0; color: #475569; font-size: 13px; line-height: 1.65; }
.scene-tts__footnote { color: #64748b; font-size: 12px; }

.scene-tts__button {
  border: 1px solid #2563eb;
  border-radius: 7px;
  padding: 7px 11px;
  color: #fff;
  background: #2563eb;
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
}

.scene-tts__button--ghost { border-color: #93c5fd; color: #1d4ed8; background: #fff; }
.scene-tts__button:disabled { opacity: 0.58; cursor: not-allowed; }

.scene-tts__message { margin: 0; padding: 9px 10px; border-left: 3px solid #60a5fa; color: #1e40af; background: rgba(219, 234, 254, 0.52); font-size: 13px; line-height: 1.6; }
.scene-tts__message--error { border-left-color: #ef4444; color: #991b1b; background: #fef2f2; }
.scene-tts__artifact { padding-top: 2px; color: #475569; font-size: 12px; }
.scene-tts__artifact strong { display: block; color: #1e3a5f; font-size: 13px; }
.scene-tts__artifact span { display: block; margin-top: 2px; }
.scene-tts__audio { width: 100%; }

@media (max-width: 640px) {
  .scene-tts__header,
  .scene-tts__artifact { align-items: flex-start; flex-direction: column; }
  .scene-tts__actions { align-items: stretch; flex-direction: column; }
  .scene-tts__button { width: 100%; }
}
</style>
