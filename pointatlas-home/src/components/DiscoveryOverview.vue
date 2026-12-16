<script setup>
import { EXPLORE_ASSET_BASE } from '../config.js'
import { themeInk } from '../lib/discovery-art.js'
import { discoveryCurve } from '../lib/discovery-layout.js'
import StampArt from './StampArt.vue'

defineProps({
  layout: { type: Object, required: true },
  previewing: Boolean
})
const emit = defineEmits(['expand'])
const position = ({ x, y }) => ({ left: x + 'px', top: y + 'px' })
const sparks = [[380,93,'#ffbb38'],[640,456,'#61aeca'],[912,272,'#ffc140'],[186,275,'#66b794'],[297,452,'#ffc346'],[677,84,'#89abd5']]
function authorNote(t) {
  if (!t.authorCount) return t.count + ' 篇手记'
  if (t.authorCount === 1) return '@' + t.authors[0].name + ' · ' + t.count + ' 篇'
  return t.authorCount + ' 位答主 · ' + t.count + ' 篇'
}
</script>

<template>
  <div class="overview" :class="{ compact: layout.compact }">
    <svg :width="layout.width" :height="layout.height" aria-hidden="true">
      <g v-if="!layout.compact && layout.branches.length === 3">
        <path d="M178 29 Q550 -15 961 29" stroke="#cedae2" stroke-dasharray="4 10" />
        <path v-for="[x, y, color] in sparks" :key="x" :transform="`translate(${x},${y})`"
          d="M0 -11 Q1 -1 10 0 Q2 1 0 11 Q-2 2 -10 0 Q-2 -1 0 -11Z" :fill="color" />
      </g>
      <path v-if="layout.compact && layout.branches.length" stroke="#a7c4e4" stroke-dasharray="6 8" stroke-width="4"
        :d="`M207 105 Q207 147 106 147 Q16 147 16 201 V${layout.branches.at(-1).y}`" />
      <g v-for="b in layout.branches" :key="b.theme.id" :stroke="themeInk(b.theme.id).line">
        <path :d="layout.compact ? `M16 ${b.y} H${b.x}` : discoveryCurve(layout.center, b)" stroke-width="7" />
        <path v-for="(leaf,i) in b.leaves" :key="i" :d="discoveryCurve(b, leaf)" stroke-width="4" />
      </g>
    </svg>
    <button type="button" class="hub" :style="position(layout.center)"
      aria-label="展开全部主题" title="展开全部主题" @click="emit('expand', '')">
      <img :src="EXPLORE_ASSET_BASE + 'kanshan-line-front.png'" width="104" height="143" draggable="false" alt="" />
      <span>我的发现</span>
    </button>
    <div v-for="(b, i) in layout.branches" :key="b.theme.id" class="group"
      :style="{ '--line': themeInk(b.theme.id).line, '--fill': themeInk(b.theme.id).fill, '--ink': themeInk(b.theme.id).ink }">
      <button type="button" class="topic" :style="{ ...position(b), '--turn': i % 2 ? '2deg' : '-2deg' }"
        :aria-label="'展开' + b.theme.shortName + '，共 ' + b.theme.count + ' 项发现'"
        @click="emit('expand', b.theme.id)">
        <span>{{ b.theme.shortName }}</span>
        <small>{{ previewing ? b.theme.count + ' 枚示例印章' : authorNote(b.theme) }}</small>
      </button>
      <button v-for="(leaf, j) in b.leaves" :key="leaf.entry.id || j" type="button"
        class="leaf" :style="{ ...position(leaf), '--turn': j ? '2deg' : '-2deg' }"
        :title="leaf.entry.label" @click="emit('expand', b.theme.id, leaf.entry)">
        <img v-if="leaf.entry.photo || leaf.entry.thumb" :src="leaf.entry.photo || leaf.entry.thumb" width="60" height="60" draggable="false" alt="" />
        <StampArt v-else :planet="b.theme.id" :label="leaf.entry.label" />
        <span>{{ leaf.entry.label }}</span>
      </button>
    </div>
  </div>
</template>

<style scoped>
.overview { position: absolute; inset: 0; color: #193b57; }
svg { fill: none; stroke-linecap: round; pointer-events: none; }
.overview button {
  position: absolute; display: flex; align-items: center; justify-content: center;
  padding: 0; margin: 0; color: inherit; font: 400 24px/1.18 KuaiLe, var(--hand);
  transform: translate(-50%, -50%) rotate(var(--turn, 0deg)); cursor: pointer;
  transition: scale .18s, translate .18s, border-color .18s; transform-origin: 0 0;
}
.overview button:is(:focus-visible, :hover) { scale: 1.045; translate: 0 -4px; }
.overview button:focus-visible { outline: 4px solid #096cd6; outline-offset: 6px; }
.overview .hub {
  width: 214px; height: 204px; background: #cce7ff;
  border-radius: 51% 49% 50% 50%; border: 6px solid white;
  outline: 2px solid #84b3ee; outline-offset: 6px;
}
.hub img { width: 104px; height: 143px; object-fit: contain; margin-top: -34px; }
.hub span {
  position: absolute; bottom: -2px; color: #fff; background: #136ad6;
  padding: 10px 36px; white-space: nowrap; border-radius: 26px; border: 4px solid #fff;
}
.hub::before, .hub::after {
  content: ''; position: absolute; top: 17%; right: 1%; width: 26px; height: 27px;
  clip-path: polygon(50% 0%, 62% 38%, 100% 50%, 62% 63%, 50% 100%, 38% 62%, 0% 50%, 38% 38%);
  background: #ffb52a;
}
.hub::after { right: auto; left: 0; scale: .68; top: 28%; }
.overview .topic {
  width: 143px; height: 62px; background: var(--fill); border-radius: 22px;
  border: 2.5px solid var(--line); box-shadow: 0 4px var(--line); color: var(--ink);
  font-size: 28px; white-space: nowrap;
}
.topic small {
  position: absolute; top: calc(100% + 12px); max-width: 181px; overflow: hidden; text-overflow: ellipsis;
  font: 600 16px/1.4 var(--body);
}
.overview .leaf {
  width: 182px; height: 74px; padding: 5px 12px 5px 7px;
  gap: 5px; background: #fffefa; border: 1.8px solid #cbdadd; border-radius: 27px;
  box-shadow: 0 5px 0 #395b7114;
}
.leaf:is(:hover, :focus-visible) { border-color: var(--line); }
.leaf img, .leaf :deep(.stamp-art) {
  flex: none; width: 60px; height: 60px; object-fit: cover; border-radius: 19px;
  background-size: cover; background-position: center; overflow: hidden;
}
.leaf span:last-child { overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.leaf :deep(.stamp-art svg) { width: 100%; height: 100%; }
.compact .hub { width: 112px; height: 107px; font-size: 19px; border-width: 3px; outline-offset: 3px; }
.compact .hub img { width: 62px; height: 79px; margin-top: -22px; }
.compact .hub span { padding: 4px 17px; bottom: -8px; border-width: 2px; }
.compact .topic { width: 130px; height: 55px; font-size: 24px; }
.compact .topic small { max-width: 145px; font-size: 15px; }
.compact .leaf { height: 59px; width: 165px; font-size: 21px; border-radius: 21px; }
.compact .leaf img, .compact .leaf :deep(.stamp-art) { width: 47px; height: 47px; border-radius: 14px; }
@media (prefers-reduced-motion: reduce) { .overview button { transition: none; } }
</style>
