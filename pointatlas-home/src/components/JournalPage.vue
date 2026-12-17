<script setup>
// 知乎探索手记页：按时间线沉淀拍立得实拍、刘看山讲稿、孩子提问与感言，
// 突出「知乎启蒙答主墙」与「探索周报长图」双向社区联动（不再保留印章墙）。
import { ref, computed, onMounted, nextTick } from 'vue'
import {
  state,
  openPage,
  openJournalEntry,
  journalStats,
  journalAuthorList,
  planetOf,
  toast
} from '../store/home.js'
import { EXPLORE_ASSET_BASE, STAGE_LABEL } from '../config.js'
import {
  groupJournalByDay,
  moodLabel,
  buildWeeklyText,
  renderWeeklyJournalCanvas,
  renderJournalCardCanvas,
  WEEKLY_REPORT_TEMPLATES
} from '../lib/journal.js'
import { downloadDataUrl, copyText } from '../lib/treasure-share.js'
import { useEscape } from '../lib/useEscape.js'
import StampArt from './StampArt.vue'
import PostalStamp from './PostalStamp.vue'
import AuthorMindmapStage from './AuthorMindmapStage.vue'
import StampAtlasStage from './StampAtlasStage.vue'
import JournalKanshan from './JournalKanshan.vue'
import JournalSample from './JournalSample.vue'
import { STAMP_ENTRIES } from '../data/stamp-library.js'

const FILTERS = [
  { id: 'all', label: '全部手记' },
  { id: 'due', label: '待回访' },
  { id: 'zhihu', label: '有知乎原帖' },
  { id: 'noted', label: '写过感言' },
  { id: 'treasure', label: '藏宝图点亮' }
]

const weeklyOpen = ref(false)
const weeklyBusy = ref(false)
const weeklyImg = ref('')
const weeklyDraft = ref('')
const weeklyTemplate = ref('scrapbook')
const weeklyEntries = ref([])
let weeklyRenderSeq = 0

useEscape(() => { weeklyOpen.value = false }, { enabled: () => weeklyOpen.value })

const summary = computed(() => journalStats())
const authors = computed(() => journalAuthorList())

const sampleOpen = ref(false)
const samplePhoto = EXPLORE_ASSET_BASE + 'sample-eaves.jpg'
async function exploreFromJournal(view) {
  sampleOpen.value = false
  openPage('explore')
  await nextTick()
  window.dispatchEvent(new CustomEvent('pointatlas:show-home', { detail: { view } }))
}

// 答主筛选卡：默认只露「全部答主 + 最常出现的 6 位 + 已选中的那位」，
// 其余收进「更多 N 位」；展开后限高可滚动，避免 22 个 chip 把左栏撑得又长又乱。
const AUTHOR_PREVIEW_COUNT = 6
const authorListExpanded = ref(false)
const previewAuthors = computed(() => {
  const list = authors.value
  const top = list.slice(0, AUTHOR_PREVIEW_COUNT)
  const active = state.journalAuthorFilter
  if (active && !top.some(item => item.name === active)) {
    const hit = list.find(item => item.name === active)
    if (hit) return [...top, hit]
  }
  return top
})
const visibleAuthors = computed(() => (authorListExpanded.value ? authors.value : previewAuthors.value))
const hiddenAuthorCount = computed(() => Math.max(0, authors.value.length - previewAuthors.value.length))
const authorMoreLabel = computed(() => (
  authorListExpanded.value ? '收起' : `更多 ${hiddenAuthorCount.value} 位`
))

// 答主墙全屏导图：常驻挂载、用 open 切换（不要 v-if），关闭时才能播反向收回动画
const authorCardRef = ref(null)
const authorStageOpen = ref(false)
const authorStageRect = ref(null)
function openAuthorStage() {
  const el = authorCardRef.value
  if (el) {
    const rect = el.getBoundingClientRect()
    authorStageRect.value = { left: rect.left, top: rect.top, width: rect.width, height: rect.height }
  } else {
    authorStageRect.value = null
  }
  authorStageOpen.value = true
}
onMounted(() => {
  const params = new URLSearchParams(window.location.search)
  if (params.get('page') === 'journal' && params.get('view') === 'stars') openAuthorStage()
})
function closeAuthorStage() {
  authorStageOpen.value = false
  const url = new URL(window.location.href)
  if (url.searchParams.get('view') !== 'stars') return
  url.searchParams.delete('view', 'stars')
  window.history.replaceState(window.history.state, '', url.pathname + url.search + url.hash)
}
function onAuthorStagePick(entry) {
  if (!state.journal.includes(entry)) return
  closeAuthorStage()
  openJournalEntry(entry, state.journal)
}
function onAuthorStageFilter(name) {
  state.journalAuthorFilter = name || ''
}

