<script setup>
// 单篇探索手记详情：支持手写发现感言与心情贴纸、知乎延伸阅读顺藤摸瓜、3 模式反哺知乎分享卡、
// 拍立得单页手记 PNG 导出、与藏宝图迷雾悬赏联动，以及成长回访。
import { ref, computed, watch, nextTick, onMounted } from 'vue'
import {
  state,
  closeOverlay,
  openJournalEntry,
  saveJournalNote,
  loadRelatedZhihu,
  sendJournalToBounty,
  visitJournalEntry,
  planetOf,
  toast
} from '../store/home.js'
import { STAGES, STAGE_LABEL } from '../config.js'
import { formatAgo, formatDay, daysUntil } from '../lib/format.js'
import { zhihuPostUrl } from '../lib/api.js'
import { useEscape } from '../lib/useEscape.js'
import { stampFact } from '../data/stamp-library.js'
import {
  JOURNAL_MOODS,
  buildIdeaText,
  buildHomeworkText,
  buildAskMoreText,
  renderJournalCardCanvas
} from '../lib/journal.js'
import { downloadDataUrl, copyText } from '../lib/treasure-share.js'
import StampArt from './StampArt.vue'
import SourceSticker from './SourceSticker.vue'
import ZhihuQuestion from './ZhihuQuestion.vue'

const myNote = ref('')
const scene = ref('')
const mood = ref('')
const shareMode = ref('idea') // idea | homework | ask
const cardBusy = ref(false)
const cardPreview = ref('')
const moreOpen = ref(false)
const question = ref(null)

const entry = computed(() => state.activeJournal)
const isExample = computed(() => entry.value?.example === 'eaves')
const planet = computed(() => (entry.value ? planetOf(entry.value.label) : null))
const fact = computed(() => (entry.value ? stampFact(entry.value.label) : ''))
const stageIndex = computed(() => (entry.value ? STAGES.indexOf(entry.value.stage) : 0))
const nextReview = computed(() => {
  if (!entry.value) return ''
  if (entry.value.due) return '现在就可以回访'
  const days = daysUntil(entry.value.due_at)
  return days <= 1 ? '明天再回访' : `${days} 天后回访`
})
const hasZhihu = computed(() => !!(entry.value?.url || entry.value?.author))
const detailEntries = computed(() => {
  if (isExample.value) return []
  const labels = Array.isArray(state.journalDetailOrder) ? state.journalDetailOrder : []
  const list = labels.map(label => state.journal.find(item => item.label === label)).filter(Boolean)
  return list.length ? list : state.journal
})
const detailIndex = computed(() => {
  if (!entry.value) return -1
  return detailEntries.value.findIndex(item => item.label === entry.value.label)
})
const canSwitchEntry = computed(() => detailEntries.value.length > 1)

useEscape(closeOverlay)

// 缩略图带（胶片条）：切换手记后把当前项滚到可见范围中间，避免项数多时找不到当前项。
const thumbsEl = ref(null)

function revealActiveThumb() {
  const wrap = thumbsEl.value
  const active = wrap?.querySelector('.journal-detail-thumb.is-active')
  if (!wrap || !active) return
  const target = active.offsetLeft - (wrap.clientWidth - active.offsetWidth) / 2
  wrap.scrollLeft = Math.max(0, target)
}

watch(() => entry.value?.label, () => nextTick(revealActiveThumb))
onMounted(revealActiveThumb)

function stepEntry(delta) {
  if (!canSwitchEntry.value || detailIndex.value < 0) return
  const total = detailEntries.value.length
  const next = detailEntries.value[(detailIndex.value + delta + total) % total]
  if (next) openJournalEntry(next, detailEntries.value)
}

const liveEntry = computed(() => {
  if (!entry.value) return null
  return {
    ...entry.value,
    myNote: myNote.value.trim(),
    scene: scene.value.trim(),
    mood: mood.value
  }
})

