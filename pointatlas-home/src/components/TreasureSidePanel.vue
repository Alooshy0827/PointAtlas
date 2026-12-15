<script setup>
// 藏宝图页侧栏组件（契约：docs/tmd-ui-contract-20261215.md §2.2）
// 三块 DOM：移动端顶条 .tmd-mobile-bar + 移动端折叠抽屉 .tmd-bury + 桌面端侧栏 .tmd-side。
// 手账渲染不在本组件内：两个手账入口统一 emit('journal')，由 TreasureMapPage 打开手账弹窗。
import { ref, computed } from 'vue'
import {
  state,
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
import StampArt from './StampArt.vue'

defineProps({
  mobileOpen: Boolean
})
const emit = defineEmits(['toggle', 'close', 'journal'])

const queryInput = ref('')

const stats = computed(() => treasureStats())
const progressPct = computed(() => (stats.value.total ? Math.round((stats.value.found / stats.value.total) * 100) : 0))
const hotTopics = computed(() => (Array.isArray(state.topics) ? state.topics.slice(0, 3) : []))

// 看山记忆与推荐：整块从路径上的气泡里搬到侧栏（路径上只留一句短气泡）
const memoryRec = computed(() =>
  recommendTreasure(treasureList(), state.treasureProgress, state.memory, state.atlas)
)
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
  if (!q?.query || state.treasureDiscoverBusy) return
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
  emit('journal')
}

