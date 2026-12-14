<script setup>
// 知乎藏宝图（多邻国路径交互风格 × 指间万象手绘纸感）：
// - 每个户外主题是一个彩色 3D 单元横幅 + 纵向 S 形蜿蜒圆按钮踏脚石路径
// - 刘看山直接站在路径内侧弯道旁陪伴加油，当前任务上方浮出跳动提示气泡
// - 每 4 站末端挂一枚里程碑「手账宝箱」，支持随时预览或通关合成知乎寻宝手账长图
// - 桌面端双栏（左路径、右固定探险侧栏），移动端自动折叠为紧凑顶栏 + 抽屉
import { ref, computed } from 'vue'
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
  toast
} from '../store/home.js'
import { EXPLORE_ASSET_BASE } from '../config.js'
import { SCENE_SHORTCUTS } from '../data/treasure-fallback.js'
import {
  buildJournalText,
  renderJournalCanvas,
  downloadDataUrl,
  copyText
} from '../lib/treasure-share.js'
import StampArt from './StampArt.vue'

const kanshanImgUrl = EXPLORE_ASSET_BASE + 'kanshan-line-front.png'
const queryInput = ref('')
const mobileBuryOpen = ref(false)
const journalOpen = ref(false)
const journalBusy = ref(false)
const journalTitle = ref('')
const journalDraft = ref('')
const journalImg = ref('')

// 多邻国经典 S 形水平偏移序列（单位 px，4 站 + 终点宝箱柔和摆动）
const NODE_OFFSETS = [0, -54, -74, -26, 42, 70, 34, -28]

// 每个单元配一套温润耐看的 3D 顶色 + 深色厚底边（不刺眼、契合纸墨色调）
const UNIT_THEMES = {
  'city-engineering': { bg: '#3b6cb0', lip: '#274b7f', soft: '#edf3fb', quote: '下楼走三分钟，就能解开街头工程秘密！' },
  'old-eaves':        { bg: '#c26946', lip: '#8f472b', soft: '#fdf2ec', quote: '抬头看看亭台屋檐，古人的巧思都在头顶～' },
  'plant-mechanisms': { bg: '#4f8f5b', lip: '#34663e', soft: '#eef7f0', quote: '公园草木里藏着好多会变形的小机关！' },
  'micro-nature':     { bg: '#7b874b', lip: '#566031', soft: '#f4f6ec', quote: '放慢脚步蹲下来，草丛树干全是小惊喜～' },
  custom:             { bg: '#b87a3d', lip: '#855423', soft: '#fbf4ea', quote: '这些是你亲手从知乎挖出来的专属宝藏！' }
}

const stats = computed(() => treasureStats())
const progressPct = computed(() => (stats.value.total ? Math.round((stats.value.found / stats.value.total) * 100) : 0))

const routeTabs = computed(() => {
  const base = [
    { id: 'all', name: '全部单元', count: stats.value.total },
    ...state.treasureRoutes.map(r => ({
      id: r.id,
      name: r.name,
      count: routeTreasures(r.id).length
    }))
  ]
  if (state.treasureCustom.length) {
    base.push({ id: 'custom', name: '我挖的宝藏', count: state.treasureCustom.length })
  }
  return base
})

