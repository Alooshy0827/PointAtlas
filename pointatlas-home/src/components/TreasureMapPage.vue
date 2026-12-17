<script setup>
import '../styles/treasure-duo.css'
import DuoIcon from './DuoIcon.vue'
import TreasureSidePanel from './TreasureSidePanel.vue'
import TreasureTrailArt from './TreasureTrailArt.vue'
import TreasureStamp from './TreasureStamp.vue'
import { ref, computed, watch } from 'vue'
import {
  state,
  openTreasure,
  startQuest,
  treasureList,
  routeTreasures,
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
useEscape(() => { mobileBuryOpen.value = false }, { enabled: () => mobileBuryOpen.value && !state.overlayShown && !state.settings })
const journalOpen = ref(false)
useEscape(() => { journalOpen.value = false }, { enabled: () => journalOpen.value })
const journalBusy = ref(false)
const journalTitle = ref('')
const journalDraft = ref('')
const journalImg = ref('')

// 每个坐标都是当前路线宽度的百分比。图章与下一个弯道共用这个坐标，末段落在宝箱上。
const STOPS = [24, 71, 29, 76]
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
  const bend = (end > start ? 1 : -1) * 3
  return `M ${start} 0 C ${start - bend} 72, ${end + bend} 28, ${end} 100`
}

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
    list.push({
      id: route.id,
      unitNo: idx + 1,
      name: route.name,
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
  if (s && unit.items.some(i => i.id === s && !isTreasureFound(i))) return s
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

// 任务与当前单元一起切换，已集齐时改为查看本单元手账。
const activeUnit = computed(() => visibleUnits.value[0])
const focusItem = computed(() => activeUnit.value?.items.find(isSpotlight))
const guideLabel = computed(() => {
  if (activeUnit.value?.done) return '本单元已集齐'
  if (state.activeQuest && state.activeQuest.id === focusItem.value?.id) return '正在寻找'
  return isRecommended(focusItem.value) ? '看山推荐' : '下一站'
})

function thumbOf(item) {
  return treasureFoundInfo(item)?.thumb || ''
}

// 地图卡只问一个观察问题。完整位置和观察线索留在关卡详情。
const observationQuestions = new Map([
  ['圆形井盖', '站在人行道上看看，圆井盖的边缘藏着哪些花纹？'],
  ['盲道地砖', '盲道上的长条纹，到了路口会变成什么形状？'],
  ['反光道钉', '从人行道上看看，路边的小方块哪一面会反光？'],
  ['桥梁伸缩缝', '桥面上藏着一条金属拉链，你能找到它吗？'],
  ['屋脊兽', '屋顶的小兽排成一队，谁走在最前面？'],
  ['斗拱', '屋檐下哪几块木头像积木一样咬在一起？'],
  ['抱鼓石', '大门两侧的石鼓上，刻着什么花纹？'],
  ['日晷', '仔细看，晷针的影子落在哪条刻线上？'],
  ['银杏叶', '沿着叶柄往上看，叶脉在哪里分了叉？'],
  ['荷叶', '荷叶上的小水珠，像不像一颗颗玻璃弹珠？'],
  ['梧桐果球', '枝头毛茸茸的小球，是单独挂着还是连成串？'],
  ['树干苔藓', '绕着树干看一圈，哪一面长的苔藓最多？'],
  ['树皮皮孔', '树皮上的小点，是圆圆的还是像一条短线？'],
  ['蝉蜕', '蝉从哪里钻了出来？看看壳上有没有一道缝。'],
  ['蜘蛛网', '从网的中心往外看，你能数出几条直线？'],
  ['蜗牛壳', '从壳顶沿着螺旋线往外数，它绕了几圈？']
])

function mascotQuoteFor(unit) {
  const lead = focusItem.value || unit.items[0]
  if (!unit.done && unit.id !== 'custom' && observationQuestions.has(lead?.target)) {
    return observationQuestions.get(lead.target)
  }
  if (!unit.done && lead?.spot_tip) {
    const tip = String(lead.spot_tip).trim()
    return /[。！？.!?]$/.test(tip) ? tip : tip + '。'
  }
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
      <aside v-if="activeUnit" class="tmd-guide" aria-label="看山提示" @pointerdown="mobileBuryOpen = false">
        <div class="tmd-guide-bubble">
          <div class="tmd-guide-copy" aria-live="polite">
            <span class="tmd-guide-label">{{ guideLabel }}</span>
            <h2 :title="focusItem?.target">{{ activeUnit.done ? '寻宝成功！' : focusItem?.target }}</h2>
          </div>
          <Mascot3DRunner class="tmd-guide-img" :roam="false"
            :hide-selectors="['.tmd-mobile-bar [aria-expanded=true]']" />
        </div>
        <p class="tmd-guide-tip">{{ mascotQuoteFor(activeUnit) }}</p>
        <div v-if="focusItem && !activeUnit.done" class="tmd-guide-actions">
          <button type="button" class="tmd-btn is-white" @click="openTreasure(focusItem)">看线索</button>
          <button type="button" class="tmd-btn is-blue" @click="startQuest(focusItem)">
            {{ state.activeQuest?.id === focusItem.id ? '去找找' : '领任务出发' }}
          </button>
        </div>
        <button v-else-if="activeUnit.done" type="button" class="tmd-btn is-blue"
          @click="openJournal(activeUnit.name, activeUnit.items)">查看寻宝手账</button>
      </aside>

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
          >
            <div class="tmd-unit-head">
              <div class="tmd-switch">
                <header class="tmd-banner">
                  <span class="tmd-banner-kicker">第 {{ unit.unitNo }} 单元</span>
                  <h3 class="tmd-banner-title">{{ unit.name }}</h3>
                </header>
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
                <span class="tmd-steps" aria-hidden="true">
                  <i v-for="item in unit.items" :key="item.id" :class="{ 'is-lit': isTreasureFound(item) }"></i>
                </span>
                <strong aria-live="polite" :aria-label="'已收集 ' + unit.found + ' 站，共 ' + unit.total + ' 站'">{{ unit.found }} / {{ unit.total }}</strong>
              </header>
            </div>

            <div class="tmd-path" tabindex="0" role="region" :aria-label="unit.name + '任务路线'">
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
                  <TreasureTrailArt class="tmd-landmark" :sky="idx === 0"
                    :kind="(SCENES[unit.id] || SCENES.custom)[idx % 4]" />

                  <div class="tmd-node" :data-state="nodeState(item)" :data-focus="isSpotlight(item)">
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
                      <template v-else>点亮一站开启宝箱</template>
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
        <div class="h-sheet tmap-journal-sheet paper-sheet" role="dialog" aria-modal="true" aria-labelledby="journal-title">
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