async function pickHotTopic(topic) {
  if (!topic?.title || state.treasureDiscoverBusy) return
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
  const q = scene ? '' : queryInput.value.trim()
  const chosenScene = scene || ''
  if (!q && !chosenScene) {
    toast('输入一个户外事物、粘贴知乎链接，或点快捷场景试试～')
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
  <!-- 移动端顶条 + 折叠抽屉共用一个定位容器：抽屉绝对定位浮在地图上方，
       展开时不再下推地图（见 treasure-duo.css §16.1）。桌面端整块隐藏。 -->
  <div class="tmd-mobile-wrap">
  <!-- 1) 移动端顶条（≤860px 显示） -->
  <div class="tmd-mobile-bar">
    <div class="tmd-mobile-title"><strong id="tmap-title">藏宝图</strong></div>
    <div class="tmd-mobile-actions">
      <button type="button" class="tmd-mini-btn" data-parent-only @click="$emit('toggle')">
        {{ mobileOpen ? '收起' : '＋ 添加目标' }}
      </button>
      <button
        type="button"
        class="tmd-mini-btn is-gold"
        :disabled="stats.found === 0"
        @click="openAllJournal"
      >
        手账
      </button>
    </div>
  </div>

  <!-- 2) 移动端折叠抽屉：看山推荐 + 添加目标表单 + 快捷场景 + 今日热议列表 -->
  <section
    v-if="mobileOpen"
    class="tmd-bury"
    data-parent-only
    aria-label="从知乎添加新目标"
  >
    <div class="tmd-memory-block" aria-label="看山记得你">
      <div class="tmd-meter" aria-label="看山科普与故事性格倾向">
        <span>科普 {{ personaSummary.scienceRatio }}%</span>
        <div class="tmd-meter-track"><i :style="{ width: personaSummary.scienceRatio + '%' }"></i></div>
        <span>故事</span>
      </div>

      <div v-if="personaSummary.topInterest" class="tmd-interest-row">
        <span class="tmd-interest-pill">最近最爱：{{ personaSummary.topInterest }}</span>
        <span class="tmd-interest-stat">已互动 {{ personaSummary.totalTurns }} 轮</span>
      </div>

      <div v-if="memoryRec" class="tmd-rec">
        <div class="tmd-rec-top">
          <span class="tmd-rec-art">
            <StampArt :label="memoryRec.item.target" :planet="memoryRec.item.planet || ''" />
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
      <p v-else-if="!personaSummary.hasMemory" class="tmd-mem-empty">
        在探索页多拍拍问问，看山会记住你的好奇，为你定制专属藏宝路线～
      </p>
    </div>

    <form class="tmd-form" @submit.prevent="submitDiscover('')">
      <input
        v-model="queryInput"
        class="tmd-input"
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

    <div v-if="hotTopics.length" class="tmd-hot-list">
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
  </section>
  </div>

  <!-- 3) 桌面端侧栏（≥861px 显示）：总进度 / 正在寻找 / 今日知乎热议 / 添加目标 -->
  <aside class="tmd-side" aria-label="探险进度与添加目标面板">
    <!-- 卡片 1：总进度 -->
    <section class="tmd-card">
      <div class="tmd-card-head">
        <h2>知乎藏宝图</h2>
        <button
          type="button"
          class="tmd-link-btn"
          :disabled="state.treasureBusy"
          @click="loadTreasureMap(true)"
        >
          {{ state.treasureBusy ? '拉取中…' : '换一批线索' }}
        </button>
      </div>
      <p class="tmd-card-sub">每一关都由真实知乎科普驱动，带孩子出门拍到实物就能点亮印章。</p>

      <div v-if="stats.found" class="tmd-kpis">
        <div class="tmd-kpi">
          <strong data-tone="gold">{{ stats.found }} / {{ stats.total }}</strong>
          <span>已实地验证</span>
        </div>
        <div class="tmd-kpi">
          <strong data-tone="blue">{{ stats.zhihuCount }}</strong>
          <span>绑定知乎原帖</span>
        </div>
        <div class="tmd-kpi">
          <strong>{{ stats.routesDone }}</strong>
          <span>通关单元</span>
        </div>
      </div>

      <div class="tmd-progress" aria-hidden="true">
        <i :style="{ width: progressPct + '%' }"></i>
      </div>

      <button
        type="button"
        class="tmd-btn is-gold is-block"
        :disabled="stats.found === 0"
        @click="openAllJournal"
      >
        生成知乎寻宝手账长图
      </button>
    </section>

    <!-- 卡片 1.5：看山记得你 · 推荐（原路径气泡里展开的内容，整块搬到侧栏） -->
    <section class="tmd-card is-memory" aria-label="看山记得你">
      <p class="tmd-card-title"><i class="tmd-zh-tag">知</i> 看山记得你 · {{ personaSummary.title }}</p>

      <div class="tmd-meter" aria-label="看山科普与故事性格倾向">
        <span>科普 {{ personaSummary.scienceRatio }}%</span>
        <div class="tmd-meter-track"><i :style="{ width: personaSummary.scienceRatio + '%' }"></i></div>
        <span>故事</span>
      </div>

      <div v-if="personaSummary.topInterest" class="tmd-interest-row">
        <span class="tmd-interest-pill">最近最爱：{{ personaSummary.topInterest }}</span>
        <span class="tmd-interest-stat">已互动 {{ personaSummary.totalTurns }} 轮</span>
      </div>

      <div v-if="memoryRec" class="tmd-rec">
        <div class="tmd-rec-top">
          <span class="tmd-rec-art">
            <StampArt :label="memoryRec.item.target" :planet="memoryRec.item.planet || ''" />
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
      <p v-else-if="!personaSummary.hasMemory" class="tmd-mem-empty">
        在探索页多拍拍问问，看山会记住你的好奇，为你定制专属藏宝路线～
      </p>
    </section>

    <!-- 卡片 2：正在寻找 -->
    <section v-if="state.activeQuest" class="tmd-card is-quest">
      <p class="tmd-card-title"><span class="tmd-live-dot"></span>正在出门寻找</p>
      <div class="tmd-quest-row">
        <span class="tmd-quest-art">
          <StampArt :label="state.activeQuest.target" :planet="state.activeQuest.planet || ''" />
        </span>
        <div class="tmd-quest-copy">
          <strong>{{ state.activeQuest.target }}</strong>
          <small>{{ state.activeQuest.where_to_find }}</small>
        </div>
      </div>
      <div class="tmd-quest-actions">
        <button type="button" class="tmd-btn is-white" @click="openTreasure(state.activeQuest)">看线索</button>
        <button type="button" class="tmd-btn is-gold" @click="startQuest(state.activeQuest)">去拍照</button>
      </div>
    </section>

    <!-- 卡片 3：今日知乎热议 · 一键变关卡 -->
    <section v-if="hotTopics.length" class="tmd-card" data-parent-only>
      <p class="tmd-card-title"><i class="tmd-zh-tag">知</i> 今日知乎热议 · 一键变关卡</p>
      <p class="tmd-card-sub">点一条知乎真实问题，立刻生成专属出门验证坐标：</p>
      <div class="tmd-hot-list">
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
    </section>

    <!-- 卡片 4：添加目标 / 贴知乎链接 -->
    <section class="tmd-card" data-parent-only>
      <p class="tmd-card-title"><i class="tmd-zh-tag">知</i> 添加目标 / 贴知乎链接</p>
      <p class="tmd-card-sub">输入想找的户外事物，或直接粘贴家长收藏的知乎原帖链接，即时生成专属关卡。</p>

      <form class="tmd-form" @submit.prevent="submitDiscover('')">
        <input
          v-model="queryInput"
          class="tmd-input"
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
    </section>
  </aside>
</template>
