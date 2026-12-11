<template>
  <div class="read-aloud" data-testid="read-aloud-control" role="group" aria-label="语音朗读控制">
    <button
      type="button"
      class="read-aloud__button"
      :class="{ 'read-aloud__button--active': isPlaying }"
      data-testid="read-aloud-toggle"
      :disabled="isBusy || !hasTarget"
      @click="onToggle"
    >
      {{ buttonLabel }}
    </button>

    <p
      v-if="statusMessage"
      class="read-aloud__message"
      :class="{ 'read-aloud__message--error': status === 'error' }"
      role="status"
      data-testid="read-aloud-status"
    >
      {{ statusMessage }}
    </p>
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { ElMessageBox } from 'element-plus'
import { setTtsConsent } from '@/api/tts'
import { ApiRequestError } from '@/api/request'
import { useReadAloud } from '@/composables/useReadAloud'

const props = defineProps<{
  /** 朗读目标容器(视图以模板 ref 绑定);为空时按钮禁用。 */
  target: HTMLElement | null
  /** 朗读来源标识,写入产物审计 meta。 */
  context: string
  /** 课程上下文;学情报告等无课程页面不传。 */
  courseId?: number
}>()

const CONSENT_PROMPT =
  '生成朗读需要记录一次语音合成同意：服务端将把当前页面文本合成为语音并生成可撤回的音频文件，' +
  '撤回同意会删除已生成的音频。是否同意并朗读？'

const consentGranted = ref(false)

const hasTarget = computed(() => props.target !== null)

const { status, statusMessage, isBusy, isPlaying, start, stop } = useReadAloud(
  () => props.target?.innerText ?? '',
  { context: props.context, courseId: props.courseId },
)

const buttonLabel = computed(() => {
  if (isBusy.value) return '正在生成朗读…'
  if (isPlaying.value) return '⏹ 停止朗读'
  return '🔊 朗读本文'
})

async function onToggle() {
  if (isBusy.value) return
  if (isPlaying.value) {
    stop()
    return
  }
  if (!consentGranted.value) {
    const agreed = await requestConsent()
    if (!agreed) return
  }
  await start()
}

async function requestConsent(): Promise<boolean> {
  try {
    await ElMessageBox.confirm(CONSENT_PROMPT, '语音朗读', {
      confirmButtonText: '同意并朗读',
      cancelButtonText: '取消',
      type: 'info',
    })
  } catch {
    return false
  }
  try {
    await setTtsConsent(true)
    consentGranted.value = true
    return true
  } catch (error) {
    status.value = 'error'
    statusMessage.value =
      error instanceof ApiRequestError && error.message.includes('feature_disabled')
        ? `语音朗读功能当前不可用(${error.message})。`
        : '记录语音同意失败,请稍后重试。'
    return false
  }
}
</script>

<style scoped>
.read-aloud {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.read-aloud__button {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  border: 1px solid #93c5fd;
  border-radius: 7px;
  padding: 6px 12px;
  color: #1d4ed8;
  background: #fff;
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
}

.read-aloud__button--active {
  border-color: #2563eb;
  color: #fff;
  background: #2563eb;
}

.read-aloud__button:disabled {
  opacity: 0.58;
  cursor: not-allowed;
}

.read-aloud__message {
  margin: 0;
  padding: 4px 10px;
  border-left: 3px solid #60a5fa;
  color: #1e40af;
  background: rgba(219, 234, 254, 0.52);
  font-size: 12px;
  line-height: 1.6;
}

.read-aloud__message--error {
  border-left-color: #ef4444;
  color: #991b1b;
  background: #fef2f2;
}
</style>
