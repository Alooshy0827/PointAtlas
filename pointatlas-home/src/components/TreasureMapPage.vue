<script setup>
import '../styles/treasure-duo.css'
import DuoIcon from './DuoIcon.vue'
import TreasureSidePanel from './TreasureSidePanel.vue'
// 知乎藏宝图（多邻国路径交互风格 × 指间万象手绘纸感）：
// - 每个户外主题是一个彩色 3D 单元横幅 + 纵向 S 形蜿蜒圆钮踏脚石路径
// - 刘看山直接站在路径内侧弯道旁陪伴加油，当前任务上方浮出跳动提示气泡
// - 每 4 站末端挂一枚里程碑「手账宝箱」，支持随时预览或通关合成知乎寻宝手账长图
// - 桌面端双栏（最左固定探险侧栏、右侧路径居中），移动端自动折叠为紧凑顶栏 + 抽屉
import { ref, computed, watch, onMounted, onBeforeUnmount, nextTick } from 'vue'
import {
  state,
  loadTreasureMap,
  openTreasure,
  startQuest,
  discoverCustomQuest,
  treasureList,
  routeTreasures,
  treasureStats,
  isTreasureFound,
  treasureFoundInfo,
  isChildMode,
  toast
} from '../store/home.js'
import { SCENE_SHORTCUTS } from '../data/treasure-fallback.js'
import {
  buildJournalText,
  renderJournalCanvas,
  downloadDataUrl,
  copyText
} from '../lib/treasure-share.js'
import { useEscape } from '../lib/useEscape.js'
import {
  recommendTreasure,
  personaMascotVoice
} from '../lib/memory-treasure.js'
import StampArt from './StampArt.vue'
import Mascot3DRunner from './Mascot3DRunner.vue'

const queryInput = ref('')
const mobileBuryOpen = ref(false)
const journalOpen = ref(false)
useEscape(() => { journalOpen.value = false }, { enabled: () => journalOpen.value })
const journalBusy = ref(false)
const journalTitle = ref('')
const journalDraft = ref('')
const journalImg = ref('')

// 多邻国经典 S 形水平偏移序列（单位 px，4 站 + 终点宝箱柔和摆动）
const NODE_OFFSETS = [0, -54, -74, -26, 42, 70, 34, -28]

// 每个单元配一套温润耐看的 3D 顶色 + 深色厚底边（不刺眼、契合纸墨色调）
const UNIT_THEMES = {
  'city-engineering': { bg: '#0f5fd6', lip: '#0b4bb0', soft: '#edf3fb', quote: '下楼走三分钟，就能解开街头工程秘密！' },
  'old-eaves':        { bg: '#4d7fc3', lip: '#315a91', soft: '#eef5fd', quote: '抬头看看亭台屋檐，古人的巧思都在头顶～' },
  'plant-mechanisms': { bg: '#4678bc', lip: '#2d5489', soft: '#edf4fc', quote: '公园草木里藏着好多会变形的小机关！' },
  'micro-nature':     { bg: '#527fb9', lip: '#365d8f', soft: '#eff5fb', quote: '放慢脚步蹲下来，草丛树干全是小惊喜～' },
  custom:             { bg: '#1772f6', lip: '#0b4bb0', soft: '#edf3fb', quote: '这些是你亲手从知乎挖出来的专属宝藏！' }
}

const stats = computed(() => treasureStats())
const routeTotal = computed(() => state.treasureRoutes.length + (state.treasureCustom.length ? 1 : 0))
const progressPct = computed(() => (stats.value.total ? Math.round((stats.value.found / stats.value.total) * 100) : 0))

