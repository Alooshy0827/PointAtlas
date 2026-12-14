<script setup>
// 星球视图：只渲染内容，外层页面与美术位由 PlanetsPage 负责。
import { computed } from 'vue'
import { state, openPlanet, openStampDetail, planetList } from '../store/home.js'
import { STAGE_LABEL } from '../config.js'
import { planetCrestSvg } from '../lib/engraving.js'
import PlanetOrb from './PlanetOrb.vue'
import StampArt from './StampArt.vue'

const planets = computed(() => planetList())
const active = computed(() => planets.value.find(p => p.id === state.activePlanet) || null)
const activeCrest = computed(() => (active.value ? planetCrestSvg(active.value.id) : ''))
</script>

<template>
  <div class="collection-pane">
    <!-- 星球列表 -->
    <template v-if="!active">
      <p class="stats">
        印章按主题落在不同的星球上。集满一个星球，它就会亮起来。
      </p>
      <div class="planets">
        <button
          v-for="p in planets"
          :key="p.id"
          type="button"
          class="planet"
          :data-lit="p.lit"
          :style="{ '--planet': p.color }"
          @click="openPlanet(p.id)"
        >
          <PlanetOrb :id="p.id" :ratio="p.ratio" :lit="p.lit" :color="p.color" />
          <span class="planet-text">
            <b>{{ p.name }}</b>
            <small>{{ p.hint }}</small>
            <span class="meter"><i :style="{ width: Math.round(p.ratio * 100) + '%' }"></i></span>
            <small class="count">
              {{ p.goal ? `${p.count} / ${p.goal}` : `${p.count} 枚` }}
              <template v-if="p.lit"> · 已点亮</template>
            </small>
          </span>
        </button>
      </div>
    </template>

    <!-- 单个星球 -->
    <template v-else>
      <button type="button" class="back" aria-label="返回星球列表" @click="state.activePlanet = ''">
        ‹ 返回星球列表
      </button>
      <p class="stats planet-stats">
        <span class="planet-seal" aria-hidden="true" v-html="activeCrest"></span>
        <span>
          {{ active.hint }}
          <template v-if="active.goal"> · 已收集 {{ active.count }} / {{ active.goal }}</template>
        </span>
      </p>
      <div v-if="active.items.length" class="stamps">
        <button
          v-for="item in active.items"
          :key="item.label"
          type="button"
          class="stamp"
          :data-due="item.due"
          @click="openStampDetail(item)"
        >
          <span class="stamp-frame">
            <StampArt :label="item.label" :planet="active.id" :thumb="item.thumb" />
          </span>
          <b>{{ item.label }}</b>
          <small>{{ item.due ? '待回访' : STAGE_LABEL[item.stage] }}</small>
        </button>
      </div>
      <p v-else class="h-empty">
        这个星球还空着。去拍一件属于它的东西，第一枚印章就会落在这里。
      </p>
    </template>
  </div>
</template>
