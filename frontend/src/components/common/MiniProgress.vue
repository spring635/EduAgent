<template>
  <div
    class="mini-progress"
    :class="`mini-progress--${tone}`"
    :style="{
      '--progress-value': `${safePercentage}%`,
      '--progress-height': `${height}px`,
    }"
    role="progressbar"
    :aria-valuenow="safePercentage"
    aria-valuemin="0"
    aria-valuemax="100"
  >
    <span class="mini-progress__bar" />
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'

type MiniProgressTone = 'blue' | 'green' | 'purple' | 'amber'

const props = withDefaults(defineProps<{
  percentage: number
  tone?: MiniProgressTone
  height?: number
}>(), {
  tone: 'blue',
  height: 6,
})

const safePercentage = computed(() => Math.min(100, Math.max(0, Math.round(props.percentage))))
</script>

<style scoped lang="scss">
.mini-progress {
  --progress-track: #e8eef9;
  --progress-fill: #1268f3;

  width: 100%;
  height: var(--progress-height);
  overflow: hidden;
  border-radius: 999px;
  background: var(--progress-track);
}

.mini-progress__bar {
  display: block;
  width: var(--progress-value);
  height: 100%;
  border-radius: inherit;
  background: var(--progress-fill);
  box-shadow: 0 3px 10px color-mix(in srgb, var(--progress-fill) 22%, transparent);
  transition: width 0.35s ease;
}

.mini-progress--blue {
  --progress-fill: #1268f3;
}

.mini-progress--green {
  --progress-fill: #10b981;
}

.mini-progress--purple {
  --progress-fill: #8b5cf6;
}

.mini-progress--amber {
  --progress-fill: #f59e0b;
}
</style>