// 邮票收集册：卡片里只放三张叠放封面；点开是全屏倾斜平铺舞台（可拖拽、自动横移）
// 邮票池用全集 STAMP_ENTRIES（36 枚内容库 + 72 枚花），计数、叠放与舞台点选都认全集
const collectedLabels = computed(() => new Set(state.atlas.map(item => item.label)))
const stamps = computed(() => STAMP_ENTRIES.map(entry => ({
  id: entry.id,
  name: entry.name,
  collected: collectedLabels.value.has(entry.name)
})))
const collectedCount = computed(() => stamps.value.filter(s => s.collected).length)
const collectedNameList = computed(() => stamps.value.filter(s => s.collected).map(s => s.name))
const stackStamps = computed(() => {
  const collected = stamps.value.filter(stamp => stamp.collected)
  const pending = stamps.value.filter(stamp => !stamp.collected)
  return [...collected, ...pending].slice(0, 3)
})

// 邮票册全屏舞台：常驻挂载、用 open 切换（不要 v-if），关闭时才能播反向收回动画
const stampCardRef = ref(null)
const stampStageOpen = ref(false)
const stampStageRect = ref(null)
function openStampStage() {
  const el = stampCardRef.value
  if (el) {
    const rect = el.getBoundingClientRect()
    stampStageRect.value = { left: rect.left, top: rect.top, width: rect.width, height: rect.height }
  } else {
    stampStageRect.value = null
  }
  stampStageOpen.value = true
}
function onStampStagePick(name) {
  stampStageOpen.value = false
  const stamp = stamps.value.find(item => item.name === name)
  if (stamp) onStampTap(stamp)
}

function onStampTap(stamp) {
  if (!stamp.collected) {
    toast(`去探索页拍下「${stamp.name}」，就能把这枚邮票变成彩色收进手账～`)
    return
  }
  const item = state.atlas.find(entry => entry.label === stamp.name)
  if (item) openJournalEntry(item)
}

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

// 手记右栏：月历 / 周历，点击某一天进入手账详情并可在详情里左右切换
const WEEKDAY_LABELS = ['一', '二', '三', '四', '五', '六', '日']
const journalView = ref('month')
function latestJournalDate() {
  const stamps = state.journal.map(entry => Number(entry.ts) || 0).filter(Boolean)
  return new Date(stamps.length ? Math.max(...stamps) : Date.now())
}
const calendarCursor = ref(latestJournalDate())
function localDateKey(date) {
  return `${date.getFullYear()}-${date.getMonth() + 1}-${date.getDate()}`
}
function startOfWeek(date) {
  const next = new Date(date.getFullYear(), date.getMonth(), date.getDate())
  next.setDate(next.getDate() - ((next.getDay() + 6) % 7))
  return next
}
function addCalendarDays(date, amount) {
  return new Date(date.getFullYear(), date.getMonth(), date.getDate() + amount)
}
function sameCalendarDay(a, b) {
  return localDateKey(a) === localDateKey(b)
}
const calendarEntryMap = computed(() => {
  const map = new Map()
  for (const entry of filteredEntries.value) {
    const date = new Date(Number(entry.ts) || Date.now())
    const key = localDateKey(date)
    if (!map.has(key)) map.set(key, [])
    map.get(key).push(entry)
  }
  for (const list of map.values()) list.sort((a, b) => (Number(b.ts) || 0) - (Number(a.ts) || 0))
  return map
})
const calendarDays = computed(() => {
  const cursor = calendarCursor.value
  const start = journalView.value === 'month'
    ? startOfWeek(new Date(cursor.getFullYear(), cursor.getMonth(), 1))
    : startOfWeek(cursor)
  const length = journalView.value === 'month' ? 42 : 7
  return Array.from({ length }, (_, index) => {
    const date = addCalendarDays(start, index)
    return {
      date,
      key: localDateKey(date),
      entries: calendarEntryMap.value.get(localDateKey(date)) || [],
      inMonth: date.getMonth() === cursor.getMonth(),
      today: sameCalendarDay(date, new Date())
    }
  })
})
const calendarPeriodCount = computed(() => {
  if (journalView.value === 'month') {
    return filteredEntries.value.filter(entry => {
      const date = new Date(Number(entry.ts) || Date.now())
      return date.getFullYear() === calendarCursor.value.getFullYear()
        && date.getMonth() === calendarCursor.value.getMonth()
    }).length
  }
  return calendarDays.value.reduce((sum, day) => sum + day.entries.length, 0)
})
const calendarPeriodLabel = computed(() => {
  const cursor = calendarCursor.value
  if (journalView.value === 'month') {
    return `${cursor.getFullYear()} 年 ${cursor.getMonth() + 1} 月`
  }
  const first = calendarDays.value[0]?.date || cursor
  const last = calendarDays.value[6]?.date || cursor
  return `${first.getMonth() + 1} 月 ${first.getDate()} 日 – ${last.getMonth() + 1} 月 ${last.getDate()} 日`
})
const featuredCalendarLabel = ref('')
const calendarPeriodEntries = computed(() => {
  if (journalView.value === 'month') {
    return filteredEntries.value
      .filter(entry => {
        const date = new Date(Number(entry.ts) || Date.now())
        return date.getFullYear() === calendarCursor.value.getFullYear()
          && date.getMonth() === calendarCursor.value.getMonth()
      })
      .slice()
      .sort((a, b) => (Number(b.ts) || 0) - (Number(a.ts) || 0))
  }
  return calendarDays.value
    .flatMap(day => day.entries)
    .slice()
    .sort((a, b) => (Number(b.ts) || 0) - (Number(a.ts) || 0))
})
const featuredCalendarEntry = computed(() => (
  calendarPeriodEntries.value.find(entry => entry.label === featuredCalendarLabel.value)
  || calendarPeriodEntries.value[0]
  || filteredEntries.value[0]
  || null
))
const exporting = ref(false)
async function exportFeatured() {
  const entry = featuredCalendarEntry.value
  if (!entry || exporting.value || state.userMode !== 'parent') return
  exporting.value = true
  try {
    const png = await renderJournalCardCanvas(entry)
    if (state.userMode !== 'parent' || !state.journal.includes(entry)) return
    if (!downloadDataUrl(png, `pointatlas-手记-${entry.label}.png`)) throw new Error('Invalid PNG')
    toast('已生成手记图片')
  } catch {
    toast('暂时没能生成手记图片，请再试一次。')
  } finally {
    exporting.value = false
  }
}