const memoryRec = computed(() =>
  recommendTreasure(treasureList(), state.treasureProgress, state.memory, state.atlas)
)
const personaSummary = computed(() => {
  const mem = state.memory || {}
  const p = mem.persona || {}
  const profile = mem.interest_profile || p || {}
  return {
    title: p.title || '成长中的看山',
    note: p.trait_note || '理性知识与温暖故事均衡搭配，会用轻松适中的节奏引导你观察。',
    scienceRatio: typeof p.science_ratio === 'number' ? p.science_ratio : 50,
    totalTurns: Number(p.total_turns) || 0,
    treasuresFound: Math.max(Number(p.treasures_found) || 0, stats.value.found),
    topInterest: profile.top_interest || '',
    hasMemory: Boolean(
      (mem.long_term && mem.long_term.length)
      || (mem.treasure_history && mem.treasure_history.length)
      || Number(p.total_turns) > 0
    )
  }
})

function isRecommended(item) {
  return !!item?.id && memoryRec.value?.item?.id === item.id
}

// 顶部单元筛选条已下线（改成横幅左右箭头切换单元），routeTabs 不再需要

const units = computed(() => {
  // 顶部筛选条已下线，改成横幅左右箭头切换单元；这里固定取全部单元，
  // state.treasureFilter 仍可能被侧栏写入，但不再影响路径渲染。
  const filter = 'all'
  const list = []
  state.treasureRoutes.forEach((route, idx) => {
    if (filter !== 'all' && filter !== route.id) return
    const items = routeTreasures(route.id)
    if (!items.length) return
    const found = items.filter(isTreasureFound).length
    const theme = UNIT_THEMES[route.id] || UNIT_THEMES['city-engineering']
    list.push({
      id: route.id,
      unitNo: idx + 1,
      name: route.name,
      scene: route.scene,
      hint: route.hint,
      theme,
      items,
      found,
      total: items.length,
      done: items.length > 0 && found === items.length,
      mascotSide: idx % 2 === 0 ? 'right' : 'left'
    })
  })
  if ((filter === 'all' || filter === 'custom') && state.treasureCustom.length) {
    const items = state.treasureCustom
    const found = items.filter(isTreasureFound).length
    list.push({
      id: 'custom',
      unitNo: state.treasureRoutes.length + 1,
      name: '我从知乎新挖的宝藏',
      scene: '自定义户外任务 · 含待发现点',
      hint: '把知乎好帖或身边好奇变成专属寻宝关卡',
      theme: UNIT_THEMES.custom,
      items,
      found,
      total: items.length,
      done: items.length > 0 && found === items.length,
      mascotSide: 'right'
    })
  }
  return list
})

// 全场唯一的视觉主焦点：优先当前已领的任务；其次看山基于记忆/性格推荐的下一站；最后落到第一个未点亮宝藏
const spotlightId = computed(() => {
  if (state.activeQuest?.id) return state.activeQuest.id
  const recId = memoryRec.value?.item?.id
  if (recId && units.value.some(u => u.items.some(i => i.id === recId && !isTreasureFound(i)))) {
    return recId
  }
  for (const unit of units.value) {
    const first = unit.items.find(item => !isTreasureFound(item))
    if (first) return first.id
  }
  return ''
})

// 「当前单元」：已领任务所在单元；没有任务时取第一个未点亮宝藏所在单元；全部点亮则回落到第一个单元
const currentUnitId = computed(() => {
  const list = units.value
  if (state.activeQuest?.id) {
    const withQuest = list.find(u => u.items.some(i => i.id === state.activeQuest.id))
    if (withQuest) return withQuest.id
  }
  const withPending = list.find(u => u.items.some(i => !isTreasureFound(i)))
  if (withPending) return withPending.id
  return list[0]?.id || ''
})

const childMode = computed(() => isChildMode())

// 家长态用横幅左右箭头在单元之间切换；儿童态不显示箭头，恒定停在「当前单元」。
const pickedUnitId = ref('')
const unitIdx = computed(() => {
  const list = units.value
  if (!list.length) return -1
  if (!childMode.value && pickedUnitId.value) {
    const i = list.findIndex(u => u.id === pickedUnitId.value)
    if (i >= 0) return i
  }
  const j = list.findIndex(u => u.id === currentUnitId.value)
  return j >= 0 ? j : 0
})

