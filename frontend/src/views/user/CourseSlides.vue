<template>
  <div class="course-slides-page course-slides-page--redesign" :class="{ 'course-slides-page--notes-open': notesOpen }">
    <header class="slides-topbar">
      <button
        type="button"
        class="slides-topbar__back"
        data-testid="back-to-course"
        @click="handleBackToCourse"
      >
        <el-icon><Back /></el-icon>
        <span>返回课程列表</span>
      </button>

      <div class="slides-topbar__course">
        <strong>{{ courseTitle }}</strong>
        <span>{{ activeGroupTitle }}</span>
      </div>

      <div class="slides-topbar__actions">
        <div class="slides-progress-control">
          <button
            type="button"
            data-testid="toggle-progress"
            :aria-expanded="progressOpen"
            @click="progressOpen = !progressOpen"
          >
            <el-icon><PieChart /></el-icon>
            <span>学习进度</span>
          </button>
          <div v-if="progressOpen" class="slides-progress-popover" role="status">
            <strong>{{ displayedProgress }}%</strong>
            <span>第 {{ Math.min(currentSlideIndex + 1, activeSlides.length) }} / {{ activeSlides.length }} 页</span>
          </div>
        </div>
        <button
          type="button"
          data-testid="toggle-narration"
          :class="{ 'is-active': narrationPanelOpen }"
          @click="toggleNarrationPanel"
        >
          <el-icon><Reading /></el-icon>
          <span>语音朗读</span>
        </button>
        <el-dropdown trigger="click" @command="handleExportCommand">
          <el-button
            type="primary"
            size="default"
            :icon="Download"
            :loading="pptxExportLoading"
            :disabled="pptxExportLoading"
            data-testid="export-dropdown-btn"
          >
            {{ pptxExportLoading ? '导出中…' : '下载 PPT' }}
            <el-icon class="el-icon--right"><ArrowDown /></el-icon>
          </el-button>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item command="pptx" data-testid="export-pptx-item">
                下载 PPTX（演示文稿）
              </el-dropdown-item>
              <el-dropdown-item command="html" data-testid="export-html-item" :disabled="!canExportHtml">
                下载 HTML 演示文稿
              </el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
        <button type="button" @click="handleToggleFullscreen">
          <el-icon><FullScreen /></el-icon>
          <span>{{ isFullscreen ? '退出全屏' : '全屏' }}</span>
        </button>
      </div>
    </header>

    <section
      v-if="seedNoticeOpen"
      class="typed-block-seed-dialog"
      role="alertdialog"
      aria-modal="true"
      aria-labelledby="typed-block-seed-dialog-title"
      data-testid="typed-block-seed-dialog"
    >
      <h2 id="typed-block-seed-dialog-title">Seed 演示数据提示</h2>
      <p>当前结构化内容包含 Seed 固定演示数据，不是本次现场真实模型生成，不能作为正式内容发布。</p>
      <button type="button" data-testid="typed-block-seed-dialog-ack" @click="seedNoticeOpen = false">
        我已知晓
      </button>
    </section>

    <div v-if="loading" class="slides-state">
      <div class="courseware-loading__stage">
        <strong>课堂舞台加载中</strong>
        <span>正在准备结构化课件与播放状态...</span>
      </div>
      <el-skeleton :rows="12" animated />
    </div>

    <div v-else-if="errorMessage" class="slides-state slides-state--message">
      <EmptyState title="课件加载失败" :description="errorMessage">
        <template #action>
          <button data-testid="retry-courseware" type="button" class="slides-primary-button" @click="loadSlides(routeCourseId)">
            重新加载
          </button>
        </template>
      </EmptyState>
    </div>

    <div v-else-if="coursewareStatus === 'unavailable'" class="slides-state slides-state--message">
      <EmptyState title="结构化课件暂不可用" :description="coursewareErrorText">
        <template #action>
          <button type="button" class="slides-primary-button" @click="handleBackToCourse">返回课程</button>
        </template>
      </EmptyState>
    </div>

    <div class="slides-workspace slides-workspace--redesign" :class="{ 'slides-workspace--notes-open': notesOpen }">
      <!-- Left: Directory (chapter grouped) -->
      <aside
        class="slides-directory slides-directory--grouped"
        :class="{
          'slides-directory--closed': !directoryOpen,
          [`slides-directory--view-${directoryViewMode}`]: true,
        }"
      >
        <header class="slides-directory__heading">
          <div>
            <el-icon><List /></el-icon>
            <strong>课件目录</strong>
          </div>
          <div class="slides-directory__heading-actions">
            <button
              v-if="directoryOpen && directoryViewMode === 'list'"
              type="button"
              class="slides-directory__view-toggle"
              data-testid="directory-toggle-thumbnails"
              :aria-label="`切换到缩略图视图（共 ${totalSlideCount} 张）`"
              :title="`切换到缩略图视图（共 ${totalSlideCount} 张）`"
              @click="switchDirectoryView('thumbnails')"
            >
              <el-icon><Picture /></el-icon>
            </button>
            <button
              v-if="directoryOpen && directoryViewMode === 'thumbnails'"
              type="button"
              class="slides-directory__view-toggle"
              data-testid="directory-toggle-list"
              aria-label="切换到目录视图"
              title="切换到目录视图"
              @click="switchDirectoryView('list')"
            >
              <el-icon><Menu /></el-icon>
            </button>
          </div>
        </header>

        <div v-if="directoryOpen" class="slides-directory__body">
          <div v-if="loading" class="slides-directory__skeleton" data-testid="directory-skeleton">
            <el-skeleton :rows="7" animated />
          </div>

          <div
            v-else-if="!hasDirectorySlides"
            class="slides-directory__empty"
            data-testid="directory-empty-generating"
            role="status"
          >
            <div class="slides-directory__empty-icon">
              <el-icon class="is-rotating"><Loading /></el-icon>
            </div>
            <p>课件生成中…</p>
            <span>新页面将自动出现</span>
          </div>

          <template v-else-if="directoryViewMode === 'thumbnails'">
            <template
              v-for="entry in directoryEntries"
              :key="entry.kind === 'group' ? `thumb-${entry.group.key}` : `thumb-generating-${entry.order}`"
            >
              <div
                v-if="entry.kind === 'group'"
                class="slide-thumbnail-group"
              >
                <header class="slide-thumbnail-group__heading">
                  <strong>{{ entry.group.title }}</strong>
                  <span>{{ entry.group.slides.length }} 张</span>
                </header>
                <div class="slide-thumbnail-grid">
                  <button
                    v-for="slide in entry.group.slides"
                    :key="`thumb-slide-${(slide as any).slide_id || slide.slide_no}`"
                    type="button"
                    class="slide-thumbnail-card"
                    :class="{ 'slide-thumbnail-card--active': isSlideActive(slide) }"
                    :data-testid="`slide-thumbnail-${slide.slide_no}`"
                    :data-slide-no="slide.slide_no"
                    :aria-current="isSlideActive(slide) ? 'page' : undefined"
                    @click="handleDirectorySlideClick(slide, entry.group)"
                  >
                    <div class="slide-thumbnail-card__preview">
                      <!-- 视觉 fixture 模式：后端没有真实缩略图，按幻灯片内容渲染一张"模拟缩略图" -->
                      <div
                        v-if="isFixtureThumbnails"
                        class="slide-thumbnail-card__mock"
                        :class="`slide-thumbnail-card__mock--${(slide as any).layout_type || 'content'}`"
                      >
                        <div class="slide-thumbnail-card__mock-chrome">
                          <span class="slide-thumbnail-card__mock-num">P{{ String(slide.slide_no).padStart(2, '0') }}</span>
                          <span class="slide-thumbnail-card__mock-chapter">{{ entry.group.title }}</span>
                        </div>
                        <div class="slide-thumbnail-card__mock-body">
                          <strong class="slide-thumbnail-card__mock-title">{{ slide.title }}</strong>
                          <div class="slide-thumbnail-card__mock-lines">
                            <span
                              v-for="(line, idx) in getMockLines(slide)"
                              :key="idx"
                              class="slide-thumbnail-card__mock-line"
                              :style="{ width: line + '%' }"
                            />
                          </div>
                        </div>
                      </div>
                      <!-- 活体缩略图：直接缩放渲染真实 slide 模板，懒挂载控制成本 -->
                      <SlideThumbnail
                        v-else-if="thumbnailMounted.has(slide.slide_no)"
                        :variant="thumbnailVariant"
                        :slide="thumbnailSlide(slide)"
                      />
                      <div v-else class="slide-thumbnail-card__fallback">
                        <span class="slide-thumbnail-card__num">{{ String(slide.slide_no).padStart(2, '0') }}</span>
                      </div>
                    </div>
                    <div class="slide-thumbnail-card__caption">
                      <span class="slide-thumbnail-card__index">P{{ String(slide.slide_no).padStart(2, '0') }}</span>
                      <strong class="slide-thumbnail-card__title">{{ slide.title }}</strong>
                      <span class="slide-thumbnail-card__group">{{ entry.group.title }}</span>
                    </div>
                  </button>
                </div>
              </div>
              <div
                v-else
                class="slide-thumbnail-group slide-thumbnail-group--generating"
                :data-testid="entry.fallback ? 'directory-generating-fallback' : 'directory-generating-chapter'"
                role="status"
                @click="handleGeneratingEntryClick"
              >
                <header class="slide-thumbnail-group__heading">
                  <strong>{{ entry.title }}</strong>
                  <span>生成中</span>
                </header>
                <div class="slide-thumbnail-grid">
                  <div class="slide-thumbnail-card slide-thumbnail-card--generating">
                    <el-icon class="is-rotating"><Loading /></el-icon>
                    <span>{{ entry.hint }}</span>
                  </div>
                </div>
              </div>
            </template>
          </template>

          <template v-else>
            <template
              v-for="entry in directoryEntries"
              :key="entry.kind === 'group' ? entry.group.key : `generating-${entry.order}`"
            >
              <section
                v-if="entry.kind === 'group'"
                class="slide-directory-group"
                :class="{
                  'slide-directory-group--read-active':
                    viewMode === 'read' && activeReadGroupKey === entry.group.key,
                }"
              >
                <button
                  type="button"
                  class="slide-directory-group__heading"
                  :aria-expanded="isGroupOpen(entry.group.key)"
                  @click="handleDirectoryGroupHeadingClick(entry.group)"
                >
                  <span>
                    <el-icon><Reading /></el-icon>
                    <strong>{{ entry.group.title }}</strong>
                  </span>
                  <el-icon><ArrowUp v-if="isGroupOpen(entry.group.key)" /><ArrowDown v-else /></el-icon>
                </button>

                <div v-if="isGroupOpen(entry.group.key)" class="slide-directory-group__items">
                  <el-tooltip
                    v-for="slide in entry.group.slides"
                    :key="(slide as any).slide_id || slide.slide_no"
                    placement="right"
                    :show-after="300"
                    :hide-after="0"
                    :persistent="false"
                    :disabled="viewMode === 'read'"
                  >
                    <template #content>
                      <div class="slide-thumbnail-tooltip">
                        <SlideThumbnail
                          v-if="thumbnailMounted.has(slide.slide_no)"
                          :variant="thumbnailVariant"
                          :slide="thumbnailSlide(slide)"
                        />
                        <div v-else class="slide-thumbnail-placeholder">
                          <span class="slide-thumbnail-placeholder__num">P{{ String(slide.slide_no).padStart(2, '0') }}</span>
                          <span class="slide-thumbnail-placeholder__title">{{ slide.title }}</span>
                          <span class="slide-thumbnail-placeholder__hint">加载中…</span>
                        </div>
                      </div>
                    </template>
                    <button
                      type="button"
                      class="slide-directory-item"
                      :class="{
                        'slide-directory-item--active': isSlideActive(slide),
                      }"
                      :data-testid="`slide-nav-${slide.slide_no}`"
                      :aria-current="isSlideActive(slide) ? 'page' : undefined"
                      @mouseenter="thumbnailMounted.add(slide.slide_no)"
                      @click="handleDirectorySlideClick(slide, entry.group)"
                    >
                      <span>{{ String(slide.slide_no).padStart(2, '0') }}</span>
                      <strong>{{ slide.title }}</strong>
                    </button>
                  </el-tooltip>
                </div>
              </section>
              <div
                v-else
                class="slide-directory-group slide-directory-group--generating"
                :data-testid="entry.fallback ? 'directory-generating-fallback' : 'directory-generating-chapter'"
                role="status"
                @click="handleGeneratingEntryClick"
              >
                <span class="slide-directory-group__generating-title">
                  <el-icon class="is-rotating"><Loading /></el-icon>
                  <strong>{{ entry.title }}</strong>
                </span>
                <span class="slide-directory-group__generating-hint">{{ entry.hint }}</span>
              </div>
            </template>
          </template>
        </div>
      </aside>

      <!-- Center: Main content area with tabs -->
      <main class="slides-main-area" :class="{ 'is-info-open': infoPanelOpen }">
        <!-- Course info collapsible panel (always rendered, manages its own expand/collapse) -->
        <CourseInfoPanel
          :course-id="routeCourseId"
          :expanded="infoPanelOpen"
          @update:expanded="infoPanelOpen = $event"
          class="slides-info-panel"
          data-testid="course-info-panel"
        />

        <!-- View content area (fades out when info panel is open) -->
        <div
          class="slides-view-area"
          :class="{ 'is-collapsed': infoPanelOpen }"
        >
          <!-- View mode tabs -->
          <div class="slides-view-tabs" data-testid="view-mode-tabs">
            <button
              type="button"
              class="slides-view-tab"
              :class="{ 'is-active': viewMode === 'watch' }"
              @click="viewMode = 'watch'"
            >
              <el-icon><VideoPlay /></el-icon>
              <span>观看</span>
            </button>
            <button
              type="button"
              class="slides-view-tab"
              :class="{ 'is-active': viewMode === 'read' }"
              @click="viewMode = 'read'"
            >
              <el-icon><Reading /></el-icon>
              <span>阅读</span>
            </button>
          </div>

          <!-- Watch mode: Reveal.js PPT -->
          <section v-if="viewMode === 'watch'" class="slides-watch-stage">
            <template v-if="coursewareStatus === 'ready' && courseware">
              <RevealPlayer
                ref="revealPlayerRef"
                :slides="courseware.slides"
                :initial-slide-no="initialSlideNo"
                @change="handleRevealSlideChange"
              />
              <p
                v-if="syncErrorMessage"
                class="sync-error"
                data-testid="courseware-sync-error"
                role="status"
              >
                学习进度同步失败，当前页面仍可继续浏览。
              </p>
            </template>

            <template v-else-if="coursewareStatus === 'fallback' && slides.length">
              <FallbackRevealPlayer
                ref="fallbackRevealRef"
                :slides="sanitizedSlides"
                :initial-slide-no="initialSlideNo"
                @change="handleFallbackSlideChange"
              />
              <p
                v-if="syncErrorMessage"
                class="sync-error"
                data-testid="courseware-sync-error"
                role="status"
              >
                学习进度同步失败，当前页面仍可继续浏览。
              </p>
            </template>

            <template v-else>
              <EmptyState title="暂无课件内容" description="当前课程还没有可展示的课件页面。">
                <template #action>
                  <button type="button" class="slides-primary-button" @click="handleBackToCourse">
                    返回课程列表
                  </button>
                </template>
              </EmptyState>
            </template>
          </section>

          <!-- Read mode: Typora-style markdown reading -->
          <section v-else-if="viewMode === 'read'" class="slides-read-stage">
            <div class="slides-read-stage__content">
              <ReadingView
                ref="readingViewRef"
                :handout="slidesHandout"
                @chapter-change="handleReadingChapterChange"
              />
            </div>
            <ReadingTutorPanel
              v-model="tutorPanelOpen"
              :course-id="routeCourseId"
              :current-chapter-id="realHandoutChapterId"
              :current-chapter-title="activeReadChapterTitle"
            />
          </section>
        </div>
      </main>

      <!-- Right: Notes panel -->
      <aside class="slides-notes" :class="{ 'slides-notes--open': notesOpen }">
        <button
          type="button"
          class="slides-notes__toggle"
          data-testid="toggle-notes"
          :aria-expanded="notesOpen"
          @click="notesOpen = !notesOpen"
        >
          <el-icon><EditPen /></el-icon>
          <strong>学习备注</strong>
          <el-icon><ArrowLeft v-if="!notesOpen" /><ArrowRight v-else /></el-icon>
        </button>

        <template v-if="notesOpen">
          <p>记录当前页的学习心得与重点内容。</p>
          <textarea
            data-testid="slide-note-input"
            :value="slideNote"
            :disabled="noteLoading"
            maxlength="2000"
            placeholder="输入当前页备注…"
            @input="handleNoteInput"
          />
          <div class="slides-notes__status">
            <template v-if="!userStore.isLoggedIn">
              <span class="slides-notes__storage">登录后笔记将同步到云端</span>
            </template>
            <template v-else-if="noteLoading">
              <span class="slides-notes__storage">加载中…</span>
            </template>
            <template v-else-if="noteSaveStatus === 'saving'">
              <span class="slides-notes__storage">保存中…</span>
            </template>
            <template v-else-if="noteSaveStatus === 'saved'">
              <span class="slides-notes__storage slides-notes__storage--saved">已保存</span>
            </template>
            <template v-else-if="noteSaveStatus === 'error'">
              <button
                type="button"
                class="slides-notes__retry"
                data-testid="note-retry-save"
                @click="retrySaveNote"
              >
                保存失败，点击重试
              </button>
            </template>
            <template v-else>
              <span class="slides-notes__storage">已同步到云端</span>
            </template>
          </div>
        </template>
        <p v-else>点击展开，记录你的学习心得与重点内容。</p>
      </aside>

      <!-- AI Tutor Drawer (only in watch mode; read mode uses ReadingTutorPanel inline) -->
      <SlideTutorPanel
        v-if="hasSlides && viewMode === 'watch'"
        v-model="tutorPanelOpen"
        :course-id="routeCourseId"
        :current-slide-no="activeSlideNo"
        :current-slide-id="activeSlideId"
        :slide-title="activeSlideTitle"
      />
    </div>

    <!-- Bottom lecture narration bar (only in watch mode) -->
    <LectureNarrationBar
      v-if="hasSlides && viewMode === 'watch'"
      :text="currentNarrationText"
      :is-playing="isAudioPlaying"
      :current-time="audioCurrentTime"
      :duration="audioDurationValue"
      :tutor-open="tutorPanelOpen"
      @toggle-tutor="tutorPanelOpen = !tutorPanelOpen"
    />

    <!-- 语音朗读控制栏 -->
    <section
      v-if="narrationPanelOpen && hasSlides"
      class="slides-narration-bar"
      data-testid="slides-narration-bar"
    >
      <div class="slides-narration-bar__inner">
        <div v-if="!ttsGranted" class="slides-narration-bar__consent">
          <span>开启语音朗读（云端合成，可随时撤回）</span>
          <el-button type="primary" size="small" @click="enableNarration">
            开启
          </el-button>
        </div>
        <template v-else>
          <div class="slides-narration-bar__controls">
            <el-button
              type="primary"
              size="small"
              :loading="audioLoading"
              :disabled="audioLoading"
              @click="speakCurrentSlide"
            >
              {{ audioLoading ? '语音合成中…' : '🔊 朗读本页' }}
            </el-button>
            <label class="slides-narration-bar__autoplay">
              <input type="checkbox" v-model="autoPlayNext" />
              <span>自动连播</span>
            </label>
            <el-button link type="warning" size="small" @click="disableNarration">
              撤回同意并删除音频
            </el-button>
          </div>
          <p v-if="audioError" class="slides-narration-bar__error" role="alert">
            {{ audioError }}
          </p>
          <AudioPlayer
            v-if="audioUrl"
            :key="audioUrl"
            :src="audioUrl"
            class="slides-narration-bar__player"
            @ended="handleAudioEnded"
            @timeupdate="handleAudioTimeUpdate"
            @loadedmetadata="onAudioLoadedMetadata"
            @play="onAudioPlay"
            @pause="onAudioPause"
          />
        </template>
      </div>
    </section>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  ArrowDown,
  ArrowLeft,
  ArrowRight,
  ArrowUp,
  Back,
  Download,
  EditPen,
  FullScreen,
  List,
  Loading,
  Menu,
  Picture,
  PieChart,
  Reading,
  VideoPlay,
} from '@element-plus/icons-vue'
import { ElMessage, ElTooltip } from 'element-plus'
import EmptyState from '@/components/common/EmptyState.vue'
import { AudioPlayer } from '@/components/common'
import { CoursewarePlayer } from '@/components/courseware'
import RevealPlayer from '@/components/reveal/RevealPlayer.vue'
import FallbackRevealPlayer from '@/components/reveal/FallbackRevealPlayer.vue'
import SlideThumbnail from '@/components/reveal/SlideThumbnail.vue'
import LectureNarrationBar from '@/components/course/LectureNarrationBar.vue'
import SlideTutorPanel from '@/components/course/SlideTutorPanel.vue'
import ReadingTutorPanel from '@/components/course/ReadingTutorPanel.vue'
import ReadingView from '@/components/course/ReadingView.vue'
import CourseInfoPanel from '@/components/course/CourseInfoPanel.vue'
import { downloadRevealHtml } from '@/utils/reveal-export'
import { sanitizeSlideHtml } from '@/utils/sanitize'
import {
  decodeContentBlocksResponse,
  getCourseContentBlocks,
  TypedBlockContractError,
  type BlockProjection,
  type DataScope,
} from '@/api/typedBlock'
import { courseApi } from '@/api/course'
import { ApiRequestError } from '@/api/request'
import { setTtsConsent, synthesizeSlideAudio } from '@/api/tts'
import {
  requestCourseExport,
  downloadStage14Artifact,
  type Stage14DataScope,
} from '@/api/stage14'
import {
  learningApi,
  getLearningNotes,
  createLearningNote,
  updateLearningNote,
  type LearningNote,
} from '@/api/learning'
import { courseSlidesVisualFixture } from '@/data/course-page-fixtures'
import { useUserStore } from '@/stores/user'
import { resolveVisualFixture } from '@/utils/visual-fixture'
import type {
  CoursePackage,
  CourseSlide,
  CourseSlidesResponse,
  CoursewareDeck,
  CoursewareEvidenceOverlay,
  CoursewareStatus,
  RagHandout,
} from '@/api/course'

