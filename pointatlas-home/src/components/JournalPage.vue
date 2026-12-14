<script setup>
// 知乎探索手记页：按时间线沉淀拍立得实拍、刘看山讲稿、孩子提问与感言，
// 突出「知乎启蒙答主墙」与「探索周报长图」双向社区联动（不再保留印章墙）。
import { ref, computed } from 'vue'
import {
  state,
  openPage,
  openJournalEntry,
  journalStats,
  journalAuthorList,
  planetOf,
  toast
} from '../store/home.js'
import { STAGE_LABEL } from '../config.js'
import {
  groupJournalByDay,
  moodLabel,
  buildWeeklyText,
  renderWeeklyJournalCanvas
} from '../lib/journal.js'
import { downloadDataUrl, copyText } from '../lib/treasure-share.js'
import StampArt from './StampArt.vue'

const FILTERS = [
  { id: 'all', label: '全部手记' },
  { id: 'due', label: '待回访' },
  { id: 'zhihu', label: '有知乎原帖' },
  { id: 'noted', label: '写过感言' },
  { id: 'treasure', label: '藏宝图打卡' }
]

const weeklyOpen = ref(false)
const weeklyBusy = ref(false)
const weeklyImg = ref('')
const weeklyDraft = ref('')

const summary = computed(() => journalStats())
const authors = computed(() => journalAuthorList())

function matchesFilter(entry, filterId) {
  if (filterId === 'all') return true
  if (filterId === 'due') return !!entry.due
  if (filterId === 'zhihu') return !!(entry.url || entry.author)
  if (filterId === 'noted') return !!entry.myNote
  if (filterId === 'treasure') return !!entry.fromTreasure
  return true
}

const filteredEntries = computed(() => {
  return state.journal.filter(entry => {
    if (!matchesFilter(entry, state.journalFilter)) return false
    if (state.journalAuthorFilter && entry.author !== state.journalAuthorFilter) return false
    return true
  })
})

const dayGroups = computed(() => groupJournalByDay(filteredEntries.value))

function countOf(filterId) {
  return state.journal.filter(entry => matchesFilter(entry, filterId)).length
}

function themeName(entry) {
  return planetOf(entry.label).name.replace(/星球$/, '')
}

function themeId(entry) {
  return planetOf(entry.label).id
}

function toggleAuthor(name) {
  state.journalAuthorFilter = state.journalAuthorFilter === name ? '' : name
}

async function openWeeklyReport() {
  if (!state.journal.length) {
    toast('先拍下至少 1 件好奇的东西记进手记，就能生成探索周报啦～')
    return
  }
  const sourceList = filteredEntries.value.length ? filteredEntries.value : state.journal
  weeklyDraft.value = buildWeeklyText(sourceList)
  weeklyImg.value = ''
  weeklyOpen.value = true
  weeklyBusy.value = true
  try {
    weeklyImg.value = await renderWeeklyJournalCanvas(sourceList)
  } catch {
    toast('周报图片合成失败，仍可直接复制知乎分享文案。')
  } finally {
    weeklyBusy.value = false
  }
}

async function copyWeeklyDraft() {
  const ok = await copyText(weeklyDraft.value)
  toast(ok ? '已复制探索周报知乎文案 ✓' : '请手动复制文本框内容')
}

function downloadWeekly() {
  if (!weeklyImg.value) return
  downloadDataUrl(weeklyImg.value, `pointatlas-知乎探索周报-${Date.now()}.png`)
  toast('已下载知乎探索周报长图 ✓')
}
</script>