// 一次只渲染一个单元；uIdx 是它在完整单元序列里的序号，保证 S 形偏移与看山/吉祥物分配和原来一致
const visibleUnits = computed(() => {
  const list = units.value
  const u = list[unitIdx.value]
  return u ? [{ ...u, uIdx: unitIdx.value }] : []
})

const canPrevUnit = computed(() => !childMode.value && unitIdx.value > 0)
const canNextUnit = computed(() => !childMode.value && unitIdx.value >= 0 && unitIdx.value < units.value.length - 1)

function goUnit(delta) {
  if (childMode.value) return
  const list = units.value
  const next = unitIdx.value + delta
  if (next < 0 || next >= list.length) return
  pickedUnitId.value = list[next].id
}

// 侧栏新挖到的自定义宝藏：自动把镜头切到「我从知乎新挖的宝藏」单元
watch(() => state.treasureCustom.length, (now, before) => {
  if (now > (before || 0) && !childMode.value) pickedUnitId.value = 'custom'
})

// 当前单元内的焦点节点：全局焦点不在本单元时，退回到本单元第一个未点亮的宝藏
const unitFocusId = computed(() => {
  const unit = visibleUnits.value[0]
  if (!unit) return ''
  const s = spotlightId.value
  if (s && unit.items.some(i => i.id === s)) return s
  const pending = unit.items.find(i => !isTreasureFound(i))
  return pending ? pending.id : ''
})

function nodeOffset(idx, unitIdx) {
  const base = NODE_OFFSETS[idx % NODE_OFFSETS.length]
  return unitIdx % 2 === 0 ? base : -base
}

// 两个节点之间的弯路：从上一个节点底边中点弯到当前节点顶边中点。
// delta = 上一个节点相对当前节点的水平偏移（px）；宽度与左偏移交给 CSS 按 --f 缩放（手机端 0.55），
// SVG 里只画归一化的 S 形，描边用 non-scaling-stroke 保持粗细。
function connectorStyleFor(delta) {
  return {
    '--w': Math.abs(delta) + 24 + 'px',
    '--x0': Math.min(0, delta) - 12 + 'px'
  }
}

function connectorPathFor(delta) {
  const prev = delta > 0 ? 100 : delta < 0 ? 0 : 50
  const cur = delta > 0 ? 0 : delta < 0 ? 100 : 50
  return `M ${prev} 0 C ${prev} 50, ${cur} 50, ${cur} 100`
}

function nodeState(item) {
  if (isTreasureFound(item)) return 'done'
  if (state.activeQuest?.id === item.id) return 'quest'
  if (item.bounty) return 'bounty'
  if (unitFocusId.value === item.id) return 'current'
  return 'ready'
}

function isSpotlight(item) {
  return unitFocusId.value === item.id
}

// 浮层卡片落位（第六轮）：桌面 ≥1120 按实测可用空间决定贴节点右侧还是左侧，
// 并把宽度收进「视口 - 16」以内；卡片左/右缘贴的是节点盒外缘（节点盒 = 石头 + 铭牌），
// 所以永远不会压住焦点节点铭牌。窄屏由 CSS 统一改成贴节点下方，不需要测量。
const popEl = ref(null)
const popSide = ref('right')
const popWidth = ref('')
let popTimer = 0

// 用函数 ref 接元素：浮层在 v-for 里渲染，字符串 ref 在 v-for 中会被收成数组
function setPopEl(el) {
  popEl.value = el || null
  if (el) nextTick(measurePopover)
}

