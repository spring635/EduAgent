<template>
  <footer
    class="ea-footer"
    :class="{ 'ea-footer--compact': compact }"
  >
    <div class="ea-footer__inner">
      <div class="ea-footer__brand-block">
        <EduAgentBrand size="footer" />
        <p>专注于 RAG 和多智能体教育平台，<br>让学习更高效，成长更可持续。</p>
      </div>

      <p class="ea-footer__copyright">
        © 2025 EduAgent，保留所有权利。
      </p>

      <nav
        class="ea-footer__links"
        aria-label="页脚信息"
      >
        <button
          v-for="item in footerLinks"
          :key="item"
          type="button"
          class="ea-footer__link-button"
          data-testid="footer-link"
          @click="handleFooterAction"
        >{{ item }}</button>
      </nav>
    </div>
  </footer>
</template>

<script setup lang="ts">
import { ElMessage } from 'element-plus'
import EduAgentBrand from './EduAgentBrand.vue'

withDefaults(defineProps<{
  compact?: boolean
}>(), {
  compact: false,
})

const footerLinks = ['关于我们', '帮助中心', '隐私政策', '联系我们']

function handleFooterAction() {
  ElMessage.info('暂未添加')
}
</script>

<style scoped lang="scss">
.ea-footer {
  min-height: var(--ea-footer-min-height);
  color: var(--ea-text-secondary);
  border-top: 1px solid var(--ea-border-light);
  background: var(--ea-bg-white);
}

.ea-footer__inner {
  position: relative;
  display: grid;
  grid-template-columns: minmax(250px, 1fr) auto minmax(360px, 1fr);
  align-items: center;
  min-height: calc(var(--ea-footer-min-height) - 1px);
  padding: 18px clamp(52px, 8vw, 128px);
}

.ea-footer__brand-block {
  align-self: start;
  justify-self: start;
  padding-top: 2px;
}

.ea-footer__brand-block p {
  margin-top: 9px;
  font-size: 12px;
  line-height: 1.65;
}

.ea-footer__copyright {
  align-self: end;
  padding-bottom: 8px;
  font-size: 12px;
  white-space: nowrap;
}

.ea-footer__links {
  display: flex;
  justify-self: end;
  gap: clamp(34px, 4vw, 58px);
  font-size: 12px;
  white-space: nowrap;
}

.ea-footer__links button {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: 44px;
  color: inherit;
  font: inherit;
  transition: color 0.18s ease;
}

.ea-footer__links button:hover,
.ea-footer__links button:focus-visible {
  color: #0754fe;
}

.ea-footer__links button:focus-visible {
  outline: 2px solid rgba(7, 84, 254, 0.24);
  outline-offset: 4px;
}

.ea-footer--compact {
  height: 103px;
  min-height: 103px;
  overflow: hidden;
}

.ea-footer--compact .ea-footer__inner {
  height: 102px;
  min-height: 0;
  padding: 12px 147px 12px 134px;
}

.ea-footer--compact .ea-footer__brand-block {
  position: relative;
  top: -3px;
  line-height: 1;
}

.ea-footer--compact .ea-footer__brand-block p {
  margin-top: 7px;
  font-size: 13px;
  letter-spacing: 0.25px;
}

.ea-footer--compact .ea-footer__copyright {
  position: relative;
  left: -17px;
  padding-bottom: 17px;
  font-size: 13px;
}

.ea-footer--compact .ea-footer__links {
  position: relative;
  left: -4px;
  align-self: start;
  padding-top: 10px;
  font-size: 13px;
}

@media (max-width: 900px) {
  .ea-footer--compact {
    height: auto;
    overflow: visible;
  }

  .ea-footer__inner {
    grid-template-columns: 1fr;
    gap: 18px;
    padding: 28px 24px;
    text-align: center;
  }

  .ea-footer__brand-block,
  .ea-footer__copyright,
  .ea-footer__links {
    justify-self: center;
  }

  .ea-footer__brand-block {
    align-self: center;
    padding-top: 0;
  }

  .ea-footer__copyright {
    order: 3;
    padding: 0;
  }

  .ea-footer--compact .ea-footer__inner {
    height: auto;
    min-height: calc(var(--ea-footer-min-height) - 1px);
    padding: 28px 24px;
  }

  .ea-footer--compact .ea-footer__copyright {
    left: 0;
    padding: 0;
  }

  .ea-footer--compact .ea-footer__links {
    left: 0;
    align-self: center;
    padding-top: 0;
  }
}
</style>