interface SlideGroup {
  key: string
  title: string
  slides: CourseSlide[]
}

const route = useRoute()
const router = useRouter()
const userStore = useUserStore()
const routeCourseId = computed(() => Number(route.params.courseId))
const visualFixture = computed(() => resolveVisualFixture(route.query?.__visual))
const requestedTypedBlockScope = computed<DataScope>(() => (
  route.query?.typed_block_scope === 'demo' ? 'demo' : 'formal'
))

const coursePackage = ref<CoursePackage | null>(null)
const slides = ref<CourseSlide[]>([])
const courseware = ref<CoursewareDeck | null>(null)
const coursewareEvidence = ref<CoursewareEvidenceOverlay | null>(null)
const slidesHandoutRef = ref<RagHandout | null>(null)
const coursewareStatus = ref<CoursewareStatus>('fallback')
const coursewareError = ref<string | null>(null)
const initialSlideNo = ref<number | undefined>()
const blockProjections = ref<BlockProjection[]>([])
const blocksLoading = ref(false)
const blocksError = ref<string | null>(null)
const blocksCoursePublishable = ref(false)
const blocksCourseBlockers = ref<string[]>([])
const blocksDataScope = ref<DataScope>('formal')
const seedNoticeOpen = ref(false)
const currentSlideIndex = ref(0)
const loading = ref(false)
const progressSyncing = ref(false)
const errorMessage = ref('')
const syncErrorMessage = ref('')
const directoryOpen = ref(true)
const notesOpen = ref(false)
const progressOpen = ref(false)
const isFullscreen = ref(false)
const slideNote = ref('')
const currentNote = ref<LearningNote | null>(null)
const noteLoading = ref(false)
const noteSaving = ref(false)
const noteSaveStatus = ref<'idle' | 'saving' | 'saved' | 'error'>('idle')
const collapsedGroups = ref<Record<string, boolean>>({})
const coursewarePlayerRef = ref<InstanceType<typeof CoursewarePlayer> | null>(null)
const revealPlayerRef = ref<InstanceType<typeof RevealPlayer> | null>(null)
const fallbackRevealRef = ref<InstanceType<typeof FallbackRevealPlayer> | null>(null)
const readingViewRef = ref<InstanceType<typeof ReadingView> | null>(null)

// New view mode
const viewMode = ref<'watch' | 'read'>('watch')
const infoPanelOpen = ref(false)

// 课件目录的展示形态：list = 文字目录（默认）；thumbnails = 缩略图网格
// 切换时：list → 折叠时仍是目录；thumbnails → 折叠时整组隐藏，仅保留缩略图。
const directoryViewMode = ref<'list' | 'thumbnails'>('list')

// AI Tutor panel
const tutorPanelOpen = ref(false)

// Audio playback state (for narration bar sync)
const isAudioPlaying = ref(false)
const audioCurrentTime = ref(0)
const audioDurationValue = ref(0)

