<script setup>
import { state, openTopic, openStampDetail, openTreasure, goExplore, planetOf } from '../store/home.js'
import { EXPLORE_ASSET_BASE, STAGES } from '../config.js'
import StampArt from './StampArt.vue'

function onCard(card) {
  if (card.type === 'zhihu') return openTopic(card)
  if (card.type === 'stamp') return openStampDetail(card.stamp)
  if (card.type === 'treasure') return openTreasure(card.treasure)
  if (card.type === 'task') return goExplore({ topic: card.title })
  if (card.type === 'demo') return goExplore({ demo: card.demo.id })
}

function stageIndex(card) {
  return STAGES.indexOf(card.stamp?.stage || 'met')
}
</script>

<template>
  <section class="deck" aria-label="看山递出的卡片">
    <p class="deck-head">看山递出的卡片</p>

    <button
      v-for="card in state.cards"
      :key="card.id"
      type="button"
      class="card"
      :data-type="card.type"
      @click="onCard(card)"
    >
      <span class="tag">{{ card.tag }}</span>

      <StampArt
        v-if="card.type === 'stamp'"
        :label="card.stamp.label"
        :planet="planetOf(card.stamp.label).id"
        :thumb="card.stamp.thumb"
      />
      <StampArt
        v-else-if="card.type === 'treasure'"
        :label="card.treasure.target"
        :planet="card.treasure.planet || ''"
      />
      <span v-else-if="card.type === 'demo'" class="thumb" :style="{ backgroundImage: `url(${EXPLORE_ASSET_BASE + card.demo.file})` }" aria-hidden="true"></span>

      <span class="title">{{ card.title }}</span>

      <span class="h-meta">
        <template v-if="card.type === 'stamp'">
          <span class="stage-dot" aria-hidden="true">
            <i v-for="(s, i) in STAGES" :key="s" :class="{ on: i <= stageIndex(card) }"></i>
          </span>
          {{ card.meta }}
        </template>
        <template v-else>{{ card.meta }}</template>
      </span>
    </button>

    <p v-if="!state.cards.length" class="h-empty">看山正在想今天给你看什么…</p>
  </section>
</template>
