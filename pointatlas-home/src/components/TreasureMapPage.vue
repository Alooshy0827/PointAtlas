<script setup>
import '../styles/treasure-duo.css'
import DuoIcon from './DuoIcon.vue'
import TreasureSidePanel from './TreasureSidePanel.vue'
import TreasureTrailArt from './TreasureTrailArt.vue'
import TreasureStamp from './TreasureStamp.vue'
import { ref, computed, watch, onMounted, onBeforeUnmount, nextTick } from 'vue'
import {
  state,
  openTreasure,
  startQuest,
  treasureList,
  routeTreasures,
  treasureStats,
  isTreasureFound,
  treasureFoundInfo,
  isChildMode,
  toast
} from '../store/home.js'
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
import Mascot3DRunner from './Mascot3DRunner.vue'

const mobileBuryOpen = ref(false)
const trailScrolled = ref(false)
useEscape(() => { mobileBuryOpen.value = false }, { enabled: () => mobileBuryOpen.value && !state.overlayShown && !state.settings })
const journalOpen = ref(false)
useEscape(() => { journalOpen.value = false }, { enabled: () => journalOpen.value })
const journalBusy = ref(false)
const journalTitle = ref('')
const journalDraft = ref('')
const journalImg = ref('')

// 每个坐标都是当前路线宽度的百分比。图章与下一个弯道共用这个坐标，末段落在宝箱上。
const STOPS = [22, 73, 28, 78]
const SCENES = {
  'city-engineering': ['town', 'bus', 'bridge', 'park'],
  'old-eaves': ['pavilion', 'bridge', 'lantern', 'pavilion'],
  'plant-mechanisms': ['pond', 'park', 'grove', 'pond'],
  'micro-nature': ['grove', 'pond', 'park', 'grove'],
  custom: ['park', 'town', 'pond', 'bridge']
}

function stopX(index, unit) {
  if (index === unit.items.length) return 50
  const x = STOPS[index % STOPS.length]
  return unit.uIdx % 2 ? 100 - x : x
}

function roadPath(index, unit) {
  const start = stopX(index, unit)
  const end = stopX(index + 1, unit)
  const bend = (end > start ? 1 : -1) * (end === 50 ? 11 : 4)
  // 绕开当前卡片下缘或下一张卡片上缘，避免横向的虚线被按钮盖住。
  const [a, b] = isSpotlight(unit.items[index]) ? [94, 45]
    : unit.items[index + 1]?.id === unitFocusId.value ? [60, 8] : [81, 19]
  return `M ${start} 0 C ${start - bend} ${a}, ${end + bend} ${b}, ${end} 100`
}

// 每个单元配一套温润耐看的 3D 顶色 + 深色厚底边（不刺眼、契合纸墨色调）
const UNIT_THEMES = {
  'city-engineering': { bg: '#0f5fd6', lip: '#0b4bb0', soft: '#edf3fb', quote: '下楼走三分钟，就能解开街头工程秘密！' },
  'old-eaves':        { bg: '#4d7fc3', lip: '#315a91', soft: '#eef5fd', quote: '抬头看看亭台屋檐，古人的巧思都在头顶～' },
  'plant-mechanisms': { bg: '#4678bc', lip: '#2d5489', soft: '#edf4fc', quote: '公园草木里藏着好多会变形的小机关！' },
  'micro-nature':     { bg: '#527fb9', lip: '#365d8f', soft: '#eff5fb', quote: '放慢脚步蹲下来，草丛树干全是小惊喜～' },
  custom:             { bg: '#1772f6', lip: '#0b4bb0', soft: '#edf3fb', quote: '这些是你亲手从知乎挖出来的专属宝藏！' }
}

const stats = computed(() => treasureStats())
const memoryRec = computed(() =>
  recommendTreasure(treasureList(), state.treasureProgress, state.memory, state.atlas)
)
function isRecommended(item) {
  return !!item?.id && memoryRec.value?.item?.id === item.id
}