let requestSeq = 0
let blocksRequestSeq = 0
let progressRequestId = 0
let coursewareProgressInFlight = false
// --- Early Publish 生成中模式：5s 轮询 slides + 目录"生成中"占位 ---
const GENERATION_POLL_INTERVAL_MS = 5000
const generationRunning = ref(false)
let generationPollTimer: ReturnType<typeof setTimeout> | null = null
let generationPollSeq = 0
let lastSlidesSignature = ''
let pendingCoursewareProgress: {
  requestId: number
  courseId: number
  slideNo: number
  slideCount: number
} | null = null
// --- 进度同步重试：仅对瞬时失败静默退避重试（网络中断 status 0 / 网关 5xx /
// 生成 worker 持 SQLite 写锁时的 503）；确定性 400/403 立即失败，不掩盖真实质量问题。 ---
const PROGRESS_RETRY_DELAYS_MS = [800, 1600]
const acknowledgedSeedViews = new Set<string>()

// --- 语音朗读 (TTS) ---
const narrationPanelOpen = ref(false)
const ttsGranted = ref(false)
const audioLoading = ref(false)
const audioUrl = ref('')
const audioError = ref('')
const autoPlayNext = ref(false)
const preloadedSlide = ref<number | null>(null)
const preloadedAudioUrl = ref('')
let preloadTriggered = false
const durationRef = ref(0)

// --- PPTX / HTML 导出 ---
const pptxExportLoading = ref(false)

const canExportHtml = computed(() => {
  return coursewareStatus.value === 'ready' && courseware.value !== null
})

function handleExportCommand(command: string) {
  if (command === 'pptx') {
    void handleExportPptx()
  } else if (command === 'html') {
    handleExportHtml()
  }
}

function handleExportHtml() {
  if (!courseware.value) {
    ElMessage.warning('暂无可导出的结构化课件')
    return
  }
  try {
    downloadRevealHtml(courseware.value, courseTitle.value)
    ElMessage.success('HTML 演示文稿下载已开始')
  } catch (err) {
    const msg = err instanceof Error ? err.message : '导出失败，请稍后重试。'
    ElMessage.error(msg)
  }
}

// --- 缩略图状态：声明在靠前位置——首载 watch 立即触发 resetSlidesState，需已初始化 ---
const thumbnailMounted = ref<Set<number>>(new Set())
let thumbnailObserver: IntersectionObserver | null = null

/**
 * 舞台上真正在播的幻灯片集合。
 *
 * 结构化模式（courseware_status === 'ready'）播的是 deck（12~16 页），
 * 而 `slides` 始终只是后端的 CourseSlide 行（讲义章节，数量通常更少且不同源）。
 * 顶栏页码、进度条、章节名必须统一以本集合为分母，否则会出现
 * "第 14 / 8 页"、进度 >100%、章节名随翻页不更新等跨课程不一致问题。
 */
const activeSlides = computed<CourseSlide[]>(() => (
  coursewareStatus.value === 'ready' && courseware.value
    ? (courseware.value.slides as unknown as CourseSlide[])
    : slides.value
))

const currentSlide = computed(() => activeSlides.value[currentSlideIndex.value])
const currentSlideNo = computed<number | null>(() => {
  if (coursewareStatus.value === 'ready' && courseware.value && initialSlideNo.value) {
    return initialSlideNo.value
  }
  return currentSlide.value?.slide_no ?? null
})
const courseTitle = computed(() => (
  coursePackage.value?.view?.basicInfo?.title
  || coursePackage.value?.title
  || '课程课件'
))
const displayedProgress = computed(() => {
  const total = activeSlides.value.length
  if (!total) return 0
  // 夹取到 [0, 100]：结构化模式下 currentSlideIndex 以 deck 为基准，
  // 若曾按旧版 slides 计算过初值，可能出现越界索引导致进度 >100%。
  const index = Math.min(Math.max(currentSlideIndex.value, 0), total - 1)
  return Math.round(((index + 1) / total) * 100)
})
const coursewareErrorText = computed(() => (
  coursewareError.value === 'courseware_contract_invalid'
    ? '结构化课件契约校验失败，请返回课程详情查看讲义与实操资源。'
    : '结构化课件生成状态异常，请稍后重试或返回课程详情查看其它学习资源。'
))
const slideGroups = computed<SlideGroup[]>(() => {
  const hasChapterLineage = slides.value.some((slide) => getChapterOrder(slide) !== null)
  if (!hasChapterLineage) {
    return [{ key: 'content', title: '课件内容', slides: slides.value }]
  }

  const chapters = coursePackage.value?.view?.chapters ?? []
  const groups = new Map<string, SlideGroup>()
  let lastChapterKey: string | null = null

  // 把没有 chapter-order 的幻灯片并入最近的章节组，避免 cover/summary/导览
  // 页面沉到"课程导览"而被用户漏看。
  //   - 还未出现过任何章节时 → 放进独立的 overview 组（仅作"课程开场"用）
  //   - 已经出现过章节 → 追加到最后一个出现的章节末尾（保持 slide_no 顺序）
  const ensureGroup = (key: string, title: string): SlideGroup => {
    let group = groups.get(key)
    if (!group) {
      group = { key, title, slides: [] }
      groups.set(key, group)
    }
    return group
  }

  slides.value.forEach((slide) => {
    const order = getChapterOrder(slide)
    if (order !== null) {
      const key = `chapter-${order}`
      const chapterTitle = chapters[order - 1]?.title?.trim()
      const title = chapterTitle ? `第${order}章 · ${chapterTitle}` : `第${order}章`
      ensureGroup(key, title).slides.push(slide)
      lastChapterKey = key
    } else if (lastChapterKey) {
      ensureGroup(lastChapterKey, groups.get(lastChapterKey)!.title).slides.push(slide)
    } else {
      ensureGroup('overview', '课程导览').slides.push(slide)
    }
  })

  // 如果最后其实没有任何"课程导览"幻灯片（所有未挂章节的都已并入章节），
  // 去掉空的 overview 组，避免目录里出现一个空 bucket。
  const overview = groups.get('overview')
  if (overview && overview.slides.length === 0) {
    groups.delete('overview')
  }

  return [...groups.values()]
})

const activeGroupTitle = computed(() => (
  displaySlideGroups.value.find(
    (group) => group.slides.some((slide) => slide.slide_no === activeSlideNo.value),
  )?.title
  || activeSlides.value.find((slide) => slide.slide_no === activeSlideNo.value)?.title
  || '课件学习'
))

const hasDirectorySlides = computed(() => {
  if (coursewareStatus.value === 'ready' && courseware.value) {
    return courseware.value.slides.length > 0
  }
  return slides.value.length > 0
})

const hasSlides = computed(() => {
  if (coursewareStatus.value === 'ready' && courseware.value) {
    return courseware.value.slides.length > 0
  }
  return slides.value.length > 0
})

// === New computed properties for redesign ===

// Slide groups for display (always chapter-grouped in the redesign)
const displaySlideGroups = computed<SlideGroup[]>(() => {
  // If structured courseware is available, build groups by chapter order using
  // the same `chapter-order:N` marker on each slide; fall back to a single group
  // if no chapter lineage can be derived.
  if (coursewareStatus.value === 'ready' && courseware.value) {
    const coursewareSlides = courseware.value.slides as unknown as CourseSlide[]
    const hasChapterLineage = coursewareSlides.some((slide) => getChapterOrder(slide) !== null)
    if (hasChapterLineage) {
      const chapters = coursePackage.value?.view?.chapters ?? []
      const groups = new Map<string, SlideGroup>()
      let lastChapterKey: string | null = null
      const ensureGroup = (key: string, title: string): SlideGroup => {
        let group = groups.get(key)
        if (!group) {
          group = { key, title, slides: [] }
          groups.set(key, group)
        }
        return group
      }
      coursewareSlides.forEach((slide) => {
        const order = getChapterOrder(slide)
        if (order !== null) {
          const key = `courseware-chapter-${order}`
          const chapterTitle = chapters[order - 1]?.title?.trim()
          const title = chapterTitle ? `第${order}章 · ${chapterTitle}` : `第${order}章`
          ensureGroup(key, title).slides.push(slide)
          lastChapterKey = key
        } else if (lastChapterKey) {
          ensureGroup(lastChapterKey, groups.get(lastChapterKey)!.title).slides.push(slide)
        } else {
          ensureGroup('courseware-overview', '课程导览').slides.push(slide)
        }
      })
      const overview = groups.get('courseware-overview')
      if (overview && overview.slides.length === 0) {
        groups.delete('courseware-overview')
      }
      return [...groups.values()]
    }
    // 防御性兜底：当 courseware 模式下的 slide 没有 used_chunk_ids（老数据），
    // 仍按"课件总览"分组，并保留完整列表，确保不会丢页。
    return [{
      key: 'courseware-all',
      title: courseware.value.title || '课件内容',
      slides: coursewareSlides,
    }]
  }
  // Fallback mode: use existing slideGroups
  return slideGroups.value
})

// --- 生成中目录占位：计划章节尚无 slides 时显示"生成中"，且不可进入 ---

interface GeneratingChapterEntry {
  kind: 'generating'
  order: number
  title: string
  hint: string
  fallback?: boolean
}

type DirectoryEntry =
  | { kind: 'group'; group: SlideGroup }
  | GeneratingChapterEntry

const plannedChapters = computed(() => coursePackage.value?.view?.chapters ?? [])

const presentChapterOrders = computed(() => {
  const orders = new Set<number>()
  displaySlideGroups.value.forEach((group) => {
    group.slides.forEach((slide) => {
      const order = getChapterOrder(slide)
      if (order !== null) orders.add(order)
    })
  })
  return orders
})

const generatingChapters = computed<GeneratingChapterEntry[]>(() => {
  if (!generationRunning.value || plannedChapters.value.length === 0) return []
  // 防御：slides 有内容但全部无章节血缘（老数据）时，无法判断哪些章缺失，
  // 不显示逐章占位，避免"全部章节都显示生成中"与实际有内容矛盾。
  if (presentChapterOrders.value.size === 0 && slides.value.length > 0) return []
  return plannedChapters.value
    .map((chapter, index) => ({
      kind: 'generating' as const,
      order: index + 1,
      title: chapter.title?.trim() || `第${index + 1}章`,
      hint: '本章生成中，暂不可进入',
    }))
    .filter((entry) => !presentChapterOrders.value.has(entry.order))
})

// 大纲不可用（package 加载失败）时的降级：目录尾部单个"课程生成中"占位。
const showDirectoryGeneratingFallback = computed(() => (
  generationRunning.value
  && plannedChapters.value.length === 0
  && hasDirectorySlides.value
))

const directoryEntries = computed<DirectoryEntry[]>(() => {
  const entries: DirectoryEntry[] = []
  const pending = [...generatingChapters.value]
  displaySlideGroups.value.forEach((group) => {
    // 同时命中 'chapter-N'（fallback 分组）与 'courseware-chapter-N'（结构化分组）
    const match = group.key.match(/chapter-(\d+)$/)
    const order = match ? Number(match[1]) : null
    while (pending.length > 0 && order !== null && pending[0].order < order) {
      entries.push(pending.shift() as GeneratingChapterEntry)
    }
    entries.push({ kind: 'group', group })
  })
  entries.push(...pending)
  if (showDirectoryGeneratingFallback.value) {
    entries.push({
      kind: 'generating',
      order: Number.MAX_SAFE_INTEGER,
      title: '课程生成中',
      hint: '生成完成后即可开始学习',
      fallback: true,
    })
  }
  return entries
})

// Currently active slide number (works for both watch modes)
// 阅读模式下：活动 slide 跟随当前活动章节的第一个 slide，
// 让左侧目录的小节高亮能随点击/滚动切换，而不是停留在初始 current_slide_no。
const activeSlideNo = computed<number | null>(() => {
  if (viewMode.value === 'read' && activeReadGroupKey.value) {
    const group = displaySlideGroups.value.find(
      (g) => g.key === activeReadGroupKey.value,
    )
    if (group && group.slides.length > 0) {
      return group.slides[0]?.slide_no ?? null
    }
  }
  if (coursewareStatus.value === 'ready' && courseware.value) {
    return initialSlideNo.value ?? courseware.value.slides[0]?.slide_no ?? null
  }
  if (coursewareStatus.value === 'fallback' && slides.value.length) {
    return initialSlideNo.value ?? slides.value[0]?.slide_no ?? null
  }
  return currentSlide.value?.slide_no ?? null
})

// Currently active slide ID
const activeSlideId = computed<string | undefined>(() => {
  if (coursewareStatus.value === 'ready' && courseware.value) {
    const no = activeSlideNo.value
    return courseware.value.slides.find((s) => s.slide_no === no)?.slide_id
  }
  return undefined
})

// Currently active slide title
const activeSlideTitle = computed(() => {
  if (coursewareStatus.value === 'ready' && courseware.value) {
    const no = activeSlideNo.value
    return courseware.value.slides.find((s) => s.slide_no === no)?.title ?? ''
  }
  return currentSlide.value?.title ?? ''
})