function weekdayLabel(date) {
  return WEEKDAY_LABELS[(date.getDay() + 6) % 7]
}
function shiftCalendar(direction) {
  const cursor = calendarCursor.value
  if (journalView.value === 'month') {
    calendarCursor.value = new Date(cursor.getFullYear(), cursor.getMonth() + direction, 1)
  } else {
    calendarCursor.value = addCalendarDays(cursor, direction * 7)
  }
}
function resetCalendarToday() {
  calendarCursor.value = new Date()
}
function chooseJournalView(view) {
  if (!['month', 'week'].includes(view)) return
  journalView.value = view
  featuredCalendarLabel.value = ''
}
function openCalendarDay(day) {
  if (!day?.entries?.length) return
  featuredCalendarLabel.value = day.entries[0].label
  openJournalEntry(day.entries[0], filteredEntries.value.length ? filteredEntries.value : state.journal)
}
function openWeekEntry(entry) {
  featuredCalendarLabel.value = entry.label
  openJournalEntry(entry, filteredEntries.value)
}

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
  weeklyEntries.value = sourceList
  weeklyTemplate.value = 'scrapbook'
  weeklyImg.value = ''
  weeklyOpen.value = true
  await renderWeeklyPreview()
}

async function renderWeeklyPreview() {
  const seq = ++weeklyRenderSeq
  weeklyBusy.value = true
  weeklyImg.value = ''
  try {
    const img = await renderWeeklyJournalCanvas(weeklyEntries.value, { template: weeklyTemplate.value })
    if (seq === weeklyRenderSeq) weeklyImg.value = img
  } catch {
    if (seq === weeklyRenderSeq) toast('周报图片合成失败，仍可直接复制知乎分享文案。')
  } finally {
    if (seq === weeklyRenderSeq) weeklyBusy.value = false
  }
}

async function chooseWeeklyTemplate(id) {
  if (!WEEKLY_REPORT_TEMPLATES.some(item => item.id === id) || weeklyTemplate.value === id) return
  weeklyTemplate.value = id
  await renderWeeklyPreview()
}

async function copyWeeklyDraft() {
  const ok = await copyText(weeklyDraft.value)
  toast(ok ? '已复制探索周报知乎文案 ✓' : '请手动复制文本框内容')
}

