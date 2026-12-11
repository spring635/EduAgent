<template>
  <div
    ref="containerRef"
    class="audio-player"
    :class="{ 'audio-player--dark': isDark }"
    tabindex="0"
    role="group"
    aria-label="音频播放器"
    @keydown="handleKeydown"
  >
    <audio
      ref="audioRef"
      :src="src"
      :autoplay="autoPlay"
      preload="metadata"
      @play="onPlay"
      @pause="onPause"
      @ended="onEnded"
      @timeupdate="onTimeUpdate"
      @loadedmetadata="onLoadedMetadata"
      @error="onError"
      @waiting="onWaiting"
      @canplay="onCanPlay"
    />

    <!-- 播放/暂停按钮 -->
    <button
      type="button"
      class="audio-player__btn audio-player__play-btn"
      :disabled="isLoading && !hasError"
      :aria-label="isPlaying ? '暂停' : '播放'"
      @click="togglePlay"
    >
      <template v-if="hasError">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <circle cx="12" cy="12" r="10" />
          <line x1="12" y1="8" x2="12" y2="12" />
          <line x1="12" y1="16" x2="12.01" y2="16" />
        </svg>
      </template>
      <template v-else-if="isLoading">
        <svg class="audio-player__spinner" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
          <circle cx="12" cy="12" r="10" stroke-opacity="0.25" />
          <path d="M12 2a10 10 0 0 1 10 10" stroke-linecap="round" />
        </svg>
      </template>
      <template v-else-if="isPlaying">
        <svg viewBox="0 0 24 24" fill="currentColor">
          <rect x="6" y="4" width="4" height="16" rx="1" />
          <rect x="14" y="4" width="4" height="16" rx="1" />
        </svg>
      </template>
      <template v-else>
        <svg viewBox="0 0 24 24" fill="currentColor">
          <path d="M8 5.14v13.72a1 1 0 0 0 1.52.85l10.3-6.86a1 1 0 0 0 0-1.7L9.52 4.29A1 1 0 0 0 8 5.14z" />
        </svg>
      </template>
    </button>

    <!-- 进度条区域 -->
    <template v-if="showProgress">
      <span class="audio-player__time audio-player__time--current">
        {{ formatTime(currentTime) }}
      </span>

      <div class="audio-player__progress" @click="seekByClick">
        <div class="audio-player__progress-track">
          <div
            class="audio-player__progress-fill"
            :style="{ width: `${progressPercent}%` }"
          />
        </div>
        <input
          ref="progressInputRef"
          type="range"
          class="audio-player__progress-input"
          min="0"
          :max="duration || 0"
          step="0.1"
          :value="currentTime"
          :disabled="!duration"
          aria-label="播放进度"
          @input="onProgressInput"
          @change="onProgressChange"
        />
      </div>

      <span class="audio-player__time audio-player__time--total">
        {{ formatTime(duration) }}
      </span>
    </template>

    <!-- 音量控制 -->
    <template v-if="showVolume">
      <div
        class="audio-player__volume"
        @mouseenter="volumeHover = true"
        @mouseleave="volumeHover = false"
      >
        <button
          type="button"
          class="audio-player__btn"
          :aria-label="isMuted ? '取消静音' : '静音'"
          @click="toggleMute"
        >
          <svg v-if="isMuted || volume === 0" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5" />
            <line x1="23" y1="9" x2="17" y2="15" />
            <line x1="17" y1="9" x2="23" y2="15" />
          </svg>
          <svg v-else-if="volume < 50" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5" />
            <path d="M15.54 8.46a5 5 0 0 1 0 7.07" />
          </svg>
          <svg v-else viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5" />
            <path d="M15.54 8.46a5 5 0 0 1 0 7.07" />
            <path d="M19.07 4.93a10 10 0 0 1 0 14.14" />
          </svg>
        </button>
        <div
          class="audio-player__volume-slider"
          :class="{ 'audio-player__volume-slider--visible': volumeHover }"
        >
          <input
            type="range"
            min="0"
            max="100"
            :value="volume"
            aria-label="音量"
            @input="onVolumeInput"
          />
        </div>
      </div>
    </template>

    <!-- 语速调节 -->
    <template v-if="showSpeed">
      <div
        class="audio-player__speed"
        @mouseenter="speedOpen = true"
        @mouseleave="speedOpen = false"
      >
        <button
          type="button"
          class="audio-player__btn audio-player__speed-btn"
          :aria-label="`语速 ${playbackRate}x`"
          @click="speedOpen = !speedOpen"
        >
          {{ playbackRate }}x
        </button>
        <div
          class="audio-player__speed-menu"
          :class="{ 'audio-player__speed-menu--visible': speedOpen }"
          role="menu"
        >
          <button
            v-for="speed in speedOptions"
            :key="speed"
            type="button"
            class="audio-player__speed-option"
            :class="{ 'audio-player__speed-option--active': playbackRate === speed }"
            role="menuitem"
            @click="setPlaybackRate(speed)"
          >
            {{ speed }}x
          </button>
        </div>
      </div>
    </template>

    <!-- 错误状态提示 -->
    <div v-if="hasError" class="audio-player__error" role="alert">
      <span>加载失败</span>
      <button type="button" class="audio-player__retry" @click="retry">
        重试
      </button>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'