// Narration text (speaker notes) for the current slide
const currentNarrationText = computed(() => {
  if (coursewareStatus.value === 'ready' && courseware.value) {
    const no = activeSlideNo.value
    const slide = courseware.value.slides.find((s) => s.slide_no === no)
    return slide?.speaker_notes || ''
  }
  // For fallback mode, extract text from HTML
  const html = currentSlide.value?.content_html || ''
  return html.replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ').trim()
})

// Derive a handout-like structure from legacy slides for fallback reading mode.
// 按照"课件目录的章节"组织：一个目录组（chapter-order:N）对应讲义中的一个章节，
// 这样阅读视图的章节与左侧目录天然对齐，跨模式点击/高亮才能对应得上。
function buildAggregatedChapter(group: SlideGroup, groupIdx: number) {
  const explanationParts: string[] = []
  const allTags: string[] = []
  group.slides.forEach((slide) => {
    if (slide.layout_type === 'cover' || slide.layout_type === 'summary') return
    let md = slide.content_md || ''
    if (md) {
      // 课件 content_md 中可能自带 ## 子标题（如各 PPT 页面的小标题），
      // 这些标题在讲义章节内显示时需要降级为 ###，避免与章节自身的 h2 冲突
      // 以及被阅读视图的 chapter-id 注入逻辑误识别为新章节。
      md = md.replace(/^##(\s)/gm, '###$1')
      explanationParts.push(md)
    }
    // 运行时部分历史数据可能在 slide 上挂载 knowledge_tags，做一次安全聚合
    const tags = (slide as unknown as { knowledge_tags?: string[] }).knowledge_tags
    if (tags?.length) {
      allTags.push(...tags)
    }
  })
  const explanation = explanationParts.join('\n\n').slice(0, 2400)
    || `本节主题：${group.title}。请结合配套讲解与示例进行学习。`
  const safeTitle = group.title || `第 ${groupIdx + 1} 章节`
  return {
    contract_version: 'phase4.rag.v1' as const,
    chapter_id: `fb-chapter-${groupIdx + 1}`,
    title: safeTitle,
    learning_objectives: [
      `理解${safeTitle}的核心概念`,
      `掌握${safeTitle}的关键要点`,
    ],
    knowledge_tags: allTags.length ? [...new Set(allTags)] : ['rag_overview'],
    explanation,
    worked_example: `通过课程实例理解${safeTitle}的实际应用场景。`,
    common_misunderstandings: ['注意区分相似概念，避免混淆。'],
    checkpoint: `尝试用自己的话复述${safeTitle}的核心内容。`,
  }
}

function deriveFallbackHandout(
  groups: SlideGroup[],
  title: string,
  summary: string,
): RagHandout {
  const aggregated = groups.map((group, groupIdx) => buildAggregatedChapter(group, groupIdx))
    .filter((chapter) => chapter.explanation || chapter.title)

  // Ensure at least 1 chapter (ReadingView handles gracefully)
  const safeChapters = aggregated.length
    ? aggregated
    : [
        {
          contract_version: 'phase4.rag.v1' as const,
          chapter_id: 'fb-chapter-1',
          title: '课程内容',
          learning_objectives: ['了解课程整体框架'],
          knowledge_tags: ['rag_overview'],
          explanation: summary || '暂无详细内容',
          worked_example: '结合课程视频进行学习',
          common_misunderstandings: ['建议按顺序学习各章节'],
          checkpoint: '完成课程学习后尝试总结要点',
        },
      ]

  return {
    contract_version: 'phase4.rag.v1',
    learner_segment: 'beginner',
    resource_source: 'mock',
    title,
    summary: summary || title,
    learning_objectives: [
      `系统掌握${title}的核心知识体系`,
      `能够应用所学解决实际问题`,
    ],
    chapters: safeChapters,
  }
}

// Handout for reading mode — real handout if available, otherwise derived from slide groups
// 与 displaySlideGroups 保持同序：slidesHandout.chapters[i] 对应 displaySlideGroups[i]，
// 阅读视图的章节 ID 与左侧目录的高亮能够 1:1 映射。
const slidesHandout = computed<RagHandout | null>(() => {
  if (slidesHandoutRef.value) return slidesHandoutRef.value
  if (!displaySlideGroups.value.length) return null
  const summary = coursePackage.value?.summary || ''
  return deriveFallbackHandout(displaySlideGroups.value, courseTitle.value, summary)
})

/** 当前阅读模式正在查看的章节 ID（由 ReadingView 滚动事件驱动） */
const activeReadChapterId = ref<string | null>(null)

// 阅读模式锚点防自伤：deriveFallbackHandout 伪造的 fb-chapter-N 不发给后端
// （_validate_anchors 对未知 chapter_id 一律 422）；只有真实 handout 的章节才作锚点传递。
const realHandoutChapterId = computed<string | null>(() =>
  slidesHandoutRef.value ? activeReadChapterId.value : null,
)

/**
 * 点击驱动的"平滑滚动"锁。
 * 用户点击目录触发 scrollToChapter 时进入锁定，锁定期间忽略 IntersectionObserver
 * emit 的中间章节信号，避免章节高亮"依次渐变"；目标章节出现在可视区或到期时解锁。
 */
let clickScrollLock: { chapterId: string; expiresAt: number } | null = null

/** 当前阅读章节的标题（用于 AI 助教上下文） */
const activeReadChapterTitle = computed<string>(() => {
  if (!activeReadChapterId.value || !slidesHandout.value) return ''
  return slidesHandout.value.chapters.find(
    (c) => c.chapter_id === activeReadChapterId.value,
  )?.title ?? ''
})

/** 解析阅读模式从章节 ID 到目录组的 key，用于左侧高亮联动 */
const activeReadGroupKey = computed<string | null>(() => {
  if (!activeReadChapterId.value || !slidesHandout.value) return null
  const chapterIdx = slidesHandout.value.chapters.findIndex(
    (c) => c.chapter_id === activeReadChapterId.value,
  )
  if (chapterIdx < 0) return null
  return displaySlideGroups.value[chapterIdx]?.key ?? null
})

function handleReadingChapterChange(chapterId: string | null) {
  // 点击驱动的平滑滚动期间，IntersectionObserver 会依次 emit 经过的中间章节，
  // 此时必须忽略 observer 信号，否则章节高亮会"依次渐变到目标"。
  if (
    chapterId
    && clickScrollLock
    && clickScrollLock.chapterId === chapterId
  ) {
    // 目标章节到达 → 锁定结束
    clickScrollLock = null
    activeReadChapterId.value = chapterId
    return
  }
  if (clickScrollLock) {
    return
  }
  activeReadChapterId.value = chapterId
}

/** 阅读模式下点击目录项 → 跳转到对应章节 */
function handleDirectoryGroupReadScroll(groupKey: string) {
  if (!readingViewRef.value || !slidesHandout.value) return
  const groupIdx = displaySlideGroups.value.findIndex((g) => g.key === groupKey)
  if (groupIdx < 0) return
  const chapter = slidesHandout.value.chapters[groupIdx]
  if (!chapter) return

  // 立即同步设置目标章节，避免平滑滚动期间高亮在多个章节间依次切换。
  activeReadChapterId.value = chapter.chapter_id
  // 锁定 observer：直到目标章节出现在可视区才解锁；超时兜底防止滚动手势被打断。
  clickScrollLock = {
    chapterId: chapter.chapter_id,
    expiresAt: Date.now() + 1500,
  }
  // 超时兜底：即使 observer 因任何原因未 emit 目标章节，锁定也会到期
  setTimeout(() => {
    if (clickScrollLock && clickScrollLock.expiresAt <= Date.now()) {
      clickScrollLock = null
    }
  }, 1600)

  readingViewRef.value.scrollToChapter(chapter.chapter_id)
}

function isSlideActive(slide: CourseSlide | any): boolean {
  const no = slide.slide_no as number
  return activeSlideNo.value === no
}

function handleDirectoryGroupHeadingClick(group: SlideGroup) {
  // 阅读模式下：点击组标题即滚动到对应章节；同时仍可展开/折叠
  if (viewMode.value === 'read') {
    handleDirectoryGroupReadScroll(group.key)
  }
  toggleGroup(group.key)
}

function handleDirectorySlideClick(slide: CourseSlide | any, group?: SlideGroup) {
  const slideNo = (slide as any).slide_no as number
  // 阅读模式下：点击任意幻灯片也滚到该组对应章节（确保每个目录项都能跳转）
  if (viewMode.value === 'read' && group) {
    handleDirectoryGroupReadScroll(group.key)
    return
  }
  if (coursewareStatus.value === 'ready' && revealPlayerRef.value) {
    revealPlayerRef.value.goToSlideNo(slideNo)
  } else if (coursewareStatus.value === 'fallback' && fallbackRevealRef.value) {
    fallbackRevealRef.value.goToSlideNo(slideNo)
  } else {
    void handleSelectSlideByNumber(slideNo)
  }
}

// 生成中的章节占位：仅提示，不导航（该章内容尚未生成，不能进入学习）。
function handleGeneratingEntryClick() {
  ElMessage.warning('该章节还在生成中，暂时不能进入学习，请稍候。')
}

function handleRevealSlideChange(slideNo: number) {
  initialSlideNo.value = slideNo
  // 结构化模式此前不更新 currentSlideIndex，导致顶栏页码、进度条、章节名
  // 一直停留在按旧版 slides 算出的初值上，翻页时完全不跟随（与 fallback 模式不一致）。
  // 统一以 activeSlides（此处即 deck）重新定位索引。
  const idx = activeSlides.value.findIndex((s) => s.slide_no === slideNo)
  if (idx >= 0) currentSlideIndex.value = idx
  void syncProgressForSlideNo(slideNo)
  // TTS preload etc. handled by watchers
}

function handleFallbackSlideChange(slideNo: number) {
  initialSlideNo.value = slideNo
  const idx = activeSlides.value.findIndex((s) => s.slide_no === slideNo)
  if (idx >= 0) currentSlideIndex.value = idx
  void syncProgressForSlideNo(slideNo)
}

const coursewareCurrentIndex = computed(() => {
  if (!courseware.value || !initialSlideNo.value) return 0
  const idx = courseware.value.slides.findIndex((s) => s.slide_no === initialSlideNo.value)
  return idx >= 0 ? idx : 0
})

// Sanitize all slide HTML for fallback reveal player
const sanitizedSlides = computed<CourseSlide[]>(() => (
  slides.value.map((slide) => ({
    ...slide,
    content_html: sanitizeSlideHtml(slide.content_html || ''),
  }))
))

const noteStorageKey = computed(() => (
  currentSlide.value
    ? `eduagent:slide-note:${routeCourseId.value}:${currentSlide.value.slide_no}`
    : ''
))

watch(
  [routeCourseId, visualFixture, requestedTypedBlockScope],
  ([courseId, , scope]) => {
    void loadSlides(courseId, scope)
  },
  { immediate: true },
)

watch(
  noteStorageKey,
  (key) => {
    slideNote.value = key ? localStorage.getItem(key) ?? '' : ''
  },
  { immediate: true },
)

watch(
  () => [currentSlideNo.value, routeCourseId.value],
  () => {
    void loadCurrentNote()
  },
)

let saveNoteTimer: ReturnType<typeof setTimeout> | null = null

watch(slideNote, () => {
  if (saveNoteTimer) clearTimeout(saveNoteTimer)
  saveNoteTimer = setTimeout(() => {
    void saveCurrentNote()
  }, 1000)
})

onMounted(() => document.addEventListener('fullscreenchange', handleFullscreenChange))
onBeforeUnmount(() => {
  document.removeEventListener('fullscreenchange', handleFullscreenChange)
  void exitDocumentFullscreen()
  stopGenerationPolling()
  thumbnailObserver?.disconnect()
  thumbnailObserver = null
})

async function loadSlides(courseId: number, scope: DataScope = requestedTypedBlockScope.value) {
  const requestId = ++requestSeq
  resetSlidesState(scope)

  if (visualFixture.value === 'course-slides') {
    const fixture = cloneFixture(courseSlidesVisualFixture)
    coursePackage.value = fixture.coursePackage
    slides.value = fixture.slidesResult.slides
    coursewareStatus.value = 'fallback'
    currentSlideIndex.value = getInitialSlideIndex(
      fixture.slidesResult.slides,
      fixture.slidesResult.current_slide_no,
      fixture.slidesResult.progress,
    )
    loading.value = false
    return
  }

  if (!Number.isFinite(courseId) || courseId <= 0) {
    errorMessage.value = '课程参数无效，请返回课程列表重新选择。'
    loading.value = false
    return
  }

  // Typed Blocks are the primary governed content contract. Load them
  // independently so a legacy player failure cannot hide the formal gate.
  void loadTypedBlocks(courseId, scope)
  loading.value = true
  try {
    const packageRequest = typeof courseApi.getCoursePackage === 'function'
      ? courseApi.getCoursePackage(courseId).catch(() => null)
      : Promise.resolve(null)
    const [slidesResult, packageResult] = await Promise.all([
      courseApi.getCourseSlides(courseId),
      packageRequest,
    ])
    if (requestId !== requestSeq) return
    coursePackage.value = packageResult
    applySlidesResult(slidesResult, { preservePosition: false })
  } catch {
    if (requestId !== requestSeq) return
    errorMessage.value = '课件加载失败，请稍后重试。'
  } finally {
    if (requestId === requestSeq) loading.value = false
  }
}

function resetSlidesState(scope: DataScope) {
  progressRequestId += 1
  pendingCoursewareProgress = null
  slides.value = []
  coursePackage.value = null
  courseware.value = null
  coursewareEvidence.value = null
  coursewareStatus.value = 'fallback'
  coursewareError.value = null
  initialSlideNo.value = undefined
  currentSlideIndex.value = 0
  errorMessage.value = ''
  syncErrorMessage.value = ''
  blocksRequestSeq += 1
  blockProjections.value = []
  blocksLoading.value = false
  blocksError.value = null
  blocksCoursePublishable.value = false
  blocksCourseBlockers.value = []
  blocksDataScope.value = scope
  seedNoticeOpen.value = false
  generationRunning.value = false
  lastSlidesSignature = ''
  stopGenerationPolling()
  thumbnailMounted.value = new Set()
}

async function loadTypedBlocks(courseId: number, scope: DataScope) {
  const requestId = ++blocksRequestSeq
  blocksLoading.value = true
  blocksError.value = null
  try {
    const rawResponse = await getCourseContentBlocks(courseId, scope)
    if (requestId !== blocksRequestSeq) return
    const response = decodeContentBlocksResponse(rawResponse, { courseId, scope })
    blockProjections.value = response.blocks
    blocksDataScope.value = response.data_scope
    blocksCoursePublishable.value = response.course_publishable
    blocksCourseBlockers.value = response.course_publish_blockers
    const seedViewKey = `${courseId}:${scope}`
    if (
      response.blocks.some((projection) => projection.block.execution_mode === 'seed')
      && !acknowledgedSeedViews.has(seedViewKey)
    ) {
      acknowledgedSeedViews.add(seedViewKey)
      seedNoticeOpen.value = true
    }
  } catch (error) {
    if (requestId !== blocksRequestSeq) return
    blocksError.value = error instanceof TypedBlockContractError
      ? '结构化内容响应格式异常（不可用）'
      : '结构化内容加载失败。'
    blockProjections.value = []
    blocksCoursePublishable.value = false
    blocksCourseBlockers.value = [
      error instanceof TypedBlockContractError
        ? '内容合同校验失败，不能作为正式内容使用。'
        : '结构化内容当前不可用，不能作为正式内容使用。',
    ]
  } finally {
    if (requestId === blocksRequestSeq) blocksLoading.value = false
  }
}

function applySlidesResult(
  result: CourseSlidesResponse,
  options: { preservePosition?: boolean } = {},
) {
  // 轮询合并新页时保持用户当前位置：先在旧集合上记下"当前页"，赋值后映射回来。
  const previousSlideNo = options.preservePosition ? currentSlideNo.value : null
  const previousChapterOrder = previousSlideNo !== null
    ? getChapterOrder(
      activeSlides.value.find((slide) => slide.slide_no === previousSlideNo) ?? ({} as CourseSlide),
    )
    : null
  const hadSlides = activeSlides.value.length > 0

  // unavailable 只表示结构化投影失败；legacy slides 本身是可渲染数据，
  // 应回退 fallback 播放器，而不是落入"结构化课件暂不可用"空态。
  const resultStatus = result.courseware_status ?? 'fallback'
  coursewareStatus.value = resultStatus === 'unavailable' && result.slides.length > 0
    ? 'fallback'
    : resultStatus
  coursewareError.value = result.courseware_error ?? null
  slides.value = result.slides
  courseware.value = coursewareStatus.value === 'ready' ? result.courseware ?? null : null
  coursewareEvidence.value = coursewareStatus.value === 'ready' ? result.courseware_evidence ?? null : null
  slidesHandoutRef.value = result.handout ?? null
  generationRunning.value = Boolean(result.generation_running)

  if (options.preservePosition && hadSlides) {
    // 保持当前位置：①同 slide_no 仍存在 → 原位；②同 chapter-order 的第一页
    // （fallback→ready 模式切换时页码集合会变）；③越界时夹取到有效范围。
    // 刻意忽略 result.current_slide_no/progress，避免轮询把用户拉回旧进度。
    const list = activeSlides.value
    let index = list.findIndex((slide) => slide.slide_no === previousSlideNo)
    if (index < 0 && previousChapterOrder !== null) {
      index = list.findIndex((slide) => getChapterOrder(slide) === previousChapterOrder)
    }
    if (index < 0) {
      index = Math.min(Math.max(currentSlideIndex.value, 0), Math.max(list.length - 1, 0))
    }
    currentSlideIndex.value = index
    initialSlideNo.value = list[index]?.slide_no ?? undefined
  } else {
    initialSlideNo.value = result.current_slide_no ?? undefined
    currentSlideIndex.value = getInitialSlideIndex(result.slides, result.current_slide_no, result.progress)
  }

  lastSlidesSignature = slidesSignature(result)
  stopGenerationPolling()
  if (generationRunning.value) scheduleGenerationPoll(routeCourseId.value)
}

// --- 生成中轮询：生成期间周期性拉取 slides，新章节自动出现；完成即停 ---

function slidesSignature(result: CourseSlidesResponse) {
  return JSON.stringify({
    status: result.courseware_status,
    slides: result.slides.map((slide) => [slide.slide_no, slide.title]),
    deck: result.courseware?.slides.map((slide) => [slide.slide_no, slide.slide_id]) ?? [],
  })
}

function stopGenerationPolling() {
  generationPollSeq += 1
  if (generationPollTimer) {
    clearTimeout(generationPollTimer)
    generationPollTimer = null
  }
}

function scheduleGenerationPoll(courseId: number) {
  if (!generationRunning.value || !Number.isFinite(courseId) || courseId <= 0) return
  if (visualFixture.value === 'course-slides') return
  generationPollTimer = setTimeout(() => {
    void runGenerationPoll(courseId)
  }, GENERATION_POLL_INTERVAL_MS)
}

async function runGenerationPoll(courseId: number) {
  const seq = generationPollSeq
  try {
    const result = await courseApi.getCourseSlides(courseId)
    // 换课程/重载/卸载后到达的迟到响应直接丢弃（generationPollSeq 已失效）。
    if (seq !== generationPollSeq || courseId !== routeCourseId.value) return
    if (slidesSignature(result) !== lastSlidesSignature) {
      applySlidesResult(result, { preservePosition: true })
    } else {
      // 内容没变只同步开关：生成结束后据此停止轮询。
      generationRunning.value = Boolean(result.generation_running)
    }
  } catch {
    // 静默：保留当前内容，按原节奏继续轮询。
  }
  if (seq === generationPollSeq && generationRunning.value && courseId === routeCourseId.value) {
    scheduleGenerationPoll(courseId)
  }
}

function cloneFixture<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T
}