const shareDraft = computed(() => {
  if (!liveEntry.value) return ''
  if (shareMode.value === 'homework') return buildHomeworkText(liveEntry.value)
  if (shareMode.value === 'ask') return buildAskMoreText(liveEntry.value)
  return buildIdeaText(liveEntry.value)
})

const postUrl = computed(() => zhihuPostUrl(entry.value?.url))
const shareTargetUrl = computed(() => {
  if (shareMode.value === 'homework' && postUrl.value) return postUrl.value
  return 'https://www.zhihu.com/'
})

const shareCtaLabel = computed(() => {
  if (shareMode.value === 'homework') return postUrl.value ? '去原帖交作业 ↗' : '去知乎分享 ↗'
  if (shareMode.value === 'ask') return '去知乎发问 ↗'
  return '去知乎发想法 ↗'
})

watch(entry, val => {
  if (!val) return
  myNote.value = val.myNote || ''
  scene.value = val.scene || ''
  mood.value = val.mood || ''
  cardPreview.value = ''
  moreOpen.value = false
  shareMode.value = val.url ? 'idea' : 'ask'
}, { immediate: true })

function persistNote() {
  if (!entry.value) return
  saveJournalNote(entry.value.label, {
    myNote: myNote.value,
    scene: scene.value,
    mood: mood.value
  })
}

async function copyShareText() {
  const ok = await copyText(shareDraft.value)
  toast(ok ? '已复制知乎分享文案 ✓' : '请手动复制上方文案')
}

async function downloadJournalCard() {
  if (!liveEntry.value || cardBusy.value) return
  cardBusy.value = true
  try {
    const dataUrl = await renderJournalCardCanvas(liveEntry.value)
    cardPreview.value = dataUrl
    downloadDataUrl(dataUrl, `pointatlas-手记-${liveEntry.value.label}.png`)
    toast('已生成并下载拍立得探索手记卡 ✓')
  } catch {
    toast('手记图生成失败，可以直接复制文案发回知乎。')
  } finally {
    cardBusy.value = false
  }
}
</script>

