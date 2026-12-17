<script setup>
// 桌面侧栏和手机抽屉共用内容。只记录一个展开项，切换时仍保留输入。
import { ref, computed, watch } from 'vue'
import {
  state,
  isChildMode,
  loadTreasureMap,
  openTreasure,
  startQuest,
  discoverCustomQuest,
  treasureList,
  treasureStats,
  toast
} from '../store/home.js'
import { SCENE_SHORTCUTS } from '../data/treasure-fallback.js'
import { recommendTreasure, extractMemoryQuests } from '../lib/memory-treasure.js'
import TreasureStamp from './TreasureStamp.vue'

const props = defineProps({
  mobileOpen: Boolean,
  focusId: { type: String, default: '' }
})
const emit = defineEmits(['toggle', 'close', 'journal'])

const queryInput = ref('')
const drawer = ref('progress')
const childMode = computed(() => isChildMode())
watch(childMode, child => {
  if (child) {
    drawer.value = 'progress'
    queryInput.value = ''
    emit('close')
  }
})

function toggleDrawer(id, mobile = false) {
  if (childMode.value && id === 'create') return
  if (mobile) {
    if (props.mobileOpen && drawer.value === id) return emit('close')
    if (!props.mobileOpen) emit('toggle')
    drawer.value = id
  } else {
    drawer.value = drawer.value === id ? '' : id
    emit('close')
  }
}

const stats = computed(() => treasureStats())
const hotTopics = computed(() => (Array.isArray(state.topics) ? state.topics.slice(0, 3) : []))

// 不在进度抽屉里重复当前任务。
const memoryRec = computed(() => {
  if (state.activeQuest) return null
  const next = recommendTreasure(treasureList(), state.treasureProgress, state.memory, state.atlas)
  return next?.item?.id === props.focusId ? null : next
})
const memoryQuests = computed(() =>
  extractMemoryQuests(state.memory, treasureList(), 3)
)
const personaSummary = computed(() => {
  const mem = state.memory || {}
  const p = mem.persona || {}
  const profile = mem.interest_profile || p || {}
  return {
    title: p.title || '成长中的看山',
    scienceRatio: typeof p.science_ratio === 'number' ? p.science_ratio : 50,
    totalTurns: Number(p.total_turns) || 0,
    topInterest: profile.top_interest || '',
    hasMemory: Boolean(
      (mem.long_term && mem.long_term.length)
      || (mem.treasure_history && mem.treasure_history.length)
      || Number(p.total_turns) > 0
    )
  }
})

function shortText(text, max = 18) {
  const s = String(text || '').trim()
  return s.length > max ? s.slice(0, max) + '…' : s
}

async function pickMemoryQuest(q) {
  if (childMode.value || !q?.query || state.treasureDiscoverBusy) return
  if (q.treasureId) {
    const existing = treasureList().find(item => item.id === q.treasureId)
    if (existing) {
      emit('close')
      openTreasure(existing)
      return
    }
  }
  const res = await discoverCustomQuest(q.query, q.scene || '')
  if (res?.item) emit('close')
}

// 手账长图（buildJournalText / renderJournalCanvas）保留在页面侧，这里只发事件。
// treasureList 按契约要求保留引入，供页面监听 journal 后组装全部宝藏数据。
function openAllJournal() {
  emit('close')
  emit('journal')
}

async function pickHotTopic(topic) {
  if (childMode.value || !topic?.title || state.treasureDiscoverBusy) return
  const isPostUrl = /^https:\/\/([a-z0-9-]+\.)*zhihu\.com\/(?:question\/\d+|answer\/\d+|p\/\d+)/i.test(topic.url || '')
  const input = isPostUrl ? `${topic.title} ${topic.url}` : topic.title
  const res = await discoverCustomQuest(input, '')
  if (res?.item) {
    emit('close')
    if (state.treasureFilter !== 'all' && state.treasureFilter !== 'custom') {
      state.treasureFilter = 'custom'
    }
  }
}

async function submitDiscover(scene = '') {
  if (childMode.value || state.treasureDiscoverBusy) return
  const q = scene ? '' : queryInput.value.trim()
  const chosenScene = scene || ''
  if (!q && !chosenScene) {
    toast('先输入目标、粘贴知乎链接或选择快捷场景')
    return
  }
  const res = await discoverCustomQuest(q || chosenScene, chosenScene)
  if (res?.item) {
    queryInput.value = ''
    emit('close')
    if (state.treasureFilter !== 'all' && state.treasureFilter !== 'custom') {
      state.treasureFilter = 'custom'
    }
  }
}
</script>