const props = withDefaults(defineProps<{
  src: string
  autoPlay?: boolean
  showSpeed?: boolean
  showVolume?: boolean
  showProgress?: boolean
}>(), {
  autoPlay: false,
  showSpeed: true,
  showVolume: true,
  showProgress: true,
})

const emit = defineEmits<{
  ended: []
  play: []
  pause: []
  timeupdate: [currentTime: number]
  loadedmetadata: [duration: number]
  error: []
}>()

const audioRef = ref<HTMLAudioElement | null>(null)
const containerRef = ref<HTMLDivElement | null>(null)
const progressInputRef = ref<HTMLInputElement | null>(null)

const isPlaying = ref(false)
const isLoading = ref(false)
const hasError = ref(false)
const currentTime = ref(0)
const duration = ref(0)
const volume = ref(80)
const isMuted = ref(false)
const playbackRate = ref(1)
const volumeHover = ref(false)
const speedOpen = ref(false)

const speedOptions = [0.5, 0.75, 1, 1.25, 1.5, 2]

const progressPercent = computed(() => {
  if (!duration.value) return 0
  return (currentTime.value / duration.value) * 100
})

const isDark = computed(() => {
  if (typeof window === 'undefined') return false
  const el = containerRef.value
  if (!el) return false
  return window.getComputedStyle(el).getPropertyValue('--ea-bg-page').trim() === '#0f172a'
    || el.closest('.dark') !== null
})

function formatTime(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds < 0) return '00:00'
  const mins = Math.floor(seconds / 60)
  const secs = Math.floor(seconds % 60)
  return `${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`
}

function togglePlay() {
  const audio = audioRef.value
  if (!audio || hasError.value) return
  if (audio.paused) {
    void audio.play()
  } else {
    audio.pause()
  }
}

function onPlay() {
  isPlaying.value = true
  hasError.value = false
  emit('play')
}

function onPause() {
  isPlaying.value = false
  emit('pause')
}

function onEnded() {
  isPlaying.value = false
  emit('ended')
}

function onTimeUpdate() {
  const audio = audioRef.value
  if (!audio) return
  currentTime.value = audio.currentTime
  emit('timeupdate', audio.currentTime)
}

function onLoadedMetadata() {
  const audio = audioRef.value
  if (!audio) return
  duration.value = audio.duration
  emit('loadedmetadata', audio.duration)
}

function onError() {
  hasError.value = true
  isLoading.value = false
  isPlaying.value = false
  emit('error')
}

function onWaiting() {
  isLoading.value = true
}

function onCanPlay() {
  isLoading.value = false
}

function onProgressInput(e: Event) {
  const target = e.target as HTMLInputElement
  const value = Number(target.value)
  currentTime.value = value
}

function onProgressChange(e: Event) {
  const audio = audioRef.value
  if (!audio) return
  const target = e.target as HTMLInputElement
  const value = Number(target.value)
  audio.currentTime = value
  currentTime.value = value
}