<template>
  <section class="page" data-page="journal" aria-labelledby="journal-page-title">
    <div class="page-art" aria-hidden="true"></div>

    <div class="page-body jnl-shell">
      <!-- 手账封面抬头 -->
      <header class="jnl-cover">
        <div class="jnl-cover-copy">
          <span class="jnl-kicker"><i>知</i> 博物探索手账</span>
          <h2 id="journal-page-title">知乎探索手记</h2>
          <p class="jnl-sub">
            {{ summary.total }} 篇手记 · 认识 {{ summary.authors }} 位知乎答主
            <template v-if="summary.due"> · {{ summary.due }} 篇待回访</template>
          </p>
        </div>
        <button
          type="button"
          class="duo-3d-btn is-gold jnl-weekly-btn"
          :disabled="summary.total === 0"
          @click="openWeeklyReport"
        >
          生成知乎探索周报
        </button>
      </header>

      <!-- 知乎启蒙答主致谢墙（按答主筛选 TA 带孩子认识了什么） -->
      <section v-if="authors.length" class="jnl-authors-bar" aria-label="带我认识世界的知乎答主">
        <div class="jnl-authors-head">
          <span><i>知</i> 带我认识世界的知乎答主</span>
          <small>点一位答主，看看 TA 带你发现了什么</small>
        </div>
        <div class="jnl-authors-list">
          <button
            type="button"
            class="jnl-author-chip"
            :aria-pressed="!state.journalAuthorFilter"
            @click="state.journalAuthorFilter = ''"
          >
            全部答主 <em>{{ authors.length }}</em>
          </button>
          <button
            v-for="a in authors"
            :key="a.name"
            type="button"
            class="jnl-author-chip"
            :aria-pressed="state.journalAuthorFilter === a.name"
            @click="toggleAuthor(a.name)"
          >
            @{{ a.name }} <em>{{ a.count }}</em>
          </button>
        </div>
      </section>

      <!-- 手记筛选条 -->
      <div class="filters jnl-filters" role="tablist" aria-label="筛选探索手记">
        <button
          v-for="f in FILTERS"
          :key="f.id"
          type="button"
          class="filter"
          :aria-pressed="state.journalFilter === f.id"
          @click="state.journalFilter = f.id"
        >
          {{ f.label }}<span>{{ countOf(f.id) }}</span>
        </button>
      </div>

      <!-- 时间线博物手账流 -->
      <div v-if="dayGroups.length" class="jnl-timeline">
        <section v-for="group in dayGroups" :key="group.key" class="jnl-day-group">
          <div class="jnl-day-head">
            <span class="jnl-day-dot" aria-hidden="true"></span>
            <h3>{{ group.label }}</h3>
            <small>{{ group.items.length }} 篇</small>
          </div>

          <div class="jnl-entries">
            <article
              v-for="entry in group.items"
              :key="entry.id"
              class="jnl-card"
              :data-due="entry.due"
              tabindex="0"
              role="button"
              :aria-label="`打开 ${entry.label} 的探索手记`"
              @click="openJournalEntry(entry)"
              @keydown.enter.prevent="openJournalEntry(entry)"
            >
              <!-- 左侧：微倾斜拍立得实拍框 -->
              <div class="jnl-polaroid">
                <div class="jnl-polaroid-img">
                  <img v-if="entry.photo" :src="entry.photo" :alt="entry.label" />
                  <StampArt v-else :label="entry.label" :planet="themeId(entry)" :thumb="entry.thumb" />
                </div>
                <div class="jnl-polaroid-foot">
                  <span>{{ entry.scene || themeName(entry) }}</span>
                  <span class="jnl-stage-tag" :data-due="entry.due">
                    {{ entry.due ? '待回访' : STAGE_LABEL[entry.stage] }}
                  </span>
                </div>
              </div>

              <!-- 右侧：横线笔记本正文区 -->
              <div class="jnl-content">
                <div class="jnl-card-top">
                  <div class="jnl-card-title-row">
                    <strong>{{ entry.label }}</strong>
                    <span v-if="entry.mood" class="jnl-mood-pill">{{ moodLabel(entry.mood) }}</span>
                    <span v-if="entry.fromTreasure" class="jnl-treasure-stamp">藏宝图打卡</span>
                  </div>
                  <span class="jnl-open-hint" aria-hidden="true">翻开 ›</span>
                </div>

                <p v-if="entry.summary" class="jnl-summary">{{ entry.summary }}</p>
                <p v-else class="jnl-summary is-muted">
                  记录下了这次与「{{ entry.label }}」的相遇，点开可以补充你的发现小记或看知乎延伸好帖。
                </p>

                <p v-if="entry.questions?.length" class="jnl-question-line">
                  <i>问</i> {{ entry.questions[0] }}
                </p>

                <p v-if="entry.myNote" class="jnl-my-note">
                  “{{ entry.myNote }}”
                </p>

                <!-- 底部真实知乎原帖小票 -->
                <div v-if="entry.author || entry.title" class="jnl-zhihu-strip">
                  <i>知</i>
                  <span class="jnl-zhihu-title">{{ entry.title || '知乎原帖科普' }}</span>
                  <span v-if="entry.author" class="jnl-zhihu-author">@{{ entry.author }}</span>
                </div>
                <div v-else class="jnl-zhihu-strip is-companion">
                  <i>?</i>
                  <span class="jnl-zhihu-title">小百科伴读 · 点开可向知乎社区征集更多故事</span>
                </div>
              </div>
            </article>
          </div>
        </section>
      </div>

      <!-- 筛选为空或首次空手记 -->
      <div v-else-if="state.journal.length" class="jnl-empty">
        <p>这个筛选条件下还没有手记。</p>
        <button
          type="button"
          class="duo-3d-btn is-ghost"
          @click="state.journalFilter = 'all'; state.journalAuthorFilter = ''"
        >
          查看全部手记
        </button>
      </div>
      <div v-else class="jnl-empty">
        <p class="jnl-empty-title">手记本还空着第一页</p>
        <p class="muted">拍下身边让你好奇的东西，刘看山会自动把实拍图、知乎科普和你的问题记进这里。</p>
        <button type="button" class="duo-3d-btn is-blue" @click="openPage('explore')">
          去拍第一件好奇的东西
        </button>
      </div>
    </div>

    <!-- 知乎探索周报长图弹窗 -->
    <Transition name="sheet">
      <div v-if="weeklyOpen" class="overlay" @click.self="weeklyOpen = false">
        <div class="h-sheet tmap-journal-sheet" role="dialog" aria-modal="true" aria-labelledby="weekly-title">
          <div class="h-sheet-head">
            <h2 id="weekly-title">我的知乎探索周报</h2>
            <button type="button" class="x" aria-label="关闭" @click="weeklyOpen = false">×</button>
          </div>
          <div class="h-sheet-body">
            <p class="muted">本地合成无隐私拍立得拼贴长图，致谢一路带孩子认识世界的真实知乎答主，家长确认后再发回知乎社区。</p>
            <div class="tmap-poster-box">
              <p v-if="weeklyBusy" class="muted">正在绘制探索周报长图…</p>
              <img v-else-if="weeklyImg" :src="weeklyImg" alt="知乎探索周报长图预览" class="tmap-poster-img" />
            </div>
            <section class="panel">
              <p class="panel-label">知乎想法 / 文章分享文案（可编辑）</p>
              <textarea v-model="weeklyDraft" class="tmap-textarea" rows="4" aria-label="知乎探索周报分享文案"></textarea>
            </section>
          </div>
          <div class="h-sheet-foot tmap-sheet-actions">
            <button type="button" class="h-pill" @click="copyWeeklyDraft">复制文案</button>
            <button type="button" class="h-pill" :disabled="!weeklyImg" @click="downloadWeekly">下载周报长图</button>
            <a class="cta tmap-link-cta" href="https://www.zhihu.com/" target="_blank" rel="noopener noreferrer">
              去知乎发想法 ↗
            </a>
          </div>
        </div>
      </div>
    </Transition>
  </section>
</template>