function getChapterOrder(slide: CourseSlide) {
  for (const value of slide.used_chunk_ids ?? []) {
    const match = String(value).match(/^chapter-order:(\d+)$/)
    if (match) return Number(match[1])
  }
  return null
}

function getInitialSlideIndex(
  slideList: CourseSlide[],
  currentSlideNo?: number | null,
  progress?: number,
) {
  if (slideList.length === 0) return 0
  if (typeof currentSlideNo === 'number') {
    const index = slideList.findIndex((slide) => slide.slide_no === currentSlideNo)
    if (index >= 0) return index
  }
  if (typeof progress === 'number' && progress > 0) {
    return Math.max(0, Math.min(Math.ceil((progress / 100) * slideList.length) - 1, slideList.length - 1))
  }
  return 0
}

function isGroupOpen(key: string) {
  return collapsedGroups.value[key] !== true
}

function toggleGroup(key: string) {
  collapsedGroups.value = { ...collapsedGroups.value, [key]: isGroupOpen(key) }
}

// Legacy: used by old CoursewarePlayer component (kept for reference)
// @ts-expect-error - kept for potential fallback use
function _handleCoursewareChange(slideNo: number) {
  if (!courseware.value || !userStore.ensureValidSession()) return
  const requestId = ++progressRequestId
  pendingCoursewareProgress = {
    requestId,
    courseId: routeCourseId.value,
    slideNo,
    slideCount: courseware.value.slides.length,
  }
  syncErrorMessage.value = ''
  void drainCoursewareProgress()
}

// Sync progress when reveal.js slide changes
async function syncProgressForSlideNo(slideNo: number) {
  if (!userStore.ensureValidSession()) return
  const total = courseware.value?.slides.length || slides.value.length
  if (!total) return
  const requestId = ++progressRequestId
  pendingCoursewareProgress = {
    requestId,
    courseId: routeCourseId.value,
    slideNo,
    slideCount: total,
  }
  syncErrorMessage.value = ''
  void drainCoursewareProgress()
}

function handleCoursewareSelectIndex(index: number) {
  if (!coursewarePlayerRef.value) return
  const player = coursewarePlayerRef.value as { goTo?: (index: number) => void }
  if (typeof player.goTo === 'function') {
    player.goTo(index)
  }
}

function isRetryableProgressError(error: unknown) {
  return (
    error instanceof ApiRequestError
    && [0, 502, 503, 504].includes(error.status ?? -1)
  )
}

async function putCoursewareProgressWithRetry(
  update: NonNullable<typeof pendingCoursewareProgress>,
) {
  for (let attempt = 0; ; attempt += 1) {
    try {
      await learningApi.updateCourseProgress(update.courseId, {
        progress: Math.round((update.slideNo / update.slideCount) * 100),
        current_slide_no: update.slideNo,
        status: update.slideNo >= update.slideCount ? 'completed' : 'learning',
      })
      return
    } catch (error) {
      const delay = PROGRESS_RETRY_DELAYS_MS[attempt]
      if (delay === undefined || !isRetryableProgressError(error)) throw error
      await new Promise((resolve) => setTimeout(resolve, delay))
    }
  }
}

async function drainCoursewareProgress() {
  if (coursewareProgressInFlight) return
  coursewareProgressInFlight = true
  progressSyncing.value = true
  try {
    while (pendingCoursewareProgress) {
      const update = pendingCoursewareProgress
      pendingCoursewareProgress = null
      try {
        await putCoursewareProgressWithRetry(update)
        if (update.requestId === progressRequestId) syncErrorMessage.value = ''
      } catch {
        if (update.requestId === progressRequestId && pendingCoursewareProgress === null) {
          syncErrorMessage.value = '学习进度同步失败，当前页面仍可继续浏览。'
        }
      }
    }
  } finally {
    coursewareProgressInFlight = false
    progressSyncing.value = false
    if (pendingCoursewareProgress) void drainCoursewareProgress()
  }
}

function handleSelectSlideByNumber(slideNo: number) {
  const index = slides.value.findIndex((slide) => slide.slide_no === slideNo)
  if (index >= 0) void handleSelectSlide(index)
}

async function handleSelectSlide(index: number) {
  if (index < 0 || index >= slides.value.length || progressSyncing.value) return
  currentSlideIndex.value = index
  await syncProgress(routeCourseId.value, index)
}

async function syncProgress(courseId: number, index: number) {
  if (!Number.isFinite(courseId) || courseId <= 0 || slides.value.length === 0) return
  if (visualFixture.value === 'course-slides' || !userStore.ensureValidSession()) return

  progressSyncing.value = true
  syncErrorMessage.value = ''
  try {
    await learningApi.updateCourseProgress(courseId, {
      progress: Math.round(((index + 1) / slides.value.length) * 100),
      current_slide_no: slides.value[index]?.slide_no ?? index + 1,
      status: index >= slides.value.length - 1 ? 'completed' : 'learning',
    })
  } catch {
    syncErrorMessage.value = '学习进度暂未同步，请稍后重试。'
  } finally {
    progressSyncing.value = false
  }
}

function handleNoteInput(event: Event) {
  const value = (event.target as HTMLTextAreaElement).value
  slideNote.value = value
  if (!userStore.ensureValidSession() && noteStorageKey.value) {
    localStorage.setItem(noteStorageKey.value, value)
  }
}