<template>
  <div class="overlay" @click.self="closeOverlay">
    <!-- 翻页键必须是 .overlay 的直接子元素：.h-sheet 的 h-rise 入场动画会为 fixed 后代建立包含块，
         使按钮相对账本（而非视口）定位、挤到装订缝；.overlay 无 transform/filter，fixed 才能贴窗口边缘。 -->
    <button
      v-if="entry && canSwitchEntry"
      type="button"
      class="journal-detail-nav is-prev"
      aria-label="上一篇手记"
      @click="stepEntry(-1)"
    >‹</button>
    <button
      v-if="entry && canSwitchEntry"
      type="button"
      class="journal-detail-nav is-next"
      aria-label="下一篇手记"
      @click="stepEntry(1)"
    >›</button>
    <div v-if="entry" class="h-sheet jnl-detail-sheet" role="dialog" aria-modal="true" aria-labelledby="jnl-detail-title">
      <div class="h-sheet-head">
        <div class="tsheet-title-row">
          <h2 id="jnl-detail-title">{{ isExample ? '示例手记 · 不计入进度' : entry.label }}</h2>
          <span v-if="entry.fromTreasure" class="jnl-treasure-stamp">藏宝图点亮</span>
          <span v-if="canSwitchEntry" class="journal-detail-counter">{{ detailIndex + 1 }} / {{ detailEntries.length }}</span>
        </div>
        <button type="button" class="x" aria-label="关闭" @click="closeOverlay">×</button>
      </div>

      <div class="h-sheet-body">
        <!-- 图三式打开式手账页 -->
        <div class="jnl-book-spread">
          <aside class="jnl-book-cover">
            <div class="jnl-book-photo">
              <img v-if="isExample || entry.photo" :src="entry.photo || entry.thumb" :alt="entry.label" />
              <StampArt v-else :label="entry.label" :planet="planet?.id || ''" :thumb="entry.thumb" />
              <span v-if="!isExample" class="jnl-book-photo-caption">探索记录 · {{ formatDay(entry.ts) }}</span>
            </div>
            <div class="jnl-book-cover-copy">
              <span v-if="isExample" class="jnl-book-kicker">故宫屋檐 · 看图探索</span>
              <span v-else class="jnl-book-kicker">探索手账 · {{ STAGE_LABEL[entry.stage] }}</span>
              <h3>{{ entry.label }}</h3>
              <div class="tsheet-tags">
                <span v-if="planet" class="tag">{{ planet.name.replace(/星球$/, '') }}</span>
                <span v-if="isExample && entry.quizPassed" class="tag">小测答对了</span>
                <span v-if="entry.scene" class="jnl-scene-badge">{{ entry.scene }}</span>
              </div>
              <p v-if="!isExample" class="stage-line">
                <span class="stage-dot" aria-hidden="true">
                  <i v-for="(s, i) in STAGES" :key="s" :class="{ on: i <= stageIndex }"></i>
                </span>
                {{ STAGE_LABEL[entry.stage] }}
              </p>
              <p v-if="!isExample" class="muted">记录于 {{ formatAgo(entry.ts) }} · {{ nextReview }}</p>
              <p v-if="!isExample && entry.due_at" class="muted">
                已回访 {{ entry.reviews }} 次 · 下次回访：{{ formatDay(entry.due_at) }}
              </p>
            </div>
            <div v-if="isExample && entry.excerpt" class="jnl-book-memo">
              <span>知乎摘录 · 团队留存</span>
              <p>{{ entry.excerpt }}</p>
              <small>留存截图 · 原文链接未核实</small>
            </div>
            <div v-else-if="!isExample" class="jnl-book-memo">
              <span>看山批注 · MUSEUM NOTE</span>
              <p>{{ fact || entry.summary || '把眼前看到的小细节，认真记成自己的发现。' }}</p>
            </div>
          </aside>

          <section
            class="jnl-book-page"
            :data-page-index="String(Math.max(detailIndex + 1, 1)).padStart(2, '0')"
            :aria-label="canSwitchEntry ? `第 ${detailIndex + 1} 篇，共 ${detailEntries.length} 篇` : undefined"
          >
            <div class="jnl-book-page-head">
              <span>探索解说</span>
              <strong>{{ entry.label }}</strong>
            </div>
            <p class="jnl-book-summary">{{ entry.summary || fact || '我和看山把这个有趣的细节记进了手账。' }}</p>

            <div v-if="entry.questions?.length" class="jnl-book-questions">
              <h4>{{ isExample ? '这次的追问' : '我还想知道' }}</h4>
              <ul>
                <li v-for="q in entry.questions" :key="q">{{ q }}</li>
              </ul>
            </div>

            <blockquote v-if="entry.myNote" class="jnl-book-note">
              “{{ entry.myNote }}”
            </blockquote>

            <div class="jnl-book-source">
              <template v-if="hasZhihu">
                <span class="jnl-book-source-badge">知</span>
                <div>
                  <strong>{{ entry.title || '知乎原帖科普' }}</strong>
                  <small v-if="entry.author">知乎答主 @{{ entry.author }}</small>
                </div>
                <template v-if="!isExample && entry.url">
                  <a v-if="postUrl" data-parent-only :href="postUrl" target="_blank" rel="noopener noreferrer">读原文 ↗</a>
                  <small v-else>原文链接未核实</small>
                </template>
              </template>
              <template v-else-if="isExample">
                <div><strong>本地示例</strong><small>未提供原帖链接</small></div>
              </template>
              <template v-else>
                <span class="jnl-book-source-badge">?</span>
                <div><strong>看山小百科 · 第三方 AI 补充</strong><small>尚未关联知乎原帖</small></div>
              </template>
            </div>

            <ZhihuQuestion
              v-if="!isExample && state.userMode === 'parent'"
              :key="entry.label"
              ref="question"
              :record="'journal:' + entry.label"
              :draft="buildAskMoreText(liveEntry)"
            />

            <svg class="jnl-book-doodle" viewBox="0 0 120 96" aria-hidden="true">
              <circle cx="53" cy="53" r="28"></circle>
              <circle cx="53" cy="53" r="22" stroke-dasharray="2 5"></circle>
              <path d="m53 34 7 19-7-4-7 4 7-19Zm0 38-7-19 7 4 7-4-7 19Z"></path>
              <path d="M96 17v16M88 25h16M18 19l3 8 8 3-8 3-3 8-3-8-8-3 8-3 3-8ZM101 67l2 5 5 2-5 2-2 5-2-5-5-2 5-2 2-5Z"></path>
            </svg>

            <button
              v-if="!isExample && state.userMode === 'parent'"
              type="button"
              class="jnl-detail-more-toggle"
              data-parent-only
              :aria-expanded="moreOpen"
              @click="moreOpen = !moreOpen"
            >
              {{ moreOpen ? '收起编辑与分享' : '展开编辑与分享' }}
              <span aria-hidden="true">{{ moreOpen ? '⌃' : '⌄' }}</span>
            </button>
          </section>
        </div>

        <template v-if="state.userMode === 'parent'">
        <Transition v-if="!isExample" name="sheet">
        <div v-if="moreOpen" class="jnl-detail-more">
        <!-- 板块 1：我的发现小记（可编辑 + 心情贴纸） -->
        <section class="panel jnl-note-editor">
          <p class="panel-label">我的发现小记（随时补充孩子的话）</p>
          <div class="jnl-mood-row" role="group" aria-label="选择心情贴纸">
            <button
              v-for="m in JOURNAL_MOODS"
              :key="m.id"
              type="button"
              class="jnl-mood-btn"
              :aria-pressed="mood === m.id"
              @click="mood = mood === m.id ? '' : m.id"
            >
              {{ m.label }}
            </button>
          </div>
          <input
            v-model="scene"
            type="text"
            class="tmap-input"
            maxlength="40"
            placeholder="在哪发现的？（例如：公园凉亭、小区楼下…）"
          />
          <textarea
            v-model="myNote"
            class="tmap-textarea"
            rows="2"
            maxlength="180"
            placeholder="记一句孩子当时的发现、感受或冒出的新问题…"
            aria-label="我的发现感言"
          ></textarea>
          <div class="jnl-editor-foot">
            <span class="muted">只保存在本机浏览器，保护孩子隐私。</span>
            <button type="button" class="duo-3d-btn is-blue" @click="persistNote">保存笔记</button>
          </div>
        </section>

        <!-- 板块 2：那天聊了什么 -->
        <section v-if="entry.summary || entry.questions?.length || fact" class="panel">
          <p class="panel-label">那天刘看山讲了什么</p>
          <p v-if="entry.summary" class="jnl-detail-summary">{{ entry.summary }}</p>
          <p v-else-if="fact" class="jnl-detail-summary">{{ fact }}</p>
          <ul v-if="entry.questions?.length" class="jnl-q-list">
            <li v-for="q in entry.questions" :key="q"><i>问</i> {{ q }}</li>
          </ul>
        </section>

        <!-- 板块 3：知乎原帖出处 + 顺藤摸瓜延伸阅读 -->
        <section class="panel tsheet-zhihu">
          <SourceSticker
            v-if="hasZhihu"
            label="知乎原帖与延伸阅读"
            :title="entry.title || '知乎真实科普内容'"
            :author="entry.author"
            :url="entry.url"
            :excerpt="entry.excerpt"
          />
          <div v-else class="jnl-no-zhihu">
            <p class="muted">这篇发现当时由小百科伴读，尚未关联知乎原帖。</p>
            <button type="button" class="h-chip" data-parent-only @click="sendJournalToBounty(entry)">
              收入藏宝图 · 向知乎征集答案 →
            </button>
          </div>

          <!-- 顺藤摸瓜：从知乎拉 2–3 篇不同角度的延伸好帖 -->
          <div class="jnl-related-area" data-parent-only>
            <button
              type="button"
              class="h-chip is-blue"
              :disabled="state.journalRelatedBusy"
              @click="loadRelatedZhihu(entry)"
            >
              {{ state.journalRelatedBusy ? '正在知乎找延伸好帖…' : '知 · 去知乎再多看几篇延伸好帖' }}
            </button>
            <ul v-if="state.journalRelated.length" class="jnl-related-list">
              <li v-for="rel in state.journalRelated" :key="rel.url">
                <a v-if="zhihuPostUrl(rel.url)" :href="zhihuPostUrl(rel.url)" target="_blank" rel="noopener noreferrer">
                  <strong>{{ rel.title }} ↗</strong>
                  <small>@{{ rel.author }} · {{ rel.excerpt }}</small>
                </a>
              </li>
            </ul>
          </div>
        </section>

        <!-- 板块 4：3 模式反哺知乎社区 -->
        <section class="panel tsheet-receipt" data-parent-only>
          <p class="panel-label"><i>知</i> 把这篇手记分享回知乎社区</p>
          <div class="jnl-share-tabs" role="tablist" aria-label="选择反哺知乎的方式">
            <button type="button" class="jnl-share-tab" :aria-selected="shareMode === 'idea'" @click="shareMode = 'idea'">
              发知乎想法
            </button>
            <button type="button" class="jnl-share-tab" :aria-selected="shareMode === 'homework'" @click="shareMode = 'homework'">
              原帖交作业
            </button>
            <button type="button" class="jnl-share-tab" :aria-selected="shareMode === 'ask'" @click="shareMode = 'ask'">
              带新问发帖
            </button>
          </div>
          <textarea
            class="tmap-textarea"
            rows="4"
            readonly
            :value="shareDraft"
            aria-label="知乎分享文案预览"
          ></textarea>
          <img v-if="cardPreview" :src="cardPreview" alt="拍立得探索手记卡预览" class="tsheet-receipt-preview" />
          <div class="tsheet-inline-actions">
            <button type="button" class="h-chip" @click="copyShareText">复制文案</button>
            <button type="button" class="h-chip" :disabled="cardBusy" @click="downloadJournalCard">
              {{ cardBusy ? '绘图中…' : '下载拍立得手记卡' }}
            </button>
            <a class="h-chip is-blue" :href="shareTargetUrl" target="_blank" rel="noopener noreferrer">
              {{ shareCtaLabel }}
            </a>
            <button v-if="shareMode === 'ask'" type="button" class="h-chip" @click="question?.focusLink()">
              已发布？关联知乎问题
            </button>
          </div>
        </section>

        </div>
        </Transition>
        </template>
      </div>

      <div class="h-sheet-foot">
        <div
          v-if="canSwitchEntry"
          ref="thumbsEl"
          class="journal-detail-thumbs"
          role="tablist"
          aria-label="切换手记"
        >
          <button
            v-for="item in detailEntries"
            :key="item.label"
            type="button"
            role="tab"
            class="journal-detail-thumb"
            :class="{ 'is-active': item.label === entry.label }"
            :aria-selected="item.label === entry.label"
            :aria-label="`查看手记：${item.label}`"
            :title="item.label"
            @click="openJournalEntry(item, detailEntries)"
          >
            <span class="journal-detail-thumb-photo">
              <img
                v-if="item.photo || item.thumb"
                :src="item.photo || item.thumb"
                :alt="item.label"
                loading="lazy"
                decoding="async"
              />
              <StampArt v-else :label="item.label" :planet="planetOf(item.label)?.id || ''" :thumb="item.thumb" />
            </span>
            <span class="journal-detail-thumb-label">{{ item.label }}</span>
          </button>
        </div>
        <div v-if="canSwitchEntry" class="journal-detail-mobile-nav">
          <button type="button" @click="stepEntry(-1)">‹ 上一篇</button>
          <span>{{ detailIndex + 1 }} / {{ detailEntries.length }}</span>
          <button type="button" @click="stepEntry(1)">下一篇 ›</button>
        </div>
        <button type="button" class="h-pill" @click="closeOverlay">{{ isExample ? '返回探索' : '收起' }}</button>
        <button v-if="!isExample" type="button" class="cta" @click="visitJournalEntry(entry)">
          {{ entry.due ? '去回访拍实物' : '再去拍一次' }}
        </button>
      </div>
    </div>
  </div>
