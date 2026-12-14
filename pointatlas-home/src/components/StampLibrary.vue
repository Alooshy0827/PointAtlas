<script setup>
// 印章视图：只渲染内容，外层页面与美术位由 StampsPage 负责。
import { computed } from 'vue'
import { state, openStampDetail, stats, planetOf } from '../store/home.js'
import { STAGE_LABEL } from '../config.js'
import StampArt from './StampArt.vue'

const FILTERS = [
  { id: 'all', label: '全部' },
  { id: 'met', label: '见到' },
  { id: 'talked', label: '聊过' },
  { id: 'can_tell', label: '讲得出' },
  { id: 'due', label: '待回访' }
]

const summary = computed(() => stats())

function matches(item, id) {
  if (id === 'all') return true
  if (id === 'due') return item.due
  return item.stage === id
}

const list = computed(() => state.atlas.filter(item => matches(item, state.stampFilter)))

function countOf(id) {
  return state.atlas.filter(item => matches(item, id)).length
}

function planetName(item) {
  return planetOf(item.label).name
}

function planetId(item) {
  return planetOf(item.label).id
}
</script>

<template>
  <div class="collection-pane">
    <p class="stats">
      {{ summary.total }} 枚印章 · {{ summary.authors }} 位知乎答主 ·
      {{ summary.canTell }} 枚会讲 · {{ summary.due }} 枚待回访
    </p>

    <div class="filters" role="tablist" aria-label="按成长阶段筛选">
      <button
        v-for="f in FILTERS"
        :key="f.id"
        type="button"
        class="filter"
        :aria-pressed="state.stampFilter === f.id"
        @click="state.stampFilter = f.id"
      >
        {{ f.label }}<span>{{ countOf(f.id) }}</span>
      </button>
    </div>

    <div v-if="list.length" class="stamps">
      <button
        v-for="item in list"
        :key="item.label"
        type="button"
        class="stamp"
        :data-due="item.due"
        @click="openStampDetail(item)"
      >
        <span class="stamp-frame">
          <StampArt :label="item.label" :planet="planetId(item)" :thumb="item.thumb" />
        </span>
        <b>{{ item.label }}</b>
        <small>{{ item.due ? '待回访' : STAGE_LABEL[item.stage] }}</small>
        <em>{{ planetName(item) }}</em>
      </button>
    </div>

    <p v-else-if="state.atlas.length" class="h-empty">这个阶段还没有印章。</p>
    <p v-else class="h-empty">
      还没有印章。点一下画面里让你好奇的东西，就能获得第一枚。
    </p>
  </div>
</template>