function downloadWeekly() {
  if (!weeklyImg.value) return
  const template = WEEKLY_REPORT_TEMPLATES.find(item => item.id === weeklyTemplate.value)
  downloadDataUrl(weeklyImg.value, `pointatlas-知乎探索周报-${template?.name || '手账'}-${Date.now()}.png`)
  toast(`已下载「${template?.name || '探索周报'}」版本 ✓`)
}
</script>

<template>
  <section class="page" data-page="journal" aria-labelledby="journal-page-title">
    <div class="page-art" aria-hidden="true"></div>

    <div class="jnl-scroll">
    <div class="page-body jnl-shell">
      <!-- 手账封面抬头 -->
      <header class="jnl-cover">
        <div class="jnl-cover-copy">
          <span class="jnl-kicker"><i>知</i> 博物探索手账</span>
          <h2 id="journal-page-title">知乎探索手记</h2>
          <p v-if="summary.total" class="jnl-sub">
            {{ summary.total }} 篇手记 · 认识 {{ summary.authors }} 位知乎答主
            <template v-if="summary.due"> · {{ summary.due }} 篇待回访</template>
          </p>
          <p v-else class="jnl-sub">照片、提问和小发现，都可以留在这里。</p>
        </div>
        <JournalKanshan :entry="featuredCalendarEntry || state.journal[0]" />
        <div v-if="summary.total && state.userMode === 'parent'" class="jnl-downloads">
          <button
            v-if="featuredCalendarEntry" type="button" class="duo-3d-btn jnl-export-btn"
            data-parent-only :disabled="exporting" @click="exportFeatured"
            :aria-label="`保存「${featuredCalendarEntry.label}」为 PNG 图片`"
            :title="`保存「${featuredCalendarEntry.label}」为 PNG 图片`"
          >
            {{ exporting ? '正在生成…' : '导出本篇图片' }}
          </button>
          <button
            type="button"
            class="duo-3d-btn is-gold jnl-weekly-btn"
            data-parent-only
            @click="openWeeklyReport"
          >
            生成知乎探索周报
          </button>
        </div>
      </header>

      <!-- 左栏：收集类内容（邮票收集册 + 答主致谢墙）。宽屏钉在左侧，窄屏回到抬头下面 -->
      <aside class="jnl-side">
      <!-- 知乎启蒙答主致谢墙（按答主筛选 TA 带孩子认识了什么）：放在邮票册上面，默认只露前 6 位 -->
      <section ref="authorCardRef" class="jnl-authors-bar" aria-label="我与答主的发现星图">
        <div class="jnl-authors-head">
          <h3><i aria-hidden="true">知</i>我和知乎答主</h3>
          <button
            type="button"
            class="jnl-authors-stage-btn"
            aria-haspopup="dialog"
            :aria-expanded="authorStageOpen"
            @click="openAuthorStage"
          >
            <b aria-hidden="true">✦</b> 发现星图
          </button>
        </div>
        <small v-if="authors.length" class="jnl-authors-tip">点一位答主，看看 TA 带你发现了什么</small>
        <small v-else class="jnl-authors-tip">
          {{ summary.total ? '按主题看看你的发现，遇到知乎答主时也会在这里相连。' : '先看看示例星图。写下第一篇手记，就会长出自己的分支。' }}
        </small>
        <div v-if="authors.length" class="jnl-authors-list" :data-expanded="authorListExpanded ? 'true' : 'false'">
          <button
            type="button"
            class="jnl-author-chip"
            :aria-pressed="!state.journalAuthorFilter"
            @click="state.journalAuthorFilter = ''"
          >
            全部答主 <em>{{ authors.length }}</em>
          </button>
          <button
            v-for="a in visibleAuthors"
            :key="a.name"
            type="button"
            class="jnl-author-chip"
            :aria-pressed="state.journalAuthorFilter === a.name"
            @click="toggleAuthor(a.name)"
          >
            @{{ a.name }} <em>{{ a.count }}</em>
          </button>
          <button
            v-if="authors.length > AUTHOR_PREVIEW_COUNT"
            type="button"
            class="jnl-author-chip is-more"
            :aria-expanded="authorListExpanded"
            @click="authorListExpanded = !authorListExpanded"
          >
            {{ authorMoreLabel }}
          </button>
        </div>
      </section>

      <!-- 邮票收集册：灰度 = 还没收集，彩色 = 已收进手账；点开是全屏倾斜平铺舞台 -->
      <section ref="stampCardRef" class="jnl-stampbook" aria-labelledby="jnl-stampbook-title">
        <div class="jnl-stampbook-head">
          <div class="jnl-stampbook-copy">
            <span class="jnl-stampbook-kicker"><i>邮</i> 邮票收集册</span>
            <h3 id="jnl-stampbook-title">{{ collectedCount ? `已收集 ${collectedCount} / ${stamps.length} 枚` : '收集第一枚邮票' }}</h3>
          </div>
        </div>
        <button
          type="button"
          class="jnl-stamp-stack"
          aria-label="全屏展开邮票收集册"
          aria-haspopup="dialog"
          :aria-expanded="stampStageOpen"
          aria-describedby="jnl-stamp-help"
          @click="openStampStage"
        >
          <span class="jnl-stamp-deck" aria-hidden="true">
            <span
              v-for="(stamp, index) in stackStamps"
              :key="stamp.id"
              class="jnl-stamp-deck-card"
              :data-slot="index"
            >
              <PostalStamp :label="stamp.name" :collected="stamp.collected" eager />
            </span>
            <span class="jnl-stamp-deck-badge"><i>邮</i></span>
          </span>
          <span class="jnl-stamp-stack-action">
            全屏展开邮票册
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6.5 9.5 12 15l5.5-5.5"/></svg>
          </span>
          <span id="jnl-stamp-help" class="jnl-stamp-stack-hint">展开后拖动画面，浏览全部 {{ stamps.length }} 枚邮票。</span>
        </button>
      </section>
      </aside>

      <!-- 右栏：手记本体（筛选条 + 月历/周历），宽屏作为主内容 -->
      <div class="jnl-main">
      <!-- 手记筛选条 -->
      <div v-if="summary.total" class="filters jnl-filters" role="tablist" aria-label="筛选探索手记">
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

      <!-- 月历 / 周历：像探索手账的日历页，点日期打开图三式详情 -->
      <div v-if="filteredEntries.length" class="jnl-calendar-shell">
        <div class="jnl-scrap-tabs" aria-hidden="true"><i></i><i></i><i></i></div>
        <div class="jnl-calendar-book">
          <section class="jnl-calendar-page" aria-label="探索手账日历">
            <div class="jnl-calendar-toolbar">
              <div class="jnl-calendar-views" role="tablist" aria-label="手记日历视图">
                <button
                  type="button"
                  class="jnl-calendar-view"
                  :aria-selected="journalView === 'month'"
                  @click="chooseJournalView('month')"
                >月历</button>
                <button
                  type="button"
                  class="jnl-calendar-view"
                  :aria-selected="journalView === 'week'"
                  @click="chooseJournalView('week')"
                >周历</button>
              </div>
              <div class="jnl-calendar-period">
                <button type="button" aria-label="上一周期" @click="shiftCalendar(-1)">‹</button>
                <span>
                  <strong>{{ calendarPeriodLabel }}</strong>
                  <em>{{ calendarPeriodCount }} 个发现</em>
                </span>
                <button type="button" aria-label="下一周期" @click="shiftCalendar(1)">›</button>
              </div>
              <button type="button" class="jnl-calendar-today" @click="resetCalendarToday">回到今天</button>
            </div>

            <div class="jnl-calendar-weekdays" aria-hidden="true">
              <span v-for="label in WEEKDAY_LABELS" :key="label">{{ label }}</span>
            </div>

            <div v-if="journalView === 'month'" class="jnl-calendar-month">
              <article
                v-for="day in calendarDays"
                :key="day.key"
                class="jnl-cal-day"
                :data-outside="!day.inMonth"
                :data-today="day.today"
                :data-has-entry="day.entries.length > 0"
                :tabindex="day.entries.length ? 0 : -1"
                :role="day.entries.length ? 'button' : undefined"
                :aria-label="day.entries.length ? `${day.date.getMonth() + 1}月${day.date.getDate()}日，${day.entries.length} 篇手记` : undefined"
                @click="openCalendarDay(day)"
                @keydown.enter.prevent="openCalendarDay(day)"
              >
                <header>
                  <strong>{{ day.date.getDate() }}</strong>
                  <small v-if="day.entries.length">{{ day.entries.length }} 枚</small>
                </header>
                <div v-if="day.entries.length" class="jnl-cal-stack">
                  <span
                    v-for="(entry, entryIndex) in day.entries.slice(0, 2)"
                    :key="entry.id"
                    class="jnl-cal-thumb"
                    :style="{ '--scrap-tilt': `${entryIndex ? 6 : -4}deg` }"
                  >
                    <img v-if="entry.photo || entry.thumb" :src="entry.photo || entry.thumb" :alt="entry.label" />
                    <StampArt v-else :label="entry.label" :planet="themeId(entry)" :thumb="entry.thumb" />
                  </span>
                  <span v-if="day.entries.length > 2" class="jnl-cal-more">+{{ day.entries.length - 2 }}</span>
                </div>
                <span v-if="day.entries.length" class="jnl-cal-label">{{ day.entries[0].label }}</span>
              </article>
            </div>

            <div v-else class="jnl-calendar-week">
              <article
                v-for="day in calendarDays"
                :key="day.key"
                class="jnl-week-day"
                :data-today="day.today"
                :data-has-entry="day.entries.length > 0"
              >
                <header>
                  <span>周{{ weekdayLabel(day.date) }}</span>
                  <strong>{{ day.date.getMonth() + 1 }} / {{ day.date.getDate() }}</strong>
                </header>
                <div v-if="day.entries.length" class="jnl-week-entries">
                  <button
                    v-for="entry in day.entries"
                    :key="entry.id"
                    type="button"
                    class="jnl-week-entry"
                    @click="openWeekEntry(entry)"
                  >
                    <span class="jnl-week-thumb">
                      <img v-if="entry.photo || entry.thumb" :src="entry.photo || entry.thumb" :alt="entry.label" />
                      <StampArt v-else :label="entry.label" :planet="themeId(entry)" :thumb="entry.thumb" />
                    </span>
                    <span class="jnl-week-copy">
                      <strong>{{ entry.label }}</strong>
                      <small>{{ entry.scene || entry.author || themeName(entry) }}</small>
                    </span>
                  </button>
                </div>
                <p v-else class="jnl-week-empty">留白</p>
              </article>
            </div>
          </section>

          <aside v-if="featuredCalendarEntry" class="jnl-scrap-page" aria-label="本期探索拼贴">
            <span class="jnl-scrap-tape" aria-hidden="true"></span>
            <button
              type="button"
              class="jnl-scrap-polaroid jnl-scrap-open"
              :aria-label="`打开手记：${featuredCalendarEntry.label}`"
              @click="openJournalEntry(featuredCalendarEntry, filteredEntries)"
            >
              <span class="jnl-scrap-photo">
                <img
                  v-if="featuredCalendarEntry.photo || featuredCalendarEntry.thumb"
                  :src="featuredCalendarEntry.photo || featuredCalendarEntry.thumb"
                  :alt="featuredCalendarEntry.label"
                />
                <StampArt
                  v-else
                  :label="featuredCalendarEntry.label"
                  :planet="themeId(featuredCalendarEntry)"
                  :thumb="featuredCalendarEntry.thumb"
                />
              </span>
              <span class="jnl-scrap-caption">
                <strong>{{ featuredCalendarEntry.label }}</strong>
                <small>{{ featuredCalendarEntry.scene || themeName(featuredCalendarEntry) }}</small>
              </span>
            </button>

            <div class="jnl-scrap-memo">
              <span class="jnl-scrap-memo-label">看山手记 · MEMORY</span>
              <strong>{{ featuredCalendarEntry.title || featuredCalendarEntry.label }}</strong>
              <p>{{ featuredCalendarEntry.myNote || featuredCalendarEntry.summary || '这个周期又收进了一枚新的好奇。' }}</p>
            </div>

            <div class="jnl-scrap-counter" aria-hidden="true">
              <span>{{ String(calendarPeriodCount).padStart(2, '0') }}</span>
              <small>个发现<br />收进本期</small>
            </div>
            <span class="jnl-scrap-doodle" aria-hidden="true">⌁</span>
          </aside>
        </div>
      </div>

      <!-- 筛选为空或首次空手记 -->
      <div v-else-if="state.journal.length" class="jnl-empty jnl-empty-filter">
        <span class="jnl-empty-kicker">这一页暂时留白</span>
        <p class="jnl-empty-title">这个筛选条件下还没有手记。</p>
        <button
          type="button"
          class="duo-3d-btn is-ghost"
          @click="state.journalFilter = 'all'; state.journalAuthorFilter = ''"
        >
          查看全部手记
        </button>
      </div>
      <div v-else class="jnl-empty jnl-empty-first">
        <div class="jnl-empty-art">
          <div class="jnl-empty-polaroid">
            <img :src="samplePhoto" alt="故宫屋檐上两只朝向不同的小兽" />
            <span class="jnl-empty-polaroid-caption">屋檐上的小兽</span>
          </div>
          <span class="jnl-empty-sticker" aria-hidden="true">好奇<br />待续</span>
        </div>
        <div class="jnl-empty-copy">
          <span class="jnl-empty-kicker">空白手账页</span>
          <p class="jnl-empty-title">手记本还空着第一页</p>
          <p class="muted">点一点照片里的细节，或选一个好奇的问题。刘看山会把讲解和你的问题记进这里。</p>
          <div class="jnl-first-actions">
            <button type="button" class="duo-3d-btn is-blue" @click="exploreFromJournal('camera')">
              去拍第一件好奇的东西
            </button>
            <button type="button" class="duo-3d-btn jnl-example-btn" aria-haspopup="dialog" @click="sampleOpen = true">
              看看示例手记
            </button>
          </div>
        </div>
      </div>
      </div>
    </div>
    </div>

    <JournalSample v-if="sampleOpen" :photo="samplePhoto"
      @close="sampleOpen = false" @explore="exploreFromJournal" />

    <!-- 知乎探索周报长图弹窗（家长专属：儿童态入口已收起，这里再兜一层） -->
    <Transition name="sheet">
      <div v-if="weeklyOpen" class="overlay" data-parent-only @click.self="weeklyOpen = false">
        <div class="h-sheet tmap-journal-sheet paper-sheet" role="dialog" aria-modal="true" aria-labelledby="weekly-title">
          <div class="h-sheet-head">
            <h2 id="weekly-title">我的知乎探索周报</h2>
            <button type="button" class="x" aria-label="关闭" @click="weeklyOpen = false">×</button>
          </div>
          <div class="h-sheet-body">
            <p class="muted">3 套本地拼贴手账模板，可切换预览；刘看山在右下角陪孩子一起分享本周发现。</p>
            <div class="weekly-template-tabs" role="tablist" aria-label="探索周报模板">
              <button
                v-for="tpl in WEEKLY_REPORT_TEMPLATES"
                :key="tpl.id"
                type="button"
                class="weekly-template-tab"
                :aria-selected="weeklyTemplate === tpl.id"
                @click="chooseWeeklyTemplate(tpl.id)"
              >
                <strong>{{ tpl.name }}</strong>
                <small>{{ tpl.note }}</small>
              </button>
            </div>
            <div class="tmap-poster-box">
              <p v-if="weeklyBusy" class="muted">正在绘制探索周报长图…</p>
              <img v-else-if="weeklyImg" :src="weeklyImg" :alt="`${weeklyTemplate} 知乎探索周报长图预览`" class="tmap-poster-img" />
            </div>
            <section class="panel">
              <p class="panel-label">知乎想法 / 文章分享文案（可编辑）</p>
              <textarea v-model="weeklyDraft" class="tmap-textarea" rows="4" aria-label="知乎探索周报分享文案"></textarea>
            </section>
          </div>
          <div class="h-sheet-foot tmap-sheet-actions">
            <button type="button" class="h-pill" @click="copyWeeklyDraft">复制文案</button>
            <button type="button" class="h-pill" :disabled="!weeklyImg" @click="downloadWeekly">下载当前版本</button>
            <a class="cta tmap-link-cta" href="https://www.zhihu.com/" target="_blank" rel="noopener noreferrer">
              去知乎发想法 ↗
            </a>
          </div>
        </div>
      </div>
    </Transition>

    <!-- 答主墙全屏导图：常驻挂载，用 open 控制显隐（关闭时播反向收回动画） -->
    <AuthorMindmapStage
      :open="authorStageOpen"
      :origin-rect="authorStageRect"
      :authors="authors"
      :entries="state.journal"
      :active-author="state.journalAuthorFilter || ''"
      @close="closeAuthorStage"
      @pick="onAuthorStagePick"
      @filter="onAuthorStageFilter"
    />

    <!-- 邮票收集册全屏舞台：常驻挂载，用 open 控制显隐（关闭时播反向收回动画） -->
    <StampAtlasStage
      :open="stampStageOpen"
      :origin-rect="stampStageRect"
      :collected="collectedNameList"
      @close="stampStageOpen = false"
      @pick="onStampStagePick"
    />
  </section>