</template>

<style scoped>
/* 底部胶片条式缩略图：白底细蓝边的小照片，当前项蓝色描边 + 鹅黄纸影，贴合手账奶油纸风格 */
.journal-detail-thumbs {
  position: relative;
  flex: 1 0 100%;
  display: flex;
  align-items: flex-end;
  justify-content: safe center;
  gap: 9px;
  min-width: 0;
  max-width: 100%;
  padding: 8px 8px 6px;
  overflow-x: auto;
  overflow-y: hidden;
  overscroll-behavior-x: contain;
  scroll-snap-type: x proximity;
  scrollbar-width: thin;
  scrollbar-color: rgba(126, 86, 51, .42) transparent;
}

.journal-detail-thumb {
  flex: 0 0 auto;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 3px;
  width: 64px;
  padding: 4px 4px 3px;
  border: 1.5px solid #8fb2d4;
  border-radius: 3px 4px 3px 5px;
  background: #fffaf0;
  box-shadow: 2px 2px 0 rgba(42, 61, 77, .24);
  transform: rotate(-.8deg);
  scroll-snap-align: center;
  transition: transform .16s ease, box-shadow .16s ease, border-color .16s ease, background-color .16s ease;
}

.journal-detail-thumb:nth-child(even) { transform: rotate(.8deg); }

