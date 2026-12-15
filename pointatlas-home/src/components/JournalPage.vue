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
import { STAMP_ENTRIES } from '../data/stamp-library.js'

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
const weeklyTemplate = ref('scrapbook')
const weeklyEntries = ref([])
let weeklyRenderSeq = 0

useEscape(() => { weeklyOpen.value = false }, { enabled: () => weeklyOpen.value })

const summary = computed(() => journalStats())
const authors = computed(() => journalAuthorList())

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
function onAuthorStagePick(entry) {
  authorStageOpen.value = false
  if (entry) openJournalEntry(entry, state.journal)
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
          <p v-else class="jnl-sub">拍一件身边的东西，听完讲述就能收下第一篇手记。</p>
        </div>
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
      <section v-if="authors.length" ref="authorCardRef" class="jnl-authors-bar" aria-label="带我认识世界的知乎答主">
        <div class="jnl-authors-head">
          <span><i>知</i> 带我认识世界的知乎答主</span>
          <button
            type="button"
            class="jnl-authors-stage-btn"
            aria-label="打开答主全屏导图"
            @click="openAuthorStage"
          >
            全屏导图 ⤢
          </button>
        </div>
        <small class="jnl-authors-tip">点一位答主，看看 TA 带你发现了什么</small>
        <div class="jnl-authors-list" :data-expanded="authorListExpanded ? 'true' : 'false'">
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
            <h3 id="jnl-stampbook-title">{{ collectedCount ? `已收集 ${collectedCount} / ${stamps.length} 枚` : '探索身边的事物，收集第一枚邮票' }}</h3>
          </div>
          <button
            type="button"
            class="duo-3d-btn is-ghost jnl-stampbook-toggle"
            aria-label="全屏展开邮票收集册"
            @click="openStampStage"
          >
            全屏展开
          </button>
        </div>
        <p class="jnl-stampbook-tip">
          邮票按叠放收纳——点开全屏，看全部 {{ stamps.length }} 枚，可以拖着看。
        </p>
        <button
          type="button"
          class="jnl-stamp-stack"
          aria-label="全屏展开邮票收集册"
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
          <span class="jnl-stamp-stack-hint">{{ collectedCount ? `已收集 ${collectedCount} / ${stamps.length} 枚` : '探索身边的事物，收集第一枚邮票' }}</span>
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
        <div class="jnl-empty-art" aria-hidden="true">
          <div class="jnl-empty-polaroid">
            <svg viewBox="0 0 176 126" focusable="false">
              <ellipse cx="88" cy="108" rx="63" ry="9" fill="rgba(65,111,150,.10)" />
              <path d="M20 42 Q47 31 84 45 L84 99 Q50 86 20 95 Z" fill="#fffaf0" stroke="#4d7fbe" stroke-width="3" stroke-linejoin="round" />
              <path d="M92 45 Q126 31 156 41 L156 94 Q126 85 92 99 Z" fill="#fffaf0" stroke="#4d7fbe" stroke-width="3" stroke-linejoin="round" />
              <path d="M84 45 Q88 43 92 45 L92 99 Q88 101 84 99 Z" fill="#e0f1dd" stroke="#4d7fbe" stroke-width="2" />
              <path d="M32 57q19-5 39 2M32 68q19-5 39 2M32 79q19-5 39 2M105 57q19-5 39-1M105 68q19-5 39-1M105 79q19-5 39-1" fill="none" stroke="#78a3c8" stroke-width="2" stroke-linecap="round" opacity=".58" />
              <path d="M129 43v27l7-5 7 5V39" fill="#ef9279" stroke="#b76250" stroke-width="2" stroke-linejoin="round" />
              <circle cx="152" cy="25" r="13" fill="#ffe075" stroke="#d8a64e" stroke-width="2" />
              <path d="M152 14v-5M163 25h5M159 17l4-4" fill="none" stroke="#d8a64e" stroke-width="2" stroke-linecap="round" />
              <path d="M27 24c0-8 7-14 15-14M29 26c5-2 8-6 9-12" fill="none" stroke="#6fa885" stroke-width="3" stroke-linecap="round" />
              <path d="M56 20l2.5 6 6 2.5-6 2.5L56 37l-2.5-6-6-2.5 6-2.5L56 20Z" fill="#ffd5bf" stroke="#b76250" stroke-width="1.5" stroke-linejoin="round" />
            </svg>
            <span class="jnl-empty-polaroid-caption">第一页 · 等你来画</span>
          </div>
          <span class="jnl-empty-sticker">好奇<br />待续</span>
        </div>
        <div class="jnl-empty-copy">
          <span class="jnl-empty-kicker">空白手账页</span>
          <p class="jnl-empty-title">手记本还空着第一页</p>
          <p class="muted">拍下身边让你好奇的东西，刘看山会自动把实拍图、知乎科普和你的问题记进这里。</p>
          <button type="button" class="duo-3d-btn is-blue" @click="openPage('explore')">
            去拍第一件好奇的东西
          </button>
        </div>
      </div>
      </div>
    </div>

    <!-- 知乎探索周报长图弹窗（家长专属：儿童态入口已收起，这里再兜一层） -->
    <Transition name="sheet">
      <div v-if="weeklyOpen" class="overlay" data-parent-only @click.self="weeklyOpen = false">
        <div class="h-sheet tmap-journal-sheet" role="dialog" aria-modal="true" aria-labelledby="weekly-title">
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
      @close="authorStageOpen = false"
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