</template>

<style scoped>
/* 纸页从导航下方开始滚动，顶栏与全屏舞台均留在滚动区域之外。 */
.jnl-scroll {
  position: absolute;
  inset: var(--journal-top) 0 0;
  overflow: auto;
  overscroll-behavior: contain;
  scroll-padding-block: 18px;
}
.jnl-scroll > .jnl-shell {
  height: auto;
  min-height: 100%;
}
.jnl-side > .jnl-authors-bar, .jnl-side > .jnl-stampbook {
  flex: none;
  min-height: auto;
}
.jnl-stampbook .jnl-stamp-stack {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  justify-items: center;
  flex: none;
  height: auto;
  min-height: 0;
  gap: 12px;
  padding: 18px 12px 20px;
  overflow: visible;
}
.jnl-stampbook .jnl-stamp-stack::before { inset: 0; }
/* 为三张邮票旋转、悬停展开后的外沿留空，按钮与说明各自占一行。 */
.jnl-stamp-stack .jnl-stamp-deck {
  width: min(328px, 100%);
  height: auto;
  aspect-ratio: 3 / 2;
  margin: 0 0 6px;
}
.jnl-stamp-deck .jnl-stamp-deck-card { top: 48%; width: 40%; }
.jnl-stamp-stack .jnl-stamp-stack-action {
  height: auto;
  min-height: 44px;
  padding: 8px 18px;
  line-height: 1.35;
  background: #2663a7;
  border: 2px solid var(--blue, #1772f6);
  border-radius: var(--radius-xs);
  box-shadow: var(--shadow-sm);
}
.jnl-stamp-stack .jnl-stamp-stack-hint {
  margin: 0;
  color: #435f68;
  font: 500 .875rem/1.55 var(--body);
  text-wrap: balance;
}
.jnl-cover {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(275px, 43%);
  gap: 8px 18px;
}
.jnl-cover .jnl-downloads { grid-column: 1; justify-content: flex-start; }
.jnl-cover:has(.jnl-downloads) .journal-friend { grid-area: 1 / 2 / 3 / 3; }
.jnl-authors-head { flex-wrap: wrap; gap: 10px 6px; }
.jnl-authors-head h3 {
  display: flex; gap: 7px; align-items: center; margin: 0;
  color: #183d65; font: 700 1rem/1.35 var(--body);
}
.jnl-authors-head h3 i {
  width: 25px; height: 25px; color: white; background: #0066ff;
  font: 600 1rem/1 var(--body); border: 0; border-radius: 6px;
}
.jnl-authors-tip { font: 400 .86rem/1.6 var(--body); color: #4f6475; }
.jnl-authors-stage-btn {
  min-height: 44px;
  font-size: .9rem;
  color: #fff;
  background: #225999;
  border: 2px solid var(--blue, #1772f6);
  border-radius: var(--radius-xs);
  box-shadow: var(--shadow-sm);
}
.jnl-authors-stage-btn:hover { background: #174b86; }
.jnl-authors-stage-btn b { color: #ffdf73; }
.jnl-empty-first { grid-template-columns: minmax(172px, 28%) minmax(0, 1fr); }
.jnl-empty-art { width: min(100%, 280px); }
.jnl-empty-polaroid img {
  display: block; width: 100%; aspect-ratio: 16 / 10; object-fit: cover;
  border-radius: 2px; border: 1px solid #435a7530;
}
.jnl-empty-polaroid-caption { font: 600 .88rem/1.5 var(--body); }
.jnl-empty-sticker { bottom: 62px; }
.jnl-first-actions { display: flex; flex-wrap: wrap; gap: 6px 12px; }
.jnl-first-actions .duo-3d-btn { font: 600 .875rem/1.35 var(--body); }
.jnl-first-actions .jnl-example-btn {
  background: #fffdf5; color: #21578d; border: var(--line);
  border-radius: var(--radius-xs); box-shadow: var(--shadow-sm); transform: rotate(.6deg);
}
@media (min-width: 1410px) {
  .jnl-cover:has(.jnl-downloads) { grid-template-columns: 1fr auto minmax(315px, 36%); }
  .jnl-cover:has(.jnl-downloads) .journal-friend { grid-area: 1 / 3; }
  .jnl-cover .jnl-downloads { grid-area: 1 / 2; }
}
@media (max-width: 959px) {
  /* 窄屏把星图入口放在封面和月历之间，邮票册仍留在月历下方。 */
  .jnl-side { display: contents; }
  .jnl-stampbook { order: 2; }
}
@media (max-width: 620px) {
  .jnl-cover { grid-template-columns: minmax(0, 1fr); gap: 12px; }
  .jnl-cover:has(.jnl-downloads) .journal-friend { grid-area: auto; }
  .jnl-empty-first { grid-template-columns: minmax(0, 1fr); }
  .jnl-empty-art { width: min(85%, 230px); justify-self: center; }
  .jnl-first-actions { justify-content: center; }
  .jnl-first-actions .duo-3d-btn { padding: 0 10px; font-size: .8125rem; }
}
</style>