async function loadCurrentNote() {
  const courseId = routeCourseId.value
  const slideNo = currentSlideNo.value
  if (!courseId || slideNo == null) {
    currentNote.value = null
    return
  }

  if (!userStore.ensureValidSession()) {
    currentNote.value = null
    slideNote.value = noteStorageKey.value
      ? localStorage.getItem(noteStorageKey.value) ?? ''
      : ''
    return
  }

  noteLoading.value = true
  try {
    const result = await getLearningNotes({ course_id: courseId, slide_no: slideNo })
    if (result.items.length > 0) {
      currentNote.value = result.items[0]
      slideNote.value = result.items[0].content_markdown
    } else {
      currentNote.value = null
      slideNote.value = ''
    }
    noteSaveStatus.value = 'idle'
  } catch {
    currentNote.value = null
    slideNote.value = noteStorageKey.value
      ? localStorage.getItem(noteStorageKey.value) ?? ''
      : ''
  } finally {
    noteLoading.value = false
  }
}

async function saveCurrentNote() {
  const courseId = routeCourseId.value
  const slideNo = currentSlideNo.value
  if (!courseId || slideNo == null) return

  if (!userStore.ensureValidSession()) {
    if (noteStorageKey.value) localStorage.setItem(noteStorageKey.value, slideNote.value)
    return
  }

  const content = slideNote.value
  if (!content.trim() && !currentNote.value) {
    noteSaveStatus.value = 'idle'
    return
  }

  noteSaving.value = true
  noteSaveStatus.value = 'saving'
  const title = (currentSlide.value?.title || '').slice(0, 20) || `第 ${slideNo} 页笔记`

  try {
    if (currentNote.value?.id) {
      const updated = await updateLearningNote(currentNote.value.id, {
        content_markdown: content,
        title,
      })
      currentNote.value = updated
    } else {
      const created = await createLearningNote({
        course_id: courseId,
        slide_no: slideNo,
        title,
        content_markdown: content,
      })
      currentNote.value = created
    }
    noteSaveStatus.value = 'saved'
    setTimeout(() => {
      if (noteSaveStatus.value === 'saved') noteSaveStatus.value = 'idle'
    }, 2000)
  } catch {
    noteSaveStatus.value = 'error'
  } finally {
    noteSaving.value = false
  }
}

function retrySaveNote() {
  void saveCurrentNote()
}

async function handleToggleFullscreen() {
  try {
    if (document.fullscreenElement) await document.exitFullscreen()
    else await document.documentElement.requestFullscreen()
  } catch {
    // Fullscreen support is browser-controlled; keep the player usable when unavailable.
  }
}

function handleFullscreenChange() {
  isFullscreen.value = Boolean(document.fullscreenElement)
}

async function exitDocumentFullscreen() {
  if (!document.fullscreenElement || typeof document.exitFullscreen !== 'function') return
  try {
    await document.exitFullscreen()
  } catch {
    // Browser fullscreen can end independently; routing must remain available.
  }
}

async function handleBackToCourse() {
  await exitDocumentFullscreen()
  await router.push({ name: 'MyCourses' })
}

// --- 语音朗读 (TTS) ---
function toggleNarrationPanel() {
  narrationPanelOpen.value = !narrationPanelOpen.value
}

async function enableNarration() {
  audioError.value = ''
  try {
    await setTtsConsent(true)
    ttsGranted.value = true
  } catch {
    audioError.value = '开启朗读失败，请稍后重试。'
  }
}

async function disableNarration() {
  audioError.value = ''
  try {
    await setTtsConsent(false)
  } finally {
    ttsGranted.value = false
    audioUrl.value = ''
  }
}

async function speakCurrentSlide() {
  const courseId = routeCourseId.value
  const slideNo = currentSlideNo.value
  if (!courseId || !slideNo) return
  audioLoading.value = true
  audioError.value = ''
  try {
    const results = await synthesizeSlideAudio(courseId, slideNo)
    const first = results[0]
    audioUrl.value = first?.download_url ?? ''
    if (!audioUrl.value) audioError.value = '未返回音频地址。'
  } catch {
    audioUrl.value = ''
    audioError.value = '本页语音生成失败，请稍后重试。'
  } finally {
    audioLoading.value = false
  }
}

function handleAudioEnded() {
  if (!autoPlayNext.value) return
  if (coursewareStatus.value === 'ready' && courseware.value && coursewarePlayerRef.value) {
    const nextIndex = coursewareCurrentIndex.value + 1
    if (nextIndex < courseware.value.slides.length) {
      const nextSlideNo = courseware.value.slides[nextIndex]?.slide_no
      if (preloadedSlide.value === nextSlideNo && preloadedAudioUrl.value) {
        audioUrl.value = preloadedAudioUrl.value
        preloadedAudioUrl.value = ''
        preloadedSlide.value = null
        handleCoursewareSelectIndex(nextIndex)
        requestAnimationFrame(() => {
          const audio = document.querySelector('[data-testid="slides-narration-bar"] audio') as HTMLAudioElement | null
          if (audio) void audio.play()
        })
      } else {
        handleCoursewareSelectIndex(nextIndex)
        void speakCurrentSlide()
      }
    }
  } else if (slides.value.length > 0) {
    const nextIndex = currentSlideIndex.value + 1
    if (nextIndex < slides.value.length) {
      const nextSlideNo = slides.value[nextIndex]?.slide_no
      if (preloadedSlide.value === nextSlideNo && preloadedAudioUrl.value) {
        audioUrl.value = preloadedAudioUrl.value
        preloadedAudioUrl.value = ''
        preloadedSlide.value = null
        void handleSelectSlide(nextIndex)
        requestAnimationFrame(() => {
          const audio = document.querySelector('[data-testid="slides-narration-bar"] audio') as HTMLAudioElement | null
          if (audio) void audio.play()
        })
      } else {
        void handleSelectSlide(nextIndex)
        void speakCurrentSlide()
      }
    }
  }
}

function handleAudioTimeUpdate(currentTime: number) {
  audioCurrentTime.value = currentTime
  if (!durationRef.value || durationRef.value <= 0) return
  const progress = currentTime / durationRef.value
  if (progress >= 0.8 && !preloadTriggered) {
    const total = coursewareStatus.value === 'ready' && courseware.value
      ? courseware.value.slides.length
      : slides.value.length
    const currentIdx = coursewareStatus.value === 'ready' && courseware.value
      ? coursewareCurrentIndex.value
      : currentSlideIndex.value
    if (currentIdx < total - 1) {
      preloadTriggered = true
      void preloadNextAudio()
    }
  }
}

function onAudioPlay() {
  preloadTriggered = false
  isAudioPlaying.value = true
}

function onAudioPause() {
  isAudioPlaying.value = false
}

function onAudioLoadedMetadata(duration: number) {
  durationRef.value = duration
  audioDurationValue.value = duration
}

async function preloadNextAudio() {
  const courseId = routeCourseId.value
  if (!courseId) return
  let nextSlideNo: number | undefined
  if (coursewareStatus.value === 'ready' && courseware.value) {
    nextSlideNo = courseware.value.slides[coursewareCurrentIndex.value + 1]?.slide_no
  } else {
    nextSlideNo = slides.value[currentSlideIndex.value + 1]?.slide_no
  }
  if (!nextSlideNo || preloadedSlide.value === nextSlideNo) return
  try {
    const results = await synthesizeSlideAudio(courseId, nextSlideNo)
    const first = results[0]
    if (first?.download_url) {
      preloadedSlide.value = nextSlideNo
      preloadedAudioUrl.value = first.download_url
    }
  } catch {
    // 预加载失败静默处理
  }
}

// --- PPTX 导出 ---
async function handleExportPptx() {
  if (pptxExportLoading.value) return
  const courseId = routeCourseId.value
  if (!courseId || courseId <= 0) {
    ElMessage.error('课程参数无效')
    return
  }
  pptxExportLoading.value = true
  try {
    const scope: Stage14DataScope = (blocksDataScope.value as Stage14DataScope) || 'formal'
    const artifact = await requestCourseExport(courseId, 'pptx', scope)
    const download = await downloadStage14Artifact(artifact.download_url)
    const url = URL.createObjectURL(download.blob)
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = download.filename || `eduagent-course-${courseId}.pptx`
    anchor.style.display = 'none'
    document.body.appendChild(anchor)
    anchor.click()
    anchor.remove()
    URL.revokeObjectURL(url)
    ElMessage.success('PPT 下载已开始')
  } catch (error) {
    const msg = error instanceof Error ? error.message : '导出失败，请稍后重试。'
    ElMessage.error(msg)
  } finally {
    pptxExportLoading.value = false
  }
}

// --- 活体缩略图：直接缩放渲染真实 slide 模板（SlideThumbnail），无截图/存储链路 ---

/** 目录缩略图变体：结构化课件与播放器同源（structured），否则走 legacy 模板 */
const thumbnailVariant = computed<'structured' | 'legacy'>(() =>
  coursewareStatus.value === 'ready' && courseware.value ? 'structured' : 'legacy',
)

/**
 * legacy 缩略图必须与 FallbackRevealPlayer 同源使用净化后的 HTML
 * （LegacySlideTemplate 内部对 content_html 走 v-html）。
 */
const sanitizedSlideByNo = computed(() => {
  const map = new Map<number, CourseSlide>()
  sanitizedSlides.value.forEach((slide) => map.set(slide.slide_no, slide))
  return map
})

function thumbnailSlide(slide: CourseSlide | any): CourseSlide | any {
  return thumbnailVariant.value === 'legacy'
    ? (sanitizedSlideByNo.value.get(slide.slide_no) ?? slide)
    : slide
}

function mountAllThumbnails() {
  displaySlideGroups.value.forEach((group) => {
    group.slides.forEach((slide) => thumbnailMounted.value.add(slide.slide_no))
  })
}

/**
 * 缩略图懒挂载：卡片进入视口（含 300px 预载带）才渲染真实模板，控制大课程的
 * 一次性挂载成本；无 IntersectionObserver 的环境（旧浏览器/jsdom）直接全量挂载。
 */
function observeThumbnailCards() {
  if (typeof IntersectionObserver === 'undefined') {
    mountAllThumbnails()
    return
  }
  thumbnailObserver?.disconnect()
  thumbnailObserver = new IntersectionObserver((entries, observer) => {
    entries.forEach((item) => {
      if (!item.isIntersecting) return
      const slideNo = Number((item.target as HTMLElement).dataset.slideNo)
      if (Number.isFinite(slideNo) && slideNo > 0) thumbnailMounted.value.add(slideNo)
      observer.unobserve(item.target)
    })
  }, { rootMargin: '300px' })
  void nextTick(() => {
    document
      .querySelectorAll<HTMLElement>('.slide-thumbnail-card[data-slide-no]')
      .forEach((card) => thumbnailObserver?.observe(card))
  })
}

watch([directoryViewMode, directoryEntries], ([viewMode]) => {
  if (viewMode === 'thumbnails') observeThumbnailCards()
  else thumbnailObserver?.disconnect()
})

/** 当前是否在视觉 fixture 的 course-slides 场景下（后端没有真实缩略图） */
const isFixtureThumbnails = computed(
  () => visualFixture.value === 'course-slides',
)

/**
 * 为视觉 fixture 的幻灯片生成"模拟缩略图"中的占位行宽度（百分比）。
 * - 根据幻灯片 content_html 实际正文长度生成 3-5 行；
 * - 不引入随机性（同一张幻灯片多次渲染一致，避免缩略图抖动）。
 */