.journal-detail-thumb:hover {
  border-color: #4f7dac;
  background: #fff;
  box-shadow: 3px 4px 0 #a8c2d5;
  transform: translateY(-2px) rotate(0);
}

.journal-detail-thumb.is-active {
  border-color: var(--zhihu-blue, #1772f6);
  background: #fff;
  box-shadow: 0 0 0 2px #ffe075, 3px 5px 0 #a8c2d5;
  transform: translateY(-3px) rotate(0);
}

.journal-detail-thumb-photo {
  display: block;
  width: 100%;
  aspect-ratio: 1 / 1;
  overflow: hidden;
  border: 1px solid rgba(89, 112, 134, .28);
  border-radius: 2px;
  background: #f1e7d3;
}

.journal-detail-thumb.is-active .journal-detail-thumb-photo {
  border-color: rgba(23, 114, 246, .55);
}

.journal-detail-thumb-photo img,
.journal-detail-thumb-photo :deep(.stamp-art) {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: cover;
  border-radius: 0;
}

.journal-detail-thumb-photo img { filter: saturate(.9) contrast(.96); }

.journal-detail-thumb-label {
  display: block;
  max-width: 100%;
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
  color: #5f4b39;
  font: 700 max(12px, .58rem)/1.2 var(--hand);
  text-align: center;
}

.journal-detail-thumb.is-active .journal-detail-thumb-label { color: #2e5987; }

.journal-detail-thumb:focus-visible {
  outline: 2px solid var(--zhihu-blue, #1772f6);
  outline-offset: 2px;
}

@media (max-width: 720px) {
  .journal-detail-thumbs {
    gap: 7px;
    padding: 8px 4px 6px;
  }

  .journal-detail-thumb { width: 60px; }
}
</style>