function seekByClick(e: MouseEvent) {
  const audio = audioRef.value
  const input = progressInputRef.value
  if (!audio || !input || !duration.value) return
  const rect = input.getBoundingClientRect()
  const percent = (e.clientX - rect.left) / rect.width
  const clamped = Math.min(1, Math.max(0, percent))
  const newTime = clamped * duration.value
  audio.currentTime = newTime
  currentTime.value = newTime
}

function toggleMute() {
  const audio = audioRef.value
  if (!audio) return
  isMuted.value = !isMuted.value
  audio.muted = isMuted.value
}

function onVolumeInput(e: Event) {
  const audio = audioRef.value
  if (!audio) return
  const target = e.target as HTMLInputElement
  const value = Number(target.value)
  volume.value = value
  audio.volume = value / 100
  if (value > 0 && isMuted.value) {
    isMuted.value = false
    audio.muted = false
  }
}

function setPlaybackRate(rate: number) {
  const audio = audioRef.value
  if (!audio) return
  playbackRate.value = rate
  audio.playbackRate = rate
  speedOpen.value = false
}

function retry() {
  const audio = audioRef.value
  if (!audio) return
  hasError.value = false
  isLoading.value = true
  audio.load()
}

function handleKeydown(e: KeyboardEvent) {
  const audio = audioRef.value
  if (!audio) return
  const target = e.target as HTMLElement
  if (target && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.isContentEditable)) {
    return
  }

  switch (e.key) {
    case ' ':
      e.preventDefault()
      togglePlay()
      break
    case 'ArrowLeft':
      e.preventDefault()
      audio.currentTime = Math.max(0, audio.currentTime - 5)
      break
    case 'ArrowRight':
      e.preventDefault()
      audio.currentTime = Math.min(duration.value, audio.currentTime + 5)
      break
    case 'ArrowUp':
      e.preventDefault()
      volume.value = Math.min(100, volume.value + 10)
      audio.volume = volume.value / 100
      if (volume.value > 0 && isMuted.value) {
        isMuted.value = false
        audio.muted = false
      }
      break
    case 'ArrowDown':
      e.preventDefault()
      volume.value = Math.max(0, volume.value - 10)
      audio.volume = volume.value / 100
      break
    case 'm':
    case 'M':
      e.preventDefault()
      toggleMute()
      break
  }
}

function handleGlobalKeydown(e: KeyboardEvent) {
  if (!containerRef.value) return
  const active = document.activeElement
  if (active === containerRef.value || containerRef.value.contains(active)) {
    handleKeydown(e)
  }
}

watch(() => props.src, () => {
  hasError.value = false
  isLoading.value = true
  currentTime.value = 0
  duration.value = 0
})

onMounted(() => {
  const audio = audioRef.value
  if (audio) {
    audio.volume = volume.value / 100
    audio.playbackRate = playbackRate.value
  }
  window.addEventListener('keydown', handleGlobalKeydown)
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', handleGlobalKeydown)
})

defineExpose({
  play: () => audioRef.value?.play(),
  pause: () => audioRef.value?.pause(),
  seek: (time: number) => {
    if (audioRef.value) audioRef.value.currentTime = time
  },
  audioElement: audioRef,
})
</script>