function getMockLines(slide: CourseSlide | any): number[] {
  const html: string = slide.content_html || slide.title || ''
  const text = html
    .replace(/<style[\s\S]*?<\/style>/gi, ' ')
    .replace(/<script[\s\S]*?<\/script>/gi, ' ')
    .replace(/<[^>]*>/g, ' ')
    .replace(/&nbsp;/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
  // 简单按字符长度切分，每行 8-14 个字符
  const chunkSize = 11
  const lineCount = Math.max(3, Math.min(5, Math.ceil(text.length / chunkSize)))
  const lines: number[] = []
  for (let i = 0; i < lineCount; i += 1) {
    const start = i * chunkSize
    const end = Math.min(start + chunkSize, text.length)
    const ratio = end > start ? (end - start) / chunkSize : 0.5
    // 用确定性的方式生成宽度（基于字符 hash 决定）避免随机抖动
    const seed = (text.charCodeAt(start % Math.max(text.length, 1)) || 65) + i * 7
    const variation = (seed % 20) - 10 // -10 ~ +10
    const width = Math.round(50 + ratio * 35 + variation)
    lines.push(Math.max(35, Math.min(95, width)))
  }
  return lines
}

// --- 目录视图切换 ---
/** 全部 PPT 张数（用于切换按钮的可访问性标签） */
const totalSlideCount = computed(() => displaySlideGroups.value.reduce(
  (sum, group) => sum + group.slides.length,
  0,
))

/**
 * 切换目录展示形态：
 * - 当前是目录 → 切到缩略图视图（同时自动展开目录侧栏）
 * - 当前是缩略图 → 切回目录视图
 * 切换时不影响主舞台的当前播放页。
 */
function switchDirectoryView(mode: 'list' | 'thumbnails') {
  if (directoryViewMode.value === mode) return
  directoryViewMode.value = mode
  if (mode === 'thumbnails' && !directoryOpen.value) {
    directoryOpen.value = true
  }
}
</script>

<style scoped lang="scss">
.course-slides-page {
  display: flex;
  width: 100%;
  height: 100%;
  min-height: 0;
  flex-direction: column;
  color: var(--ea-text-primary);
  background: #fff;
}

.slides-topbar {
  position: relative;
  z-index: 4;
  display: grid;
  grid-template-columns: minmax(220px, 1fr) auto minmax(220px, 1fr);
  align-items: center;
  min-height: 72px;
  padding: 0 36px;
  border-bottom: 1px solid var(--ea-border);
  background: #fff;
}

.slides-topbar button,
.slides-directory button,
.slides-notes button,
.slides-pagination button {
  font: inherit;
}

.slides-topbar__back,
.slides-topbar__actions > button,
.slides-progress-control > button {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  min-height: 40px;
  color: var(--ea-text-primary);
  font-size: 14px;
}

.slides-topbar__back {
  justify-self: start;
}

.slides-topbar__back .el-icon {
  font-size: 18px;
}

.slides-topbar__course {
  display: grid;
  gap: 5px;
  text-align: center;
}

.slides-topbar__course strong {
  font-size: 18px;
  font-weight: 650;
}

.slides-topbar__course span {
  color: var(--ea-text-secondary);
  font-size: 13px;
}

.slides-topbar__actions {
  display: flex;
  justify-self: end;
  gap: 24px;
}

.slides-progress-control {
  position: relative;
}

.slides-progress-popover {
  position: absolute;
  top: 44px;
  right: 0;
  display: grid;
  min-width: 150px;
  gap: 4px;
  padding: 14px;
  border: 1px solid var(--ea-border);
  border-radius: 8px;
  background: #fff;
  box-shadow: var(--ea-shadow-md);
}

.slides-progress-popover strong {
  color: var(--ea-primary);
  font-size: 22px;
}

.slides-progress-popover span {
  color: var(--ea-text-secondary);
  font-size: 12px;
}

.slides-state {
  width: min(1100px, calc(100% - 48px));
  margin: 32px auto;
  padding: 32px;
  border: 1px solid var(--ea-border);
  border-radius: var(--ea-radius-card);
}

.slides-state--message {
  display: grid;
  min-height: 500px;
  place-items: center;
}

.courseware-loading__stage { display: grid; gap: 6px; margin-bottom: 22px; text-align: center; }
.courseware-loading__stage strong { color: var(--ea-text-primary); font-size: 20px; }
.courseware-loading__stage span { color: var(--ea-text-secondary); }

.structured-courseware-stage,
.typed-block-parallel {
  width: min(1280px, calc(100% - 48px));
  margin: 28px auto;
}

.legacy-courseware-label { margin: 0 0 10px; padding: 7px 12px; color: #b46b05; border: 1px solid #f3c969; border-radius: 6px; background: #fffaf0; font-size: 12px; }
.typed-block-parallel { padding: 22px; border: 1px solid var(--ea-border); border-radius: 10px; background: #fff; }
.typed-block-parallel__heading { margin: 0; font-size: 19px; }
.typed-block-parallel__scope,
.typed-block-parallel__meta { color: var(--ea-text-secondary); }
.typed-block-parallel__course-gate { margin: 14px 0; padding: 12px 16px; color: #8a4b05; border: 1px solid #f3c969; border-radius: 7px; background: #fffaf0; }
.typed-block-parallel__course-gate p,
.typed-block-parallel__course-gate ul { margin: 0; }
.typed-block-parallel__course-gate ul { margin-top: 8px; padding-left: 20px; }
.typed-block-parallel__error { color: #b42318; }
.typed-block-parallel__list { display: grid; gap: 14px; }
.typed-block-seed-dialog { position: fixed; z-index: 1000; inset: 50% auto auto 50%; width: min(520px, calc(100% - 40px)); padding: 24px; border: 1px solid #f3c969; border-radius: 10px; background: #fff; box-shadow: 0 18px 60px rgba(16, 24, 40, 0.18); transform: translate(-50%, -50%); }
.typed-block-seed-dialog h2 { margin: 0 0 12px; }
.typed-block-seed-dialog button { min-height: 40px; margin-top: 12px; padding: 0 18px; color: #fff; border-radius: 6px; background: var(--ea-primary); }

.slides-primary-button {
  min-height: 42px;
  padding: 0 22px;
  color: #fff;
  border-radius: 7px;
  background: var(--ea-primary);
  font-weight: 600;
}

.slides-workspace {
  display: grid;
  grid-template-columns: minmax(250px, 300px) minmax(0, 1fr) 166px;
  min-height: 0;
  flex: 1;
  gap: 18px;
  padding: 20px 10px 28px;
  transition: grid-template-columns 0.2s ease;
}

.course-slides-page--notes-open .slides-workspace {
  grid-template-columns: minmax(250px, 300px) minmax(0, 1fr) 300px;
}

/* ===== Redesign layout ===== */
.course-slides-page--redesign {
  display: flex;
  flex-direction: column;
  height: 100vh;
  overflow: hidden;
}

.course-slides-page--redesign .slides-workspace--redesign {
  flex: 1;
  min-height: 0;
  padding-bottom: 0;
}

/* Center main area (with tabs) */
.slides-main-area {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  gap: 12px;
}

/* Course info panel (collapsible sub-nav) */
.slides-info-panel {
  width: 100%;
  flex-shrink: 0;
  /* Expand to fill available space when open, collapse to trigger height when closed */
  max-height: 44px;
  overflow: hidden;
  transition: max-height 0.4s ease;
}

.slides-main-area.is-info-open .slides-info-panel {
  flex: 1;
  min-height: 0;
  max-height: none;
}

/* View content area - smooth hide when info panel expands */
.slides-view-area {
  flex: 1 1 auto;
  width: 100%;
  min-height: 0;
  display: flex;
  flex-direction: column;
  gap: 12px;
  overflow: hidden;
  opacity: 1;
  max-height: 10000px;
  transition: opacity 0.3s ease, max-height 0.35s ease;
}

.slides-view-area.is-collapsed {
  opacity: 0;
  max-height: 0;
  pointer-events: none;
  flex: 0;
  gap: 0;
}

/* View mode tabs */
.slides-view-tabs {
  display: flex;
  gap: 4px;
  flex-shrink: 0;
  padding: 0 4px;
}

.slides-view-tab {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 8px 16px;
  border: none;
  background: transparent;
  color: var(--ea-text-secondary);
  font-size: 14px;
  font-weight: 500;
  cursor: pointer;
  border-bottom: 2px solid transparent;
  transition: all 0.2s;
}

.slides-view-tab:hover {
  color: var(--ea-text-primary);
}

.slides-view-tab.is-active {
  color: var(--ea-primary);
  border-bottom-color: var(--ea-primary);
  font-weight: 600;
}

.slides-view-tab .el-icon {
  font-size: 16px;
}

/* Watch stage */
.slides-watch-stage {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  gap: 12px;
  position: relative;
}

.slides-canvas--fallback {
  flex: 1;
  min-height: 0;
}

/* Read stage */
.slides-read-stage {
  flex: 1;
  min-height: 0;
  overflow: hidden;
  display: flex;
  flex-direction: column;
  position: relative;
}

.slides-read-stage__content {
  flex: 1 1 auto;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.slides-directory,
.slides-notes,
.slides-canvas {
  min-width: 0;
  border: 1px solid var(--ea-border);
  border-radius: var(--ea-radius-control);
  background: #fff;
}

.slides-directory {
  display: flex;
  flex: 1;
  min-height: 200px;
  max-height: 100%;
  flex-direction: column;
  overflow: hidden;
}

.slides-directory--closed {
  width: 58px;
  justify-self: start;
}

.slides-directory__heading,
.slides-notes__toggle {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  min-height: 58px;
  padding: 0 16px;
  border-bottom: 1px solid var(--ea-border-light);
}

.slides-directory__heading > div,
.slides-directory__heading > div > span,
.slide-directory-group__heading > span {
  display: flex;
  align-items: center;
  gap: 10px;
}

.slides-directory__heading strong,
.slides-notes__toggle strong {
  font-size: 15px;
}

.slides-directory--closed .slides-directory__heading > div {
  display: none;
}

.slides-directory__body {
  min-height: 0;
  overflow-y: auto;
  padding: 8px 10px 12px;
}

.slides-directory__skeleton {
  padding: 8px 6px;
}

.slides-directory__empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 32px 12px;
  color: var(--ea-text-secondary);
  text-align: center;
}

.slides-directory__empty-icon {
  display: inline-flex;
  width: 40px;
  height: 40px;
  align-items: center;
  justify-content: center;
  color: var(--ea-primary);
  font-size: 20px;
}

.slides-directory__empty p {
  margin: 0;
  color: var(--ea-text-primary);
  font-size: 13px;
  font-weight: 550;
}

.slides-directory__empty span {
  font-size: 12px;
}

.slides-directory__empty-icon .is-rotating {
  animation: slides-directory-spin 1s linear infinite;
}

@keyframes slides-directory-spin {
  from { transform: rotate(0deg); }
  to { transform: rotate(360deg); }
}

.slide-directory-group {
  border-bottom: 1px solid var(--ea-border-light);
  border-radius: 6px;
  transition: background 0.18s ease;
}

.slide-directory-group:last-child {
  border-bottom: 0;
}

/* 阅读模式下的活动组：浅色背景 + 左侧高亮条，让用户清晰知道正阅读哪个章节 */
.slide-directory-group--read-active {
  background: var(--ea-primary-soft-2);
  position: relative;
}

.slide-directory-group--read-active::before {
  position: absolute;
  top: 6px;
  bottom: 6px;
  left: 0;
  width: 3px;
  border-radius: 2px;
  background: var(--ea-primary);
  content: '';
}

/* 生成中的章节占位：虚线框 + 旋转图标，仅提示、不可进入 */
.slide-directory-group--generating {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 10px 8px;
  margin-bottom: 6px;
  border: 1px dashed var(--ea-border);
  border-radius: 6px;
  color: var(--ea-text-secondary);
  cursor: default;
}

.slide-directory-group__generating-title {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.slide-directory-group__generating-title .is-rotating {
  animation: slides-directory-spin 1s linear infinite;
}

.slide-directory-group__generating-title strong {
  overflow: hidden;
  color: var(--ea-text-secondary);
  font-size: 13px;
  font-weight: 600;
  white-space: nowrap;
  text-overflow: ellipsis;
}

.slide-directory-group__generating-hint {
  flex-shrink: 0;
  color: var(--ea-text-secondary);
  font-size: 12px;
}

.slide-directory-group__heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  width: 100%;
  min-height: 44px;
  color: var(--ea-text-primary);
  text-align: left;
}

.slide-directory-group__heading .el-icon {
  flex: 0 0 auto;
  font-size: 15px;
}

.slide-directory-group__heading > span .el-icon {
  color: #53657f;
  font-size: 17px;
}

.slide-directory-group__heading strong {
  overflow: hidden;
  font-size: 13px;
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.slide-directory-group__items {
  display: grid;
  gap: 2px;
  padding-bottom: 8px;
}

.slide-directory-group__items--flat {
  padding-bottom: 0;
}

.slide-directory-item {
  display: grid;
  grid-template-columns: 28px minmax(0, 1fr);
  gap: 8px;
  align-items: center;
  width: 100%;
  min-height: 38px;
  padding: 0 10px;
  color: var(--ea-text-secondary);
  text-align: left;
  border-radius: 5px;
}

.slide-directory-item span {
  font-size: 12px;
  font-variant-numeric: tabular-nums;
}

.slide-directory-item strong {
  overflow: hidden;
  font-size: 12px;
  font-weight: 450;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.slide-directory-item:hover {
  background: #f6f8fc;
}

.slide-directory-item--active {
  position: relative;
  color: var(--ea-primary);
  background: var(--ea-primary-soft-2);
}

.slide-directory-item--active::before {
  position: absolute;
  top: 0;
  bottom: 0;
  left: 0;
  width: 2px;
  background: var(--ea-primary);
  content: '';
}

.slides-stage {
  display: grid;
  grid-template-rows: minmax(0, 1fr) auto;
  min-width: 0;
  min-height: 0;
  gap: 16px;
}

.slides-stage--empty {
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 32px;
}

.slides-canvas {
  min-height: 0;
  overflow: auto;
  padding: 42px 54px 32px;
}

.slides-pagination {
  display: grid;
  grid-template-columns: 1fr auto 1fr;
  align-items: center;
}

.slides-pagination > span {
  min-width: 72px;
  text-align: center;
  font-size: 13px;
  font-variant-numeric: tabular-nums;
}

.slides-page-button {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 10px;
  width: 138px;
  min-height: 45px;
  border: 1px solid var(--ea-primary);
  border-radius: 7px;
  font-size: 14px;
  font-weight: 550;
}

.slides-page-button--previous {
  justify-self: start;
  color: var(--ea-primary);
  background: #fff;
}

.slides-page-button--next {
  justify-self: end;
  color: #fff;
  background: var(--ea-primary);
}

.slides-page-button:disabled {
  cursor: not-allowed;
  opacity: 0.45;
}

.sync-error {
  position: absolute;
  right: 50%;
  bottom: 84px;
  z-index: 2;
  margin: 0;
  padding: 8px 12px;
  color: #b42318;
  border-radius: 6px;
  background: #fef3f2;
  font-size: 12px;
  transform: translateX(50%);
}

.slides-notes {
  min-height: 0;
  overflow: hidden;
  transition: width 0.2s ease;
}

.slides-notes__toggle {
  width: 100%;
  text-align: left;
}

.slides-notes__toggle > .el-icon:first-child {
  color: var(--ea-primary);
  font-size: 18px;
}

.slides-notes > p {
  margin: 0;
  padding: 0 16px;
  color: var(--ea-text-secondary);
  font-size: 12px;
  line-height: 1.7;
}

.slides-notes--open > p {
  margin-top: 16px;
}

.slides-notes textarea {
  width: calc(100% - 32px);
  height: 240px;
  margin: 14px 16px 8px;
  padding: 12px;
  resize: vertical;
  color: var(--ea-text-primary);
  border: 1px solid var(--ea-border);
  border-radius: 7px;
  outline: none;
  font: inherit;
  font-size: 13px;
  line-height: 1.65;
}

.slides-notes textarea:focus {
  border-color: var(--ea-primary);
  box-shadow: 0 0 0 3px var(--ea-primary-soft-2);
}

.slides-notes__storage {
  display: block;
  padding: 0 16px;
  color: var(--ea-text-tertiary);
  font-size: 11px;
}

.slides-notes__storage--saved {
  color: var(--ea-primary);
}

.slides-notes__status {
  padding: 0 16px 12px;
}

.slides-notes__retry {
  padding: 0;
  color: #b42318;
  font-size: 11px;
  text-align: left;
  cursor: pointer;
  background: none;
  border: none;
}

@media (max-width: 1200px) {
  .slides-workspace,
  .course-slides-page--notes-open .slides-workspace {
    grid-template-columns: 250px minmax(0, 1fr) 150px;
  }

  .slides-canvas {
    padding: 34px 32px 26px;
  }
}

@media (max-width: 900px) {
  .slides-topbar {
    grid-template-columns: auto minmax(0, 1fr) auto;
    padding: 0 16px;
  }

  .slides-topbar__course {
    padding: 0 10px;
  }

  .slides-topbar__course strong,
  .slides-topbar__course span {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .slides-topbar__back span,
  .slides-topbar__actions span {
    display: none;
  }

  .slides-topbar__actions {
    gap: 14px;
  }

  .slides-workspace,
  .course-slides-page--notes-open .slides-workspace {
    grid-template-columns: 1fr;
    padding: 14px;
  }

  .slides-directory,
  .slides-notes {
    display: none;
  }

  .slides-canvas {
    padding: 24px 18px;
  }

  .slides-page-button {
    width: 112px;
  }
}

/* 语音朗读控制栏 */
.slides-narration-bar {
  position: fixed;
  left: 0;
  right: 0;
  bottom: 0;
  z-index: 50;
  padding: 12px 24px;
  border-top: 1px solid var(--ea-border);
  background: #fff;
  box-shadow: 0 -4px 16px rgba(0, 0, 0, 0.06);
}

.slides-narration-bar__inner {
  display: flex;
  flex-direction: column;
  gap: 10px;
  max-width: 1280px;
  margin: 0 auto;
}

.slides-narration-bar__consent {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 16px;
  color: var(--ea-text-secondary);
  font-size: 13px;
}

.slides-narration-bar__controls {
  display: flex;
  align-items: center;
  gap: 16px;
  flex-wrap: wrap;
}

.slides-narration-bar__autoplay {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--ea-text-secondary);
  font-size: 13px;
  cursor: pointer;
  user-select: none;
}

.slides-narration-bar__autoplay input[type="checkbox"] {
  width: 14px;
  height: 14px;
  cursor: pointer;
  accent-color: var(--ea-primary);
}

.slides-narration-bar__error {
  margin: 0;
  color: #b42318;
  font-size: 13px;
}

.slides-narration-bar__player {
  width: 100%;
}

/* 缩略图 tooltip */
.slide-thumbnail-tooltip {
  width: 240px;
  overflow: hidden;
  border-radius: 6px;
  background: #fff;
}

.slide-thumbnail-tooltip img {
  display: block;
  width: 100%;
  height: auto;
  object-fit: cover;
}

.slide-thumbnail-placeholder {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 4px;
  width: 240px;
  height: 135px;
  color: #94a3b8;
  background: #f1f5f9;
  font-size: 13px;
  text-align: center;
  padding: 8px 12px;
  box-sizing: border-box;
}

.slide-thumbnail-placeholder__num {
  display: inline-block;
  padding: 2px 8px;
  background: rgba(37, 99, 235, 0.1);
  color: var(--ea-primary);
  border-radius: 10px;
  font-size: 11px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  letter-spacing: 0.5px;
}

.slide-thumbnail-placeholder__title {
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  color: #475569;
  font-size: 12px;
  line-height: 1.4;
  max-width: 100%;
}

.slide-thumbnail-placeholder__hint {
  margin-top: 2px;
  color: #94a3b8;
  font-size: 11px;
}

.slides-topbar__actions .is-active {
  color: var(--ea-primary);
}

/* === 目录头部操作区（视图切换） === */
.slides-directory__heading-actions {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-left: auto;
}

.slides-directory__view-toggle {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 30px;
  height: 30px;
  border: 1px solid var(--ea-border);
  border-radius: 6px;
  background: #fff;
  color: var(--ea-text-secondary);
  cursor: pointer;
  transition: all 0.18s ease;
}

.slides-directory__view-toggle:hover {
  border-color: var(--ea-primary);
  color: var(--ea-primary);
  background: var(--ea-primary-soft);
}

.slides-directory__view-toggle:focus-visible {
  outline: 2px solid var(--ea-primary);
  outline-offset: 1px;
}

.slides-directory__view-toggle svg {
  width: 16px;
  height: 16px;
}

/* === 缩略图视图（替代目录列表的"全部缩略图"模式） === */
.slide-thumbnail-group {
  margin-bottom: 18px;
}

.slide-thumbnail-group:last-child {
  margin-bottom: 4px;
}

.slide-thumbnail-group__heading {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 4px 6px 10px;
  color: var(--ea-text-primary);
  font-size: 13px;
  font-weight: 600;
}

.slide-thumbnail-group__heading::before {
  content: '';
  display: inline-block;
  width: 3px;
  height: 12px;
  background: var(--ea-primary);
  border-radius: 2px;
}

.slide-thumbnail-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(140px, 1fr));
  gap: 12px;
  padding: 0 4px;
}

/* 生成中章节的缩略图占位卡片 */
.slide-thumbnail-group--generating {
  cursor: default;
}

.slide-thumbnail-card--generating {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  min-height: 96px;
  border: 1px dashed var(--ea-border);
  background: #fff;
  color: var(--ea-text-secondary);
  font-size: 12px;
  cursor: default;
}

.slide-thumbnail-card--generating .is-rotating {
  animation: slides-directory-spin 1s linear infinite;
}

.slide-thumbnail-card {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 8px;
  background: #fff;
  border: 1px solid var(--ea-border);
  border-radius: 8px;
  cursor: pointer;
  transition: all 0.18s ease;
  text-align: left;
  font: inherit;
  color: inherit;
}

.slide-thumbnail-card:hover {
  border-color: var(--ea-primary);
  box-shadow: 0 4px 12px rgba(37, 99, 235, 0.12);
  transform: translateY(-1px);
}

.slide-thumbnail-card:focus-visible {
  outline: 2px solid var(--ea-primary);
  outline-offset: 1px;
}

.slide-thumbnail-card--active {
  border-color: var(--ea-primary);
  background: var(--ea-primary-soft);
  box-shadow: 0 0 0 2px rgba(37, 99, 235, 0.18) inset;
}

.slide-thumbnail-card__preview {
  position: relative;
  width: 100%;
  aspect-ratio: 16 / 9;
  overflow: hidden;
  border-radius: 6px;
  background: #f1f5f9;
  display: flex;
  align-items: center;
  justify-content: center;
}

.slide-thumbnail-card__preview img {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.slide-thumbnail-card__fallback {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 4px;
  width: 100%;
  height: 100%;
  color: #94a3b8;
  font-size: 12px;
  text-align: center;
  padding: 6px;
  box-sizing: border-box;
}

.slide-thumbnail-card__num {
  display: inline-block;
  padding: 2px 8px;
  background: rgba(37, 99, 235, 0.12);
  color: var(--ea-primary);
  border-radius: 10px;
  font-size: 11px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  letter-spacing: 0.5px;
}

.slide-thumbnail-card__placeholder-text {
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  color: #94a3b8;
  font-size: 11px;
  line-height: 1.4;
  max-width: 100%;
}

/* === 模拟缩略图（视觉 fixture 用） === */
.slide-thumbnail-card__mock {
  position: relative;
  display: flex;
  flex-direction: column;
  width: 100%;
  height: 100%;
  overflow: hidden;
  border-radius: 6px;
  color: #1f2937;
  /* 模拟真实 PPT 缩略图的浅色渐变背景 */
  background: linear-gradient(135deg, #f8fafc 0%, #eef2ff 50%, #e0e7ff 100%);
  font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', 'PingFang SC',
    'Hiragino Sans GB', 'Microsoft YaHei', sans-serif;
}

.slide-thumbnail-card__mock--cover {
  background: linear-gradient(135deg, #1e3a8a 0%, #2563eb 50%, #3b82f6 100%);
  color: #fff;
}

.slide-thumbnail-card__mock--summary {
  background: linear-gradient(135deg, #f0fdf4 0%, #dcfce7 50%, #bbf7d0 100%);
}

.slide-thumbnail-card__mock-chrome {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 4px 6px;
  border-bottom: 1px solid rgba(15, 23, 42, 0.08);
  font-size: 7px;
  opacity: 0.85;
}

.slide-thumbnail-card__mock--cover .slide-thumbnail-card__mock-chrome {
  border-bottom-color: rgba(255, 255, 255, 0.2);
}

.slide-thumbnail-card__mock-num {
  display: inline-block;
  padding: 1px 4px;
  border-radius: 3px;
  background: rgba(37, 99, 235, 0.18);
  color: var(--ea-primary);
  font-size: 7px;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
  letter-spacing: 0.3px;
}

.slide-thumbnail-card__mock--cover .slide-thumbnail-card__mock-num {
  background: rgba(255, 255, 255, 0.22);
  color: #fff;
}

.slide-thumbnail-card__mock-chapter {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 65%;
  font-size: 7px;
  color: #475569;
}

.slide-thumbnail-card__mock--cover .slide-thumbnail-card__mock-chapter {
  color: rgba(255, 255, 255, 0.78);
}

.slide-thumbnail-card__mock-body {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 4px;
  padding: 6px 8px 8px;
  min-height: 0;
}

.slide-thumbnail-card__mock-title {
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  font-size: 9px;
  font-weight: 700;
  line-height: 1.25;
  color: inherit;
}

.slide-thumbnail-card__mock--cover .slide-thumbnail-card__mock-title {
  font-size: 11px;
  -webkit-line-clamp: 3;
}

.slide-thumbnail-card__mock-lines {
  display: flex;
  flex-direction: column;
  gap: 3px;
  margin-top: auto;
}

.slide-thumbnail-card__mock-line {
  display: block;
  height: 3px;
  border-radius: 2px;
  background: rgba(15, 23, 42, 0.12);
}

.slide-thumbnail-card__mock--cover .slide-thumbnail-card__mock-line {
  background: rgba(255, 255, 255, 0.32);
}

.slide-thumbnail-card__mock--summary .slide-thumbnail-card__mock-line {
  background: rgba(22, 101, 52, 0.18);
}

.slide-thumbnail-card__caption {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 0 2px 2px;
}

.slide-thumbnail-card__index {
  color: var(--ea-text-secondary);
  font-size: 11px;
  font-weight: 500;
  font-variant-numeric: tabular-nums;
  letter-spacing: 0.5px;
}

.slide-thumbnail-card__title {
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  color: var(--ea-text-primary);
  font-size: 12px;
  font-weight: 600;
  line-height: 1.35;
}

.slide-thumbnail-card__group {
  color: var(--ea-text-secondary);
  font-size: 11px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
</style>