<template>
  <div class="tmd-mobile-wrap">
    <div class="tmd-mobile-bar">
      <button type="button" class="tmd-mini-btn" aria-controls="tmd-progress"
        :aria-expanded="mobileOpen && drawer === 'progress'" @click="toggleDrawer('progress', true)">
        {{ mobileOpen && drawer === 'progress' ? '收起进度' : '我的进度' }}
      </button>
      <div class="tmd-mobile-actions">
        <button v-if="!childMode" type="button" class="tmd-mini-btn" data-parent-only
          aria-controls="tmd-create" :aria-expanded="mobileOpen && drawer === 'create'"
          @click="toggleDrawer('create', true)">
          {{ mobileOpen && drawer === 'create' ? '收起目标' : '＋ 添加目标' }}
        </button>
        <button type="button" class="tmd-mini-btn is-gold" :disabled="!stats.found" @click="openAllJournal">手账</button>
      </div>
    </div>

    <aside class="tmd-side" :class="{ 'is-mobile-open': mobileOpen }" aria-label="藏宝图工具">
      <section class="tmd-card is-memory">
        <h2 class="tmd-drawer-heading">
          <button type="button" class="tmd-drawer-toggle" aria-controls="tmd-progress"
            :aria-expanded="drawer === 'progress'" @click="toggleDrawer('progress')">
            <i class="tmd-zh-tag" aria-hidden="true">知</i>
            <span>知乎藏宝图<small v-if="drawer !== 'progress'">已发现 {{ stats.found }} / {{ stats.total }}</small></span>
          </button>
        </h2>
        <div v-show="drawer === 'progress'" id="tmd-progress" class="tmd-progress-panel">
          <div class="tmd-kpis">
            <div class="tmd-kpi">
              <strong data-tone="gold">{{ stats.found }} / {{ stats.total }}</strong>
              <span>全部发现</span>
            </div>
            <div class="tmd-kpi">
              <strong data-tone="blue">{{ stats.zhihuCount }}</strong>
              <span>关联原帖</span>
            </div>
            <div class="tmd-kpi">
              <strong>{{ stats.routesDone }}</strong>
              <span>通关单元</span>
            </div>
          </div>

          <div class="tmd-progress-actions">
            <button type="button" class="tmd-link-btn" :disabled="state.treasureBusy" @click="loadTreasureMap(true)">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <path d="M20 4v6h-6M4 20v-6h6M4 9a8.5 8.5 0 0 1 16 1M20 15a8.5 8.5 0 0 1-16-1" />
              </svg>
              {{ state.treasureBusy ? '更新中…' : '换一批线索' }}
            </button>
            <button v-if="stats.found" type="button" class="tmd-btn is-gold" @click="openAllJournal">生成路线手账</button>
          </div>
          <p class="tmd-card-sub">点中照片里的目标即可点亮关卡，灵感卡不计入进度。</p>

          <section v-if="state.activeQuest && state.activeQuest.id !== focusId" class="tmd-card is-quest">
            <p class="tmd-card-title"><span class="tmd-live-dot"></span>正在寻找</p>
            <div class="tmd-quest-row">
              <span class="tmd-quest-art">
                <TreasureStamp :item="state.activeQuest" />
              </span>
              <div class="tmd-quest-copy">
                <strong>{{ state.activeQuest.target }}</strong>
                <small>{{ state.activeQuest.where_to_find }}</small>
              </div>
            </div>
            <div class="tmd-quest-actions">
              <button type="button" class="tmd-btn is-white" @click="openTreasure(state.activeQuest)">看线索</button>
              <button type="button" class="tmd-btn is-gold" @click="startQuest(state.activeQuest)">去找找</button>
            </div>
          </section>

          <details v-if="personaSummary.hasMemory || memoryRec" class="tmd-memory">
            <summary>看山记得你</summary>
            <div class="tmd-memory-block">
              <span v-if="personaSummary.hasMemory" class="tmd-persona">{{ personaSummary.title }} · 已互动 {{ personaSummary.totalTurns }} 轮</span>
              <div v-if="personaSummary.hasMemory" class="tmd-meter" aria-label="看山科普与故事性格倾向">
                <span>科普 {{ personaSummary.scienceRatio }}%</span>
                <div class="tmd-meter-track"><i :style="{ width: personaSummary.scienceRatio + '%' }"></i></div>
                <span>故事</span>
              </div>

              <div v-if="personaSummary.topInterest" class="tmd-interest-row">
                <span class="tmd-interest-pill">最近最爱：{{ personaSummary.topInterest }}</span>
              </div>

              <div v-if="memoryRec" class="tmd-rec">
                <div class="tmd-rec-top">
                  <span class="tmd-rec-art">
                    <TreasureStamp :item="memoryRec.item" />
                  </span>
                  <div class="tmd-rec-copy">
                    <strong>{{ memoryRec.item.target }}</strong>
                    <small v-if="memoryRec.item.zhihu_ready && memoryRec.item.zhihu_author">
                      知乎答主 @{{ memoryRec.item.zhihu_author }}
                    </small>
                    <small v-else>{{ memoryRec.item.where_to_find }}</small>
                  </div>
                </div>
                <p class="tmd-rec-reason">{{ memoryRec.reason }}</p>
                <div class="tmd-rec-actions">
                  <button type="button" class="tmd-btn is-white" @click="openTreasure(memoryRec.item)">看线索</button>
                  <button type="button" class="tmd-btn is-gold" @click="startQuest(memoryRec.item)">领任务出发</button>
                </div>
              </div>
            </div>
          </details>
        </div>
      </section>

      <section v-if="!childMode" class="tmd-card" data-parent-only>
        <h2 class="tmd-drawer-heading">
          <button type="button" class="tmd-drawer-toggle" aria-controls="tmd-create"
            :aria-expanded="drawer === 'create'" @click="toggleDrawer('create')">
            <i class="tmd-zh-tag" aria-hidden="true">＋</i>
            <span>添加目标</span>
          </button>
        </h2>
        <div v-show="drawer === 'create'" id="tmd-create" class="tmd-bury" data-parent-only>
          <form class="tmd-form" @submit.prevent="submitDiscover('')">
            <input
              v-model="queryInput"
              class="tmd-input"
              aria-label="想找的实物或知乎原帖链接"
              type="text"
              maxlength="220"
              placeholder="输入实物或贴知乎链接…"
              :disabled="state.treasureDiscoverBusy"
            />
            <button type="submit" class="tmd-btn is-blue" :disabled="state.treasureDiscoverBusy">
              {{ state.treasureDiscoverBusy ? '查知乎…' : '添加' }}
            </button>
          </form>

          <div class="tmd-scenes" role="group" aria-label="按场景抽新宝藏">
            <span class="tmd-scenes-label">快捷场景：</span>
            <button
              v-for="scene in SCENE_SHORTCUTS"
              :key="scene"
              type="button"
              class="tmd-scene-chip"
              :disabled="state.treasureDiscoverBusy"
              @click="submitDiscover(scene)"
            >
              {{ scene }}
            </button>
          </div>

          <div v-if="memoryQuests.length" class="tmd-mem-quests">
            <span class="tmd-mem-label">把上次的好奇变成新关卡：</span>
            <div class="tmd-mem-chips">
              <button
                v-for="mq in memoryQuests"
                :key="mq.query"
                type="button"
                class="tmd-mem-chip"
                :disabled="state.treasureDiscoverBusy"
                @click="pickMemoryQuest(mq)"
              >
                <span>{{ shortText(mq.query, 18) }}</span>
                <i>添加目标 →</i>
              </button>
            </div>
          </div>

          <div v-if="hotTopics.length" class="tmd-hot-list">
            <p class="tmd-card-title">好奇问题 · 一键变关卡</p>
            <button
              v-for="topic in hotTopics"
              :key="topic.url || topic.title"
              type="button"
              class="tmd-hot-item"
              :disabled="state.treasureDiscoverBusy"
              @click="pickHotTopic(topic)"
            >
              <span class="tmd-hot-q">{{ topic.title }}</span>
              <span class="tmd-hot-go">探索目标 →</span>
            </button>
          </div>
        </div>
      </section>
    </aside>
  </div>
</template>