function measurePopover() {
  const el = popEl.value
  if (!el || typeof window === 'undefined') return
  const vw = document.documentElement.clientWidth || window.innerWidth || 0
  if (vw < 1120) { popSide.value = 'right'; popWidth.value = ''; return }
  const node = el.parentElement
  if (!node) return
  const nr = node.getBoundingClientRect()
  const cap = node.querySelector('.tmd-node-caption')
  const cr = cap ? cap.getBoundingClientRect() : nr
  const GAP = 12      // 卡片与节点盒外缘的间距
  const EDGE = 16     // 卡片与视口边的最小留白
  const MAXW = 300
  const MINW = 220    // 再窄就换到另一侧
  const roomRight = vw - EDGE - (Math.max(nr.right, cr.right) + GAP)
  const roomLeft = Math.min(nr.left, cr.left) - GAP - EDGE
  if (roomRight >= MINW) {
    popSide.value = 'right'
    popWidth.value = Math.min(MAXW, Math.floor(roomRight)) + 'px'
  } else if (roomLeft >= MINW) {
    popSide.value = 'left'
    popWidth.value = Math.min(MAXW, Math.floor(roomLeft)) + 'px'
  } else {
    // 两侧都不够宽：取更宽的一侧，宽度夹在 160–300 之间（≥1120 且左侧有侧栏时实际走不到这里）
    popSide.value = roomRight >= roomLeft ? 'right' : 'left'
    popWidth.value = Math.max(160, Math.min(MAXW, Math.floor(Math.max(roomRight, roomLeft)))) + 'px'
  }
}

function scheduleMeasure() {
  nextTick(measurePopover)
  clearTimeout(popTimer)
  popTimer = setTimeout(measurePopover, 350)   // 字体/图片落位后再量一次
}

function onPopoverResize() { measurePopover() }

onMounted(() => {
  scheduleMeasure()
  window.addEventListener('resize', onPopoverResize)
})
onBeforeUnmount(() => {
  clearTimeout(popTimer)
  window.removeEventListener('resize', onPopoverResize)
})
watch(
  [unitFocusId, pickedUnitId, childMode, () => visibleUnits.value.length],
  () => { scheduleMeasure() }
)

function thumbOf(item) {
  return treasureFoundInfo(item)?.thumb || ''
}

function mascotQuoteFor(unit) {
  const lead = unit.items.find(i => isSpotlight(i) && i.zhihu_ready)
    || unit.items.find(i => !isTreasureFound(i) && i.zhihu_ready)
    || unit.items.find(i => i.zhihu_ready)
    || unit.items[0]
  return personaMascotVoice(unit, state.memory?.persona || {}, lead, memoryRec.value)
}

const hotTopics = computed(() => (Array.isArray(state.topics) ? state.topics.slice(0, 3) : []))

async function pickHotTopic(topic) {
  if (!topic?.title || state.treasureDiscoverBusy) return
  const isPostUrl = /^https:\/\/([a-z0-9-]+\.)*zhihu\.com\/(?:question\/\d+|answer\/\d+|p\/\d+)/i.test(topic.url || '')
  const input = isPostUrl ? `${topic.title} ${topic.url}` : topic.title
  const res = await discoverCustomQuest(input, '')
  if (res?.item) {
    mobileBuryOpen.value = false
    if (state.treasureFilter !== 'all' && state.treasureFilter !== 'custom') {
      state.treasureFilter = 'custom'
    }
  }
}

async function submitDiscover(scene = '') {
  const q = scene ? '' : queryInput.value.trim()
  const chosenScene = scene || ''
  if (!q && !chosenScene) {
    toast('输入一个户外事物、粘贴知乎链接，或点快捷场景试试～')
    return
  }
  const res = await discoverCustomQuest(q || chosenScene, chosenScene)
  if (res?.item) {
    queryInput.value = ''
    mobileBuryOpen.value = false
    if (state.treasureFilter !== 'all' && state.treasureFilter !== 'custom') {
      state.treasureFilter = 'custom'
    }
  }
}

async function openJournal(title, rawItems) {
  const lit = rawItems
    .filter(isTreasureFound)
    .map(item => ({ item, progress: treasureFoundInfo(item) }))
  if (!lit.length) {
    toast('先出门点亮至少 1 处宝藏，就能打开寻宝手账宝箱啦～')
    return
  }
  journalTitle.value = title
  journalDraft.value = buildJournalText(title, lit)
  journalImg.value = ''
  journalOpen.value = true
  journalBusy.value = true
  try {
    journalImg.value = await renderJournalCanvas(title, lit)
  } catch {
    toast('手账图片合成失败，仍可复制知乎分享文案。')
  } finally {
    journalBusy.value = false
  }
}