const units = computed(() => {
  const filter = state.treasureFilter || 'all'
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
      scene: '自定义户外任务 · 含迷雾悬赏点',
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

// 全场唯一的视觉主焦点：优先当前已领的任务；没有已领任务时，落在第一个未点亮的宝藏点上
const spotlightId = computed(() => {
  if (state.activeQuest?.id) return state.activeQuest.id
  for (const unit of units.value) {
    const first = unit.items.find(item => !isTreasureFound(item))
    if (first) return first.id
  }
  return ''
})

function nodeOffset(idx, unitIdx) {
  const base = NODE_OFFSETS[idx % NODE_OFFSETS.length]
  return unitIdx % 2 === 0 ? base : -base
}

function nodeState(item) {
  if (isTreasureFound(item)) return 'done'
  if (state.activeQuest?.id === item.id) return 'quest'
  if (item.bounty) return 'bounty'
  if (spotlightId.value === item.id) return 'current'
  return 'ready'
}

function isSpotlight(item) {
  return spotlightId.value === item.id
}

function thumbOf(item) {
  return treasureFoundInfo(item)?.thumb || ''
}

function shortText(text, max = 18) {
  const s = String(text || '').trim()
  return s.length > max ? s.slice(0, max) + '…' : s
}

function mascotQuoteFor(unit) {
  if (unit.done) return '太棒啦！这一单元的知乎原帖全都实地验证通关！'
  const lead = unit.items.find(i => isSpotlight(i) && i.zhihu_ready)
    || unit.items.find(i => i.zhihu_ready)
  if (lead) {
    return `@${lead.zhihu_author} 在知乎聊「${shortText(lead.zhihu_title, 16)}」，出门找「${lead.target}」验证吧！`
  }
  return unit.theme.quote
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

    <div class="page-body duo-shell">
      <!-- 移动端紧凑顶条（桌面端隐藏，由右侧探险栏承接） -->
      <div class="duo-mobile-bar">
        <div class="duo-mobile-stats">
          <strong id="tmap-title">知乎藏宝图</strong>
          <span class="duo-stat-chip is-gold">★ {{ stats.found }}/{{ stats.total }}</span>
          <span class="duo-stat-chip is-blue"><i>知</i> {{ stats.zhihuCount }}</span>
        </div>
        <div class="duo-mobile-actions">
          <button type="button" class="duo-mini-btn" @click="mobileBuryOpen = !mobileBuryOpen">
            {{ mobileBuryOpen ? '收起' : '＋ 埋新宝藏' }}
          </button>
          <button
            type="button"
            class="duo-mini-btn is-gold"
            :disabled="stats.found === 0"
            @click="openAllJournal"
          >
            手账
          </button>
        </div>
      </div>

      <!-- 移动端折叠埋宝抽屉（补齐知乎热议 + 换一批线索，与桌面端功能一致） -->
      <section v-if="mobileBuryOpen" class="duo-side-card duo-mobile-bury" aria-label="从知乎新挖宝藏">
        <div class="duo-side-head">
          <p class="duo-side-title"><i>知</i> 把知乎好帖变成新关卡</p>
          <button
            type="button"
            class="duo-refresh-link"
            :disabled="state.treasureBusy"
            @click="loadTreasureMap(true)"
          >
            {{ state.treasureBusy ? '拉取中…' : '换一批线索' }}
          </button>
        </div>
        <form class="tmap-discover-form" @submit.prevent="submitDiscover('')">
          <input
            v-model="queryInput"
            type="text"
            class="tmap-input"
            maxlength="220"
            placeholder="输入实物或贴知乎链接…"
            :disabled="state.treasureDiscoverBusy"
          />
          <button type="submit" class="duo-3d-btn is-blue" :disabled="state.treasureDiscoverBusy">
            {{ state.treasureDiscoverBusy ? '查知乎…' : '挖宝' }}
          </button>
        </form>
        <div class="tmap-scenes">
          <button
            v-for="scene in SCENE_SHORTCUTS"
            :key="scene"
            type="button"
            class="tmap-scene-chip"
            :disabled="state.treasureDiscoverBusy"
            @click="submitDiscover(scene)"
          >
            {{ scene }}
          </button>
        </div>
        <div v-if="hotTopics.length" class="duo-hot-list">
          <button
            v-for="topic in hotTopics"
            :key="topic.url || topic.title"
            type="button"
            class="duo-hot-item"
            :disabled="state.treasureDiscoverBusy"
            @click="pickHotTopic(topic)"
          >
            <span class="duo-hot-q">{{ topic.title }}</span>
            <span class="duo-hot-go">挖宝 →</span>
          </button>
        </div>
      </section>

      <!-- 双栏主体：左栏多邻国 S 形闯关路径，右栏固定探险面板 -->
      <div class="duo-layout">
        <div class="duo-main">
          <!-- 紧凑单元筛选条 -->
          <div class="filters duo-filters" role="tablist" aria-label="按探险单元筛选">
            <button
              v-for="tab in routeTabs"
              :key="tab.id"
              type="button"
              class="filter"
              :aria-pressed="state.treasureFilter === tab.id"
              @click="state.treasureFilter = tab.id"
            >
              {{ tab.name }}<span>{{ tab.count }}</span>
            </button>
          </div>

          <!-- 单元列表：每个单元 = 多邻国彩色 3D 横幅 + S 形踏脚石路径 + 刘看山陪伴 + 终点宝箱 -->
          <section
            v-for="(unit, uIdx) in units"
            :key="unit.id"
            class="duo-unit"
            :style="{
              '--unit-bg': unit.theme.bg,
              '--unit-lip': unit.theme.lip,
              '--unit-soft': unit.theme.soft
            }"
          >
            <!-- 多邻国风格彩色 3D 单元横幅 -->
            <header class="duo-unit-banner">
              <div class="duo-unit-copy">
                <span class="duo-unit-kicker">知乎科普探险 · 第 {{ unit.unitNo }} 单元 · {{ unit.found }} / {{ unit.total }} 已验证</span>
                <h3>{{ unit.name }}</h3>
                <p>由真实知乎原帖驱动 · {{ unit.scene }}</p>
              </div>
              <button
                type="button"
                class="duo-guide-btn"
                @click="openJournal(unit.name, unit.items)"
              >
                <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/></svg>
                <span>路线手账</span>
              </button>
            </header>

            <!-- S 形蜿蜒踏脚石路径 -->
            <div class="duo-path-stage">
              <!-- 路径内侧弯道站着陪伴加油的刘看山（直接引用本单元真实知乎原帖！） -->
              <aside class="duo-mascot-companion" :data-side="unit.mascotSide" aria-hidden="true">
                <span class="duo-mascot-bubble">{{ mascotQuoteFor(unit) }}</span>
                <img :src="kanshanImgUrl" alt="" class="duo-mascot-img" draggable="false" />
              </aside>

              <!-- 纵向错落踏脚石节点 -->
              <ol class="duo-nodes">
                <li
                  v-for="(item, idx) in unit.items"
                  :key="item.id"
                  class="duo-node-row"
                  :style="{ '--dx': nodeOffset(idx, uIdx) + 'px' }"
                >
                  <!-- 节点间的柔和虚线脚印连接 -->
                  <span v-if="idx > 0" class="duo-connector" :data-lit="isTreasureFound(unit.items[idx - 1])" aria-hidden="true"></span>

                  <div class="duo-node-wrap" :data-state="nodeState(item)">
                    <!-- 多邻国标志性跳动提示气泡（仅落在当前焦点节点正上方） -->
                    <span v-if="isSpotlight(item)" class="duo-callout" aria-hidden="true">
                      {{ state.activeQuest?.id === item.id ? '寻找中 · 点我看线索' : '出发去拍！' }}
                    </span>

                    <!-- 3D 凸起圆角踏脚石主按钮 -->
                    <button
                      type="button"
                      class="duo-stone"
                      :data-state="nodeState(item)"
                      :aria-label="`${item.target}，${isTreasureFound(item) ? '已点亮' : '点击查看知乎寻宝线索'}`"
                      @click="openTreasure(item)"
                    >
                      <!-- 当前焦点外圈进度光环 -->
                      <span v-if="isSpotlight(item)" class="duo-ring" aria-hidden="true"></span>

                      <span class="duo-stone-face">
                        <span class="duo-stone-art">
                          <StampArt :label="item.target" :planet="item.planet || ''" :thumb="thumbOf(item)" />
                        </span>
                        <span v-if="isTreasureFound(item)" class="duo-stone-check" aria-hidden="true">✓</span>
                        <span v-else-if="item.bounty" class="duo-stone-q" aria-hidden="true">?</span>
                      </span>
                    </button>

                    <!-- 按钮正下方知乎原帖驱动铭牌：知乎真实问题做第一主角，出门实物做验证目标 -->
                    <button type="button" class="duo-node-caption" :data-zhihu="!!item.zhihu_ready" @click="openTreasure(item)">
                      <template v-if="item.zhihu_ready">
                        <span class="duo-node-question">
                          <i class="duo-zh-tag">知</i>
                          <strong>{{ item.zhihu_title }}</strong>
                        </span>
                        <small class="duo-node-meta">
                          <span v-if="item.zhihu_author" class="duo-meta-author">@{{ item.zhihu_author }}</span>
                          <span class="duo-meta-target">找「{{ item.target }}」</span>
                        </small>
                      </template>
                      <template v-else-if="item.bounty">
                        <span class="duo-node-name">
                          <i class="duo-zh-tag is-bounty">?</i>
                          <strong>{{ item.target }} · 迷雾悬赏</strong>
                        </span>
                        <small class="duo-node-zhihu is-bounty">知乎暂缺儿童科普 · 去发问征集</small>
                      </template>
                      <template v-else>
                        <span class="duo-node-name">
                          <strong>{{ item.target }}</strong>
                        </span>
                        <small class="duo-node-zhihu">{{ item.where_to_find }}</small>
                      </template>
                    </button>
                  </div>
                </li>

                <!-- 单元终点：多邻国式里程碑宝箱（4/4 通关发光抖动！） -->
                <li class="duo-node-row is-chest" :style="{ '--dx': '0px' }">
                  <span class="duo-connector" :data-lit="unit.done" aria-hidden="true"></span>
                  <button
                    type="button"
                    class="duo-chest"
                    :data-done="unit.done"
                    :data-has="unit.found > 0"
                    @click="openJournal(unit.name, unit.items)"
                  >
                    <span class="duo-chest-face">
                      <svg class="duo-chest-ico" viewBox="0 0 36 36" aria-hidden="true">
                        <rect x="4" y="13" width="28" height="17" rx="4" fill="currentColor" opacity=".18" stroke="currentColor" stroke-width="2.2"/>
                        <path d="M4 17h28M7 13c0-4 4-6 11-6s11 2 11 6" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"/>
                        <rect x="15" y="15" width="6" height="7" rx="2" fill="currentColor"/>
                      </svg>
                    </span>
                    <span class="duo-chest-label">
                      <template v-if="unit.done">🏆 通关宝箱 · 领寻宝手账！</template>
                      <template v-else-if="unit.found > 0">手账宝箱（{{ unit.found }}/{{ unit.total }} · 可预览）</template>
                      <template v-else>集齐 {{ unit.total }} 处解锁手账宝箱</template>
                    </span>
                  </button>
                </li>
              </ol>
            </div>
          </section>
        </div>

        <!-- 桌面端右侧固定探险面板（经典多邻国双栏右侧任务卡） -->
        <aside class="duo-sidebar" aria-label="探险进度与埋宝面板">
          <!-- 卡片 1：总探险进度与知乎原帖数 -->
          <section class="duo-side-card">
            <div class="duo-side-head">
              <h2>知乎藏宝图</h2>
              <button
                type="button"
                class="duo-refresh-link"
                :disabled="state.treasureBusy"
                @click="loadTreasureMap(true)"
              >
                {{ state.treasureBusy ? '拉取中…' : '换一批线索' }}
              </button>
            </div>
            <p class="duo-side-sub">每一关都由真实知乎科普驱动，带孩子出门拍到实物就能点亮印章。</p>

            <div class="duo-kpi-row">
              <div class="duo-kpi">
                <strong class="is-gold">{{ stats.found }} / {{ stats.total }}</strong>
                <span>已实地验证</span>
              </div>
              <div class="duo-kpi">
                <strong class="is-blue">{{ stats.zhihuCount }}</strong>
                <span>绑定知乎原帖</span>
              </div>
              <div class="duo-kpi">
                <strong>{{ stats.routesDone }}</strong>
                <span>通关单元</span>
              </div>
            </div>

            <div class="duo-progress-bar" aria-hidden="true">
              <i :style="{ width: progressPct + '%' }"></i>
            </div>

            <button
              type="button"
              class="duo-3d-btn is-gold duo-full-btn"
              :disabled="stats.found === 0"
              @click="openAllJournal"
            >
              生成知乎寻宝手账长图
            </button>
          </section>

          <!-- 卡片 2：当前正在寻找的关卡快捷卡 -->
          <section v-if="state.activeQuest" class="duo-side-card is-quest-card">
            <p class="duo-side-title"><span class="duo-live-dot"></span>正在出门寻找</p>
            <div class="duo-active-row">
              <span class="duo-active-art">
                <StampArt :label="state.activeQuest.target" :planet="state.activeQuest.planet || ''" />
              </span>
              <div class="duo-active-copy">
                <strong>{{ state.activeQuest.target }}</strong>
                <small>{{ state.activeQuest.where_to_find }}</small>
              </div>
            </div>
            <div class="duo-active-btns">
              <button type="button" class="duo-3d-btn is-ghost" @click="openTreasure(state.activeQuest)">看线索</button>
              <button type="button" class="duo-3d-btn is-amber" @click="startQuest(state.activeQuest)">去拍照</button>
            </div>
          </section>

          <!-- 卡片 3：今日知乎热议直通 · 一键把真实知乎热点变成出门寻宝关卡 -->
          <section v-if="hotTopics.length" class="duo-side-card">
            <p class="duo-side-title"><i>知</i> 今日知乎热议 · 一键变关卡</p>
            <p class="duo-side-sub">点一条知乎真实问题，立刻生成专属出门验证坐标：</p>
            <div class="duo-hot-list">
              <button
                v-for="topic in hotTopics"
                :key="topic.url || topic.title"
                type="button"
                class="duo-hot-item"
                :disabled="state.treasureDiscoverBusy"
                @click="pickHotTopic(topic)"
              >
                <span class="duo-hot-q">{{ topic.title }}</span>
                <span class="duo-hot-go">挖宝 →</span>
              </button>
            </div>
          </section>

          <!-- 卡片 4：把知乎好帖或身边好奇埋成新关卡 -->
          <section class="duo-side-card">
            <p class="duo-side-title"><i>知</i> 埋新宝藏 / 贴知乎链接</p>
            <p class="duo-side-sub">输入想找的户外事物，或直接粘贴家长收藏的知乎原帖链接，即时生成专属关卡。</p>
            <form class="tmap-discover-form" @submit.prevent="submitDiscover('')">
              <input
                v-model="queryInput"
                type="text"
                class="tmap-input"
                maxlength="220"
                placeholder="输入实物或贴知乎链接…"
                :disabled="state.treasureDiscoverBusy"
              />
              <button
                type="submit"
                class="duo-3d-btn is-blue"
                :disabled="state.treasureDiscoverBusy"
              >
                {{ state.treasureDiscoverBusy ? '查知乎…' : '埋点' }}
              </button>
            </form>
            <div class="tmap-scenes" role="group" aria-label="按场景抽新宝藏">
              <span class="tmap-scenes-label">快捷场景：</span>
              <button
                v-for="scene in SCENE_SHORTCUTS"
                :key="scene"
                type="button"
                class="tmap-scene-chip"
                :disabled="state.treasureDiscoverBusy"
                @click="submitDiscover(scene)"
              >
                {{ scene }}
              </button>
            </div>
          </section>
        </aside>
      </div>
    </div>

    <!-- 路线通关 / 全部寻宝手账长图弹窗 -->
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
            <section class="panel">
              <p class="panel-label">知乎分享文案（可编辑）</p>
              <textarea v-model="journalDraft" class="tmap-textarea" rows="4" aria-label="知乎寻宝手账文案"></textarea>
            </section>
          </div>
          <div class="h-sheet-foot tmap-sheet-actions">
            <button type="button" class="h-pill" @click="copyJournalDraft">复制文案</button>
            <button type="button" class="h-pill" :disabled="!journalImg" @click="downloadJournal">下载手账图</button>
            <a
              class="cta tmap-link-cta"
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