const units = computed(() => {
  const list = []
  state.treasureRoutes.forEach((route, idx) => {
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
    })
  })
  if (state.treasureCustom.length) {
    const items = state.treasureCustom
    const found = items.filter(isTreasureFound).length
    list.push({
      id: 'custom',
      unitNo: state.treasureRoutes.length + 1,
      name: '我的自选路线',
      scene: '自定义户外任务 · 含待发现点',
      hint: '把知乎好帖或身边好奇变成专属寻宝关卡',
      theme: UNIT_THEMES.custom,
      items,
      found,
      total: items.length,
      done: items.length > 0 && found === items.length,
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

watch(() => visibleUnits.value[0]?.id, () => { trailScrolled.value = false })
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

// 行动卡只用本行另一侧的空间，按路径宽度测量，不能越过左侧面板或右侧边界。
const popEl = ref(null)
const popSide = ref('right')
const popWidth = ref('')
let observer

function measurePopover() {
  const node = popEl.value?.closest('.tmd-node')
  const row = node?.closest('.tmd-node-row')
  if (!row) return
  const box = node.getBoundingClientRect()
  const track = row.getBoundingClientRect()
  const left = box.left - track.left
  const right = track.right - box.right
  popSide.value = right >= left ? 'right' : 'left'
  popWidth.value = Math.max(0, Math.min(282, Math.floor(Math.max(left, right) - 18))) + 'px'
}

function setPopEl(el) {
  if (el === popEl.value) return
  observer?.disconnect()
  popEl.value = el
  if (!el) return
  const row = el.closest('.tmd-node-row')
  if (row && typeof ResizeObserver === 'function') {
    observer = new ResizeObserver(measurePopover)
    observer.observe(row)
  }
  nextTick(measurePopover)
}

onMounted(() => window.addEventListener('resize', measurePopover))
onBeforeUnmount(() => {
  observer?.disconnect()
  window.removeEventListener('resize', measurePopover)
})

function thumbOf(item) {
  return treasureFoundInfo(item)?.thumb || ''
}

function mascotQuoteFor(unit) {
  const lead = unit.items.find(isSpotlight) || unit.items[0]
  if (!unit.done && lead?.spot_tip) return lead.spot_tip
  return personaMascotVoice(unit, state.memory?.persona || {}, lead)
}

async function openJournal(title, rawItems) {
  const lit = rawItems
    .filter(isTreasureFound)
    .map(item => ({ item, progress: treasureFoundInfo(item) }))
  if (!lit.length) {
    toast('先在照片里点亮一处宝藏，就能打开寻宝手账啦～')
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
  openJournal('知乎藏宝图 · 照片探索手账', treasureList())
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
  <section class="page" data-page="map" aria-label="知乎藏宝图">
    <div class="page-art" aria-hidden="true"></div>

    <div class="page-body tmd-shell">
      <TreasureSidePanel
        :mobile-open="mobileBuryOpen"
        :focus-id="unitFocusId"
        @toggle="mobileBuryOpen = !mobileBuryOpen"
        @close="mobileBuryOpen = false"
        @journal="openAllJournal"
      />

      <div class="tmd-layout" @pointerdown="mobileBuryOpen = false" @focusin="mobileBuryOpen = false">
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
            <div class="tmd-unit-head">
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

                <header class="tmd-banner">
                  <div class="tmd-banner-copy">
                    <span class="tmd-banner-kicker">第 {{ unit.unitNo }} 单元 · {{ unit.done ? '已集齐' : '照片探索' }}</span>
                    <h3 class="tmd-banner-title">{{ unit.name }}</h3>
                    <p class="tmd-banner-sub">{{ unit.scene }}</p>
                  </div>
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

              <header class="tmd-stats" aria-label="本单元收集进度">
                <b>本单元收集</b>
                <span class="tmd-steps" aria-hidden="true">
                  <i v-for="item in unit.items" :key="item.id" :class="{ 'is-lit': isTreasureFound(item) }"></i>
                </span>
                <strong aria-live="polite">{{ unit.found }} / {{ unit.total }}</strong>
                <span class="tmd-all-count">全部 {{ stats.found }} / {{ stats.total }}</span>
              </header>
            </div>

            <div class="tmd-path" tabindex="0" role="region" :aria-label="unit.name + '任务路线'"
              @scroll.passive="trailScrolled = $event.currentTarget.scrollTop > 4">
              <aside class="tmd-guide" :data-scrolled="trailScrolled" aria-label="看山提示">
                <div class="tmd-guide-row">
                  <!-- 看山在 body 的独立图层上，滚动路线时避免它越过吸顶栏。 -->
                  <Mascot3DRunner class="tmd-guide-img"
                    :hide-selectors="['.tmd-mobile-bar [aria-expanded=true]', '.tmd-guide[data-scrolled=true]']" />
                  <div class="tmd-guide-bubble">
                    <div class="tmd-guide-kicker">
                      <b>{{ unit.done ? '看山说' : '看山提示' }}</b>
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
                  :style="{ '--stop': stopX(idx, unit) + '%' }"
                >
                  <svg class="tmd-road" aria-hidden="true" width="100%" height="120" fill="none"
                    viewBox="0 0 100 100" preserveAspectRatio="none"
                    :class="{ 'is-lit': isTreasureFound(item) }">
                    <path :d="roadPath(idx, unit)" class="tmd-road-bed" fill="none" stroke="#f8e4b8"
                      stroke-width="18" vector-effect="non-scaling-stroke" />
                    <path :d="roadPath(idx, unit)" class="tmd-road-dash" fill="none" stroke="#ad783d"
                      stroke-width="4" stroke-dasharray="9 11" vector-effect="non-scaling-stroke" />
                  </svg>
                  <TreasureTrailArt v-if="!isSpotlight(item)" class="tmd-landmark"
                    :kind="(SCENES[unit.id] || SCENES.custom)[idx % 4]" />

                  <div class="tmd-node" :data-state="nodeState(item)" :data-focus="isSpotlight(item)">
                    <div
                      v-if="isSpotlight(item)"
                      :ref="setPopEl"
                      class="tmd-popover"
                      :data-side="popSide"
                      :style="popWidth ? { '--pop-w': popWidth } : undefined"
                    >
                      <h4 class="tmd-popover-title">{{ state.activeQuest?.id === item.id ? '正在找' : isRecommended(item) ? '看山推荐' : '下一站' }} · {{ item.target }}</h4>
                      <p class="tmd-popover-sub">{{ item.zhihu_ready ? item.zhihu_title : item.where_to_find || '拍照或选图，点中目标' }}</p>
                      <div class="tmd-popover-actions">
                        <button type="button" class="tmd-btn is-white" @click="openTreasure(item)">看线索</button>
                        <button type="button" class="tmd-btn is-gold" @click="startQuest(item)">
                          {{ state.activeQuest?.id === item.id ? '去找找' : '领任务出发' }}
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
                        <span class="tmd-stop-number" aria-hidden="true">{{ idx + 1 }}</span>
                        <span class="tmd-stone-art">
                          <TreasureStamp :item="item" :thumb="thumbOf(item)" />
                        </span>
                        <span v-if="isTreasureFound(item)" class="tmd-stone-badge" data-kind="check">
                          <DuoIcon name="check" />
                        </span>
                        <span v-else-if="item.bounty" class="tmd-stone-badge" data-kind="question">
                          <DuoIcon name="question" />
                        </span>
                      </span>
                    </button>

                    <button type="button" class="tmd-node-caption" @click="openTreasure(item)"
                      :title="item.zhihu_ready ? item.zhihu_title : item.where_to_find || item.target">
                      <strong>{{ item.target }}</strong>
                      <span v-if="item.bounty && !isTreasureFound(item)" class="tmd-bounty-note">待发现</span>
                    </button>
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
                    <TreasureTrailArt kind="chest" class="tmd-finish" />
                    <span class="tmd-chest-label">
                      <template v-if="unit.done">集齐啦，领取寻宝手账</template>
                      <template v-else-if="unit.found > 0">预览手账 · 已收集 {{ unit.found }}/{{ unit.total }}</template>
                      <template v-else>点亮一站，打开手账宝箱</template>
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
            <p class="muted">手账在本机生成，可能含照片局部。请家长检查图片和文字后再决定是否分享。</p>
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