function openAllJournal() {
  openJournal('知乎藏宝图 · 户外探索手账', treasureList())
}

async function copyJournalDraft() {
  const ok = await copyText(journalDraft.value)
  toast(ok ? '已复制知乎分享文案 ✓' : '请手动全选文本框内容复制')
}

function downloadJournal() {
  if (!journalImg.value) return
  downloadDataUrl(journalImg.value, `pointatlas-寻宝手账-${Date.now()}.png`)
  toast('已开始下载寻宝手账长图 ✓')
}
</script>

<template>
  <section class="page" data-page="map" aria-labelledby="tmap-title">
    <div class="page-art" aria-hidden="true"></div>

    <div class="page-body tmd-shell">
      <!-- A. 战绩条已移到单元横幅下方（顺序：单元横幅 → 战绩条 → 看山气泡与路径） -->

      <!-- B. 移动端顶条 + 折叠「添加目标」抽屉 + 桌面端侧栏：全部由 TreasureSidePanel 渲染 -->
      <TreasureSidePanel
        :mobile-open="mobileBuryOpen"
        @toggle="mobileBuryOpen = !mobileBuryOpen"
        @close="mobileBuryOpen = false"
        @journal="openAllJournal"
      />

      <!-- C. 单元筛选条已下线：改成横幅左右箭头切换单元 -->

      <!-- D. 主体：一次只显示一个单元，路径居中；桌面端侧栏由 TreasureSidePanel 内部渲染 -->
      <div class="tmd-layout">
        <main class="tmd-main">
          <section
            v-for="unit in visibleUnits"
            :key="unit.id"
            class="tmd-unit"
            :style="{
              '--unit-bg': unit.theme.bg,
              '--unit-lip': unit.theme.lip,
              '--unit-soft': unit.theme.soft
            }"
          >
            <!-- 横幅 + 左右切换箭头（箭头放在横幅左右两侧；儿童态不渲染） -->
            <div class="tmd-switch">
              <button
                v-if="!childMode"
                type="button"
                class="tmd-arrow is-prev"
                :disabled="!canPrevUnit"
                aria-label="上一个单元"
                @click="goUnit(-1)"
              >
                <span class="tmd-arrow-ico"><DuoIcon name="chevron-left" /></span>
              </button>

              <!-- 多邻国式彩色单元横幅：大圆角色块 + 白色小标签 + 大标题 + 右侧图标按钮（带竖分隔线） -->
              <header class="tmd-banner">
                <div class="tmd-banner-copy">
                  <span class="tmd-banner-kicker">第 {{ unit.unitNo }} 单元 · {{ unit.found ? `${unit.found}/${unit.total} 已点亮` : '等你点亮第一站' }}</span>
                  <h3 class="tmd-banner-title">{{ unit.name }}</h3>
                  <p class="tmd-banner-sub">{{ unit.scene }}</p>
                </div>
                <button type="button" class="tmd-banner-btn" aria-label="路线手账" title="路线手账" @click="openJournal(unit.name, unit.items)">
                  <DuoIcon name="list" />
                  <span>路线手账</span>
                </button>
              </header>

              <button
                v-if="!childMode"
                type="button"
                class="tmd-arrow is-next"
                :disabled="!canNextUnit"
                aria-label="下一个单元"
                @click="goUnit(1)"
              >
                <span class="tmd-arrow-ico"><DuoIcon name="chevron-right" /></span>
              </button>
            </div>

            <!-- 战绩条：放在单元横幅下面、看山气泡与路径上面（多邻国式图标 + 粗体数字，无底色卡片） -->
            <header v-if="stats.found" class="tmd-stats" aria-label="探索进度">
              <div class="tmd-stat" data-tone="gold">
                <span class="tmd-stat-ico"><DuoIcon name="star" /></span>
                <b>{{ stats.found }}/{{ stats.total }}</b>
              </div>
              <div class="tmd-stat" data-tone="blue">
                <span class="tmd-stat-ico"><DuoIcon name="gem" /></span>
                <b>{{ stats.zhihuCount }}</b>
              </div>
              <div class="tmd-stat" data-tone="green">
                <span class="tmd-stat-ico"><DuoIcon name="trophy" /></span>
                <b>{{ stats.routesDone }}/{{ routeTotal }}</b>
              </div>
              <div class="tmd-stat" data-tone="violet">
                <span class="tmd-stat-ico"><DuoIcon name="book" /></span>
                <b>{{ progressPct }}%</b>
              </div>
            </header>
            <p v-else class="tmd-start-tip">点一下亮着的关卡，领任务去拍照。</p>

            <div class="tmd-path">
              <!-- 路径上只保留看山短气泡；展开的推荐内容已整块移到左侧侧栏（TreasureSidePanel） -->
              <aside class="tmd-guide" aria-label="看山记得你">
                <div class="tmd-guide-row">
                  <Mascot3DRunner class="tmd-guide-img" />
                  <div class="tmd-guide-bubble">
                    <div class="tmd-guide-kicker">
                      <b>看山记得你</b>
                      <span class="tmd-persona-pill">{{ personaSummary.title }}</span>
                    </div>
                    <p>{{ mascotQuoteFor(unit) }}</p>
                  </div>
                </div>
              </aside>

              <ol class="tmd-nodes">
                <li
                  v-for="(item, idx) in unit.items"
                  :key="item.id"
                  class="tmd-node-row"
                  :style="{ '--dx': nodeOffset(idx, unit.uIdx) + 'px' }"
                >
                  <div class="tmd-node" :data-state="nodeState(item)" :data-focus="isSpotlight(item)">
                    <!-- 当前焦点节点的浮层卡片：桌面贴节点盒外缘（右侧放不下翻左侧，宽度由 JS 收进视口内），
                         窄屏由 CSS 统一改成贴节点下方；任何情况下都不压看山气泡、战绩条与本节点铭牌 -->
                    <div
                      v-if="isSpotlight(item)"
                      :ref="setPopEl"
                      class="tmd-popover"
                      :data-side="popSide"
                      :style="popWidth ? { '--pop-w': popWidth } : undefined"
                    >
                      <h4 class="tmd-popover-title">{{ item.zhihu_ready ? item.zhihu_title : item.target }}</h4>
                      <p class="tmd-popover-sub">
                        找「{{ item.target }}」<template v-if="item.zhihu_author"> · @{{ item.zhihu_author }}</template>
                      </p>
                      <div class="tmd-popover-actions">
                        <button type="button" class="tmd-btn is-white" @click="openTreasure(item)">看线索</button>
                        <button type="button" class="tmd-btn is-gold" @click="startQuest(item)">
                          {{ state.activeQuest?.id === item.id ? '去拍照' : '领任务出发' }}
                        </button>
                      </div>
                      <span class="tmd-popover-arrow" aria-hidden="true"></span>
                    </div>

                    <!-- 3D 圆钮踏脚石 -->
                    <button
                      type="button"
                      class="tmd-stone"
                      :data-state="nodeState(item)"
                      :aria-label="`${item.target}，${isTreasureFound(item) ? '已点亮' : '点击查看知乎寻宝线索'}`"
                      @click="openTreasure(item)"
                    >
                      <span class="tmd-stone-face">
                        <span class="tmd-stone-art">
                          <StampArt :label="item.target" :planet="item.planet || ''" :thumb="thumbOf(item)" />
                        </span>
                        <span v-if="isTreasureFound(item)" class="tmd-stone-badge" data-kind="check">
                          <DuoIcon name="check" />
                        </span>
                        <span v-else-if="item.bounty" class="tmd-stone-badge" data-kind="question">
                          <DuoIcon name="question" />
                        </span>
                      </span>
                    </button>

                    <!-- 节点下方铭牌：知乎问题做主角 -->
                    <button
                      type="button"
                      class="tmd-node-caption"
                      :data-zhihu="!!item.zhihu_ready"
                      @click="openTreasure(item)"
                    >
                      <template v-if="item.zhihu_ready">
                        <span class="tmd-node-q">
                          <i class="tmd-zh-tag">知</i>
                          <strong>{{ item.zhihu_title }}</strong>
                        </span>
                        <small class="tmd-node-meta">
                          <span v-if="isRecommended(item)" class="tmd-meta-rec">★ 看山记得你</span>
                          <span v-if="item.zhihu_author" class="tmd-meta-author">@{{ item.zhihu_author }}</span>
                          <span class="tmd-meta-target">找「{{ item.target }}」</span>
                        </small>
                      </template>
                      <template v-else-if="item.bounty">
                        <span class="tmd-node-q">
                          <i class="tmd-zh-tag is-bounty">?</i>
                          <strong>{{ item.target }} · 待发现</strong>
                        </span>
                        <small class="tmd-node-meta is-bounty">知乎还没有适合小朋友的科普 · 等答主来答</small>
                      </template>
                      <template v-else>
                        <span class="tmd-node-q">
                          <strong>{{ item.target }}</strong>
                        </span>
                        <small class="tmd-node-meta">{{ item.where_to_find }}</small>
                      </template>
                    </button>

                    <!-- 三颗星（仅已点亮节点渲染） -->
                    <div v-if="isTreasureFound(item)" class="tmd-stars" data-filled="3" aria-hidden="true">
                      <i></i><i></i><i></i>
                    </div>
                  </div>
                </li>

                <!-- 单元终点宝箱 -->
                <li class="tmd-node-row is-chest">
                  <button
                    type="button"
                    class="tmd-chest"
                    :data-done="unit.done"
                    :data-has="unit.found > 0"
                    @click="openJournal(unit.name, unit.items)"
                  >
                    <span class="tmd-chest-face"><DuoIcon name="chest" /></span>
                    <span class="tmd-chest-label">
                      <template v-if="unit.done">通关宝箱 · 领寻宝手账！</template>
                      <template v-else-if="unit.found > 0">手账宝箱（{{ unit.found }}/{{ unit.total }} · 可预览）</template>
                      <template v-else>集齐 {{ unit.total }} 处解锁手账宝箱</template>
                    </span>
                  </button>
                </li>
              </ol>
            </div>
          </section>
        </main>
      </div>
    </div>

    <!-- 路线通关 / 全部寻宝手账长图弹窗（原样保留） -->
    <Transition name="sheet">
      <div v-if="journalOpen" class="overlay" @click.self="journalOpen = false">
        <div class="h-sheet tmap-journal-sheet" role="dialog" aria-modal="true" aria-labelledby="journal-title">
          <div class="h-sheet-head">
            <h2 id="journal-title">{{ journalTitle }}</h2>
            <button type="button" class="x" aria-label="关闭" @click="journalOpen = false">×</button>
          </div>
          <div class="h-sheet-body">
            <p class="muted">本地合成无隐私手绘战报，致谢真实知乎答主，家长确认后再分享回知乎社区。</p>
            <div class="tmap-poster-box">
              <p v-if="journalBusy" class="muted">正在绘制手账长图…</p>
              <img v-else-if="journalImg" :src="journalImg" alt="知乎寻宝手账长图预览" class="tmap-poster-img" />
            </div>
            <section class="panel" data-parent-only>
              <p class="panel-label">知乎分享文案（可编辑）</p>
              <textarea v-model="journalDraft" class="tmap-textarea" rows="4" aria-label="知乎寻宝手账文案"></textarea>
            </section>
          </div>
          <div class="h-sheet-foot tmap-sheet-actions">
            <button type="button" class="h-pill" @click="copyJournalDraft">复制文案</button>
            <button type="button" class="h-pill" :disabled="!journalImg" @click="downloadJournal">下载手账图</button>
            <a
              class="cta tmap-link-cta"
              data-parent-only
              href="https://www.zhihu.com/"
              target="_blank"
              rel="noopener noreferrer"
            >
              去知乎分享 ↗
            </a>
          </div>
        </div>
      </div>
    </Transition>
  </section>
</template>
