<script setup>
import { computed, ref } from 'vue'
import { STAMP_CREDITS } from '../data/stamp-credits.js'
import { stampEntry, stampPaper } from '../data/stamp-library.js'
import { EXPLORE_ASSET_BASE } from '../config.js'

defineProps({ allowLinks: Boolean })
const expanded = ref(false)
const kind = ref('photo')
const groups = { photo: '照片', nasa: 'NASA', ai: 'AI 生成', drawn: '绘制' }
const works = [
  {
    id: 'sample-eaves', name: '故宫屋檐', kind: 'photo',
    title: '2015-01-10 Imperial roof decoration in the Forbidden City',
    author: 'Jan Bockaert', license: 'CC BY-SA 2.0', shareAlike: true,
    licenseUrl: 'https://creativecommons.org/licenses/by-sa/2.0/',
    url: 'https://commons.wikimedia.org/wiki/File:2015-01-10_Imperial_roof_decoration_in_the_Forbidden_City.jpg',
    modifications: '裁为 16∶9 并调色', photo: EXPLORE_ASSET_BASE + 'sample-eaves.jpg'
  },
  ...Object.entries(STAMP_CREDITS).map(([id, item]) => ({
    ...item, id, name: stampEntry(id)?.name || id, photo: stampPaper(id)
  }))
]
const selected = computed(() => works.filter(item => item.kind === kind.value))
</script>

<template>
  <section class="panel material-credits">
    <button class="credits-toggle" type="button" @click="expanded = !expanded"
      :aria-expanded="expanded" aria-controls="material-list">
      <span>素材与署名</span><span>{{ expanded ? '收起' : '查看' }} <b aria-hidden="true">{{ expanded ? '−' : '+' }}</b></span>
    </button>
    <div id="material-list" v-if="expanded">
      <p class="note-fallback">示例照片和 {{ works.length - 1 }} 枚印章的创作者、制作方式和许可。</p>
      <div class="credits-filter" role="group" aria-label="素材类型">
        <button v-for="(label, key) in groups" :key="key" class="h-chip" type="button"
          :aria-pressed="kind === key" @click="kind = key">{{ label }} {{ works.filter(w => w.kind === key).length }}</button>
      </div>
      <ul>
        <li v-for="work in selected" :key="work.id">
          <img :src="work.photo" alt="" loading="lazy">
          <div>
            <strong>{{ work.name }}</strong>
            <p v-if="work.author">{{ work.author }}</p>
            <p v-if="work.generator">{{ work.generator }}</p>
            <p v-if="work.description">{{ work.description }}</p>
            <p v-if="work.url && allowLinks"><a :href="work.url" target="_blank" rel="noopener noreferrer" :title="work.title">原图出处 ↗</a>
              <a v-if="work.licenseUrl" :href="work.licenseUrl" target="_blank" rel="noopener noreferrer">{{ work.license }}</a>
              <span v-else>{{ work.license }}</span>
            </p>
            <p v-else-if="work.license">{{ work.license }}</p>
            <p v-if="work.modifications || work.shareAlike">{{ [work.modifications, work.shareAlike && '按相同方式共享'].filter(Boolean).join(' · ') }}</p>
          </div>
        </li>
      </ul>
    </div>
  </section>
</template>

<style scoped>
.credits-toggle {
  width: 100%; min-height: 48px; padding: 0; display: flex; align-items: center; justify-content: space-between;
  background: none; border: none; box-shadow: none; color: var(--atlas-ink); font: 600 1.1rem/1.4 var(--body);
}
.credits-toggle span:last-child { color: #095bb8; font-size: .95rem; }
.credits-filter { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 8px; margin: 14px 0; }
.credits-filter .h-chip { min-height: 44px; padding-inline: 6px; }
@media (max-width: 540px) {
  .credits-filter { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
.material-credits ul { margin: 0; padding: 0; list-style: none; }
.material-credits li { display: grid; grid-template-columns: 64px 1fr; gap: 14px; padding: 14px 0; border-top: 1px solid var(--atlas-rule); overflow-wrap: anywhere; }
.material-credits img { width: 64px; height: 78px; object-fit: contain; border-radius: 9px; background: var(--atlas-wash); }
.material-credits li p { color: var(--atlas-body); font: 400 max(14px,.88rem)/1.5 var(--body); margin: 3px 0 0; }
.material-credits a { display: inline-block; color: #095bb8; text-decoration: underline; padding: 4px 12px 4px 0; }
</style>
