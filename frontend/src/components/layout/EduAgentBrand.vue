<template>
  <span
    class="ea-brand"
    :class="`ea-brand--${size}`"
  >
    <span
      class="ea-brand__mark"
      aria-hidden="true"
    >
      <el-icon><Reading /></el-icon>
    </span>
    <span class="ea-brand__name">EduAgent</span>
  </span>
</template>

<script setup lang="ts">
import { Reading } from '@element-plus/icons-vue'

withDefaults(defineProps<{
  size?: 'hero' | 'header' | 'footer'
}>(), {
  size: 'header',
})
</script>

<style scoped lang="scss">
.ea-brand {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  color: #0b0d12;
  line-height: 1;
  white-space: nowrap;
}

.ea-brand__mark {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  color: var(--ea-primary);

  :deep(svg) {
    stroke-width: 1.65;
  }
}

.ea-brand__name {
  font-weight: 700;
  letter-spacing: -0.01em;
}

.ea-brand--header {
  .ea-brand__mark {
    width: 36px;
    height: 36px;
    font-size: 36px;
  }

  .ea-brand__name {
    font-size: 23px;
  }
}

.ea-brand--hero {
  gap: 16px;

  .ea-brand__mark {
    width: 60px;
    height: 60px;
    font-size: 60px;
  }

  .ea-brand__name {
    font-size: 46px;
    font-weight: 800;
    letter-spacing: -0.02em;
  }
}

.ea-brand--footer {
  .ea-brand__mark {
    width: 31px;
    height: 31px;
    font-size: 31px;
  }

  .ea-brand__name {
    font-size: 17px;
  }
}

@media (max-width: 760px) {
  .ea-brand--hero {
    .ea-brand__mark {
      width: 52px;
      height: 52px;
      font-size: 52px;
    }

    .ea-brand__name {
      font-size: 38px;
    }
  }
}

@media (max-width: 480px) {
  .ea-brand--hero {
    gap: 12px;

    .ea-brand__mark {
      width: 44px;
      height: 44px;
      font-size: 44px;
    }

    .ea-brand__name {
      font-size: 32px;
    }
  }
}
</style>
