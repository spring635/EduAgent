<template>
  <span
    class="icon-badge"
    :class="[
      `icon-badge--${tone}`,
      `icon-badge--${size}`,
      `icon-badge--${shape}`,
      { 'icon-badge--solid': solid },
    ]"
  >
    <slot />
  </span>
</template>

<script setup lang="ts">
type IconBadgeTone = 'blue' | 'cyan' | 'green' | 'purple' | 'amber' | 'red' | 'gray'
type IconBadgeSize = 'sm' | 'md' | 'lg' | 'xl'
type IconBadgeShape = 'square' | 'circle'

withDefaults(defineProps<{
  tone?: IconBadgeTone
  size?: IconBadgeSize
  shape?: IconBadgeShape
  solid?: boolean
}>(), {
  tone: 'blue',
  size: 'md',
  shape: 'square',
  solid: false,
})
</script>

<style scoped lang="scss">
.icon-badge {
  --badge-bg: #eff6ff;
  --badge-color: #1268f3;
  --badge-solid-bg: #1268f3;

  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex: 0 0 auto;
  color: var(--badge-color);
  background: var(--badge-bg);
  transition:
    color 0.2s ease,
    background 0.2s ease,
    transform 0.2s ease;
}

.icon-badge :deep(.el-icon),
.icon-badge :deep(svg) {
  width: 1em;
  height: 1em;
}

.icon-badge--sm {
  width: 28px;
  height: 28px;
  font-size: 15px;
}

.icon-badge--md {
  width: 40px;
  height: 40px;
  font-size: 21px;
}

.icon-badge--lg {
  width: 52px;
  height: 52px;
  font-size: 26px;
}

.icon-badge--xl {
  width: 60px;
  height: 60px;
  font-size: 30px;
}

.icon-badge--square {
  border-radius: 12px;
}

.icon-badge--circle {
  border-radius: 999px;
}

.icon-badge--solid {
  color: #fff;
  background: var(--badge-solid-bg);
}

.icon-badge--blue {
  --badge-bg: #eaf2ff;
  --badge-color: #1268f3;
  --badge-solid-bg: linear-gradient(135deg, #1475ff 0%, #0058f0 100%);
}

.icon-badge--cyan {
  --badge-bg: #e7fbff;
  --badge-color: #08a7c5;
  --badge-solid-bg: linear-gradient(135deg, #16c7df 0%, #09a2ca 100%);
}

.icon-badge--green {
  --badge-bg: #e7fbf2;
  --badge-color: #11b981;
  --badge-solid-bg: linear-gradient(135deg, #1fd6a0 0%, #10b981 100%);
}

.icon-badge--purple {
  --badge-bg: #f1e8ff;
  --badge-color: #9147ff;
  --badge-solid-bg: linear-gradient(135deg, #a45cff 0%, #7b3ff2 100%);
}

.icon-badge--amber {
  --badge-bg: #fff3d8;
  --badge-color: #f4a300;
  --badge-solid-bg: linear-gradient(135deg, #ffba26 0%, #f59e0b 100%);
}

.icon-badge--red {
  --badge-bg: #ffecef;
  --badge-color: #f05268;
  --badge-solid-bg: linear-gradient(135deg, #ff6b7d 0%, #ef445d 100%);
}

.icon-badge--gray {
  --badge-bg: #f1f5fb;
  --badge-color: #7890b5;
  --badge-solid-bg: linear-gradient(135deg, #95a7c6 0%, #667995 100%);
}
</style>