<style scoped>
.audio-player {
  --ap-bg: var(--ea-bg-white, #ffffff);
  --ap-border: var(--ea-border, #e4e8ee);
  --ap-text: var(--ea-text-primary, #0f172a);
  --ap-text-secondary: var(--ea-text-secondary, #64748b);
  --ap-primary: var(--ea-primary, #0754fe);
  --ap-primary-hover: var(--ea-primary-hover, #0648e8);
  --ap-track: var(--ea-progress-track, #e8ecf1);
  --ap-btn-hover: var(--ea-primary-soft, #eef4ff);
  --ap-error: var(--ea-danger, #ef4444);

  display: flex;
  align-items: center;
  gap: 10px;
  height: 48px;
  padding: 0 12px;
  border: 1px solid var(--ap-border);
  border-radius: var(--ea-radius-control, 8px);
  background: var(--ap-bg);
  color: var(--ap-text);
  font-size: 13px;
  font-family: var(--ea-font-family, system-ui, sans-serif);
  user-select: none;
  outline: none;
  transition: border-color 0.15s ease, box-shadow 0.15s ease;
}

.audio-player:focus-visible {
  border-color: var(--ap-primary);
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--ap-primary) 15%, transparent);
}

.audio-player--dark {
  --ap-bg: #1e293b;
  --ap-border: #334155;
  --ap-text: #e2e8f0;
  --ap-text-secondary: #94a3b8;
  --ap-primary: #60a5fa;
  --ap-primary-hover: #93c5fd;
  --ap-track: #334155;
  --ap-btn-hover: rgba(96, 165, 250, 0.15);
  --ap-error: #fca5a5;
}

.audio-player__btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 32px;
  height: 32px;
  padding: 0;
  color: var(--ap-text-secondary);
  cursor: pointer;
  border: none;
  border-radius: 6px;
  background: transparent;
  transition: color 0.15s ease, background 0.15s ease;
  flex-shrink: 0;
}

.audio-player__btn:hover:not(:disabled) {
  color: var(--ap-primary);
  background: var(--ap-btn-hover);
}

.audio-player__btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.audio-player__btn svg {
  width: 18px;
  height: 18px;
}

.audio-player__play-btn {
  width: 36px;
  height: 36px;
  color: var(--ap-primary);
  background: var(--ap-btn-hover);
}

.audio-player__play-btn:hover:not(:disabled) {
  color: #fff;
  background: var(--ap-primary);
}

.audio-player--dark .audio-player__play-btn:hover:not(:disabled) {
  background: var(--ap-primary);
  color: #0f172a;
}

.audio-player__play-btn svg {
  width: 20px;
  height: 20px;
}

.audio-player__spinner {
  animation: ap-spin 0.8s linear infinite;
}

@keyframes ap-spin {
  from { transform: rotate(0deg); }
  to { transform: rotate(360deg); }
}

.audio-player__time {
  font-size: 12px;
  font-variant-numeric: tabular-nums;
  color: var(--ap-text-secondary);
  white-space: nowrap;
  flex-shrink: 0;
}

.audio-player__time--current {
  min-width: 40px;
  text-align: right;
}

.audio-player__time--total {
  min-width: 40px;
}

.audio-player__progress {
  position: relative;
  flex: 1;
  height: 20px;
  display: flex;
  align-items: center;
  cursor: pointer;
}

.audio-player__progress-track {
  position: absolute;
  left: 0;
  right: 0;
  height: 4px;
  border-radius: 999px;
  background: var(--ap-track);
  overflow: hidden;
}

.audio-player__progress-fill {
  height: 100%;
  border-radius: inherit;
  background: linear-gradient(90deg, var(--ap-primary), color-mix(in srgb, var(--ap-primary) 60%, #60a5fa));
  transition: width 0.1s linear;
}

.audio-player__progress-input {
  position: relative;
  width: 100%;
  height: 20px;
  margin: 0;
  padding: 0;
  -webkit-appearance: none;
  appearance: none;
  background: transparent;
  cursor: pointer;
  z-index: 1;
  opacity: 0;
}

.audio-player__progress-input::-webkit-slider-thumb {
  -webkit-appearance: none;
  width: 14px;
  height: 14px;
  border-radius: 50%;
  background: var(--ap-primary);
  border: 2px solid #fff;
  box-shadow: 0 1px 4px rgba(0, 0, 0, 0.2);
  cursor: pointer;
}

.audio-player__progress-input::-moz-range-thumb {
  width: 14px;
  height: 14px;
  border-radius: 50%;
  background: var(--ap-primary);
  border: 2px solid #fff;
  box-shadow: 0 1px 4px rgba(0, 0, 0, 0.2);
  cursor: pointer;
}

.audio-player__progress:hover .audio-player__progress-input {
  opacity: 1;
}

.audio-player__volume {
  position: relative;
  display: flex;
  align-items: center;
  flex-shrink: 0;
}

.audio-player__volume-slider {
  position: absolute;
  left: 50%;
  bottom: calc(100% + 6px);
  transform: translateX(-50%) scaleY(0.8);
  width: 32px;
  height: 80px;
  padding: 8px 0;
  border: 1px solid var(--ap-border);
  border-radius: 8px;
  background: var(--ap-bg);
  box-shadow: 0 4px 12px rgba(0, 0, 0, 0.1);
  opacity: 0;
  visibility: hidden;
  transition: opacity 0.15s ease, transform 0.15s ease, visibility 0.15s;
  z-index: 10;
}

.audio-player__volume-slider--visible {
  opacity: 1;
  visibility: visible;
  transform: translateX(-50%) scaleY(1);
}

.audio-player__volume-slider input[type="range"] {
  width: 80px;
  height: 32px;
  margin: 0;
  padding: 0;
  -webkit-appearance: none;
  appearance: none;
  background: transparent;
  transform: rotate(-90deg);
  transform-origin: center;
  cursor: pointer;
}

.audio-player__volume-slider input[type="range"]::-webkit-slider-runnable-track {
  height: 4px;
  border-radius: 999px;
  background: var(--ap-track);
}

.audio-player__volume-slider input[type="range"]::-webkit-slider-thumb {
  -webkit-appearance: none;
  width: 14px;
  height: 14px;
  margin-top: -5px;
  border-radius: 50%;
  background: var(--ap-primary);
  border: 2px solid #fff;
  box-shadow: 0 1px 4px rgba(0, 0, 0, 0.2);
  cursor: pointer;
}

.audio-player__volume-slider input[type="range"]::-moz-range-track {
  height: 4px;
  border-radius: 999px;
  background: var(--ap-track);
}

.audio-player__volume-slider input[type="range"]::-moz-range-thumb {
  width: 14px;
  height: 14px;
  border-radius: 50%;
  background: var(--ap-primary);
  border: 2px solid #fff;
  box-shadow: 0 1px 4px rgba(0, 0, 0, 0.2);
  cursor: pointer;
}

.audio-player__speed {
  position: relative;
  flex-shrink: 0;
}

.audio-player__speed-btn {
  width: auto;
  min-width: 40px;
  padding: 0 8px;
  font-size: 12px;
  font-weight: 600;
}

.audio-player__speed-menu {
  position: absolute;
  right: 0;
  bottom: calc(100% + 6px);
  min-width: 80px;
  padding: 4px;
  border: 1px solid var(--ap-border);
  border-radius: 8px;
  background: var(--ap-bg);
  box-shadow: 0 4px 12px rgba(0, 0, 0, 0.1);
  opacity: 0;
  visibility: hidden;
  transform: translateY(4px);
  transition: opacity 0.15s ease, transform 0.15s ease, visibility 0.15s;
  z-index: 10;
}

.audio-player__speed-menu--visible {
  opacity: 1;
  visibility: visible;
  transform: translateY(0);
}

.audio-player__speed-option {
  display: block;
  width: 100%;
  padding: 6px 10px;
  color: var(--ap-text);
  font-size: 12px;
  text-align: left;
  cursor: pointer;
  border: none;
  border-radius: 4px;
  background: transparent;
  transition: background 0.15s ease, color 0.15s ease;
}

.audio-player__speed-option:hover {
  background: var(--ap-btn-hover);
  color: var(--ap-primary);
}

.audio-player__speed-option--active {
  color: var(--ap-primary);
  font-weight: 600;
  background: var(--ap-btn-hover);
}

.audio-player__error {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-left: auto;
  color: var(--ap-error);
  font-size: 12px;
  flex-shrink: 0;
}

.audio-player__retry {
  padding: 2px 8px;
  color: var(--ap-primary);
  font-size: 12px;
  cursor: pointer;
  border: 1px solid var(--ap-border);
  border-radius: 4px;
  background: transparent;
  transition: background 0.15s ease;
}

.audio-player__retry:hover {
  background: var(--ap-btn-hover);
}
</style>
