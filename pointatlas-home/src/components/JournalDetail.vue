<script setup>
// 单篇探索手记详情：支持手写发现感言与心情贴纸、知乎延伸阅读顺藤摸瓜、3 模式反哺知乎分享卡、
// 拍立得单页手记 PNG 导出、与藏宝图迷雾悬赏联动，以及成长回访。
import { ref, computed, watch } from 'vue'
import {
  state,
  closeOverlay,
  saveJournalNote,
  loadRelatedZhihu,
  sendJournalToBounty,
  visitJournalEntry,
  planetOf,
  toast
} from '../store/home.js'
import { STAGES, STAGE_LABEL } from '../config.js'
import { formatAgo, formatDay, daysUntil } from '../lib/format.js'
import { stampFact } from '../data/stamp-library.js'
import { stampCredit } from '../data/flower-library.js'
import {
  JOURNAL_MOODS,
  buildIdeaText,
  buildHomeworkText,
  buildAskMoreText,
  renderJournalCardCanvas
} from '../lib/journal.js'
import { downloadDataUrl, copyText } from '../lib/treasure-share.js'
import StampArt from './StampArt.vue'

const myNote = ref('')
const scene = ref('')
const mood = ref('')
const shareMode = ref('idea') // idea | homework | ask
const cardBusy = ref(false)
const cardPreview = ref('')

const entry = computed(() => state.activeJournal)
const planet = computed(() => (entry.value ? planetOf(entry.value.label) : null))
const fact = computed(() => (entry.value ? stampFact(entry.value.label) : ''))
const credit = computed(() => (entry.value ? stampCredit(entry.value.label) : null))
const stageIndex = computed(() => (entry.value ? STAGES.indexOf(entry.value.stage) : 0))
const nextReview = computed(() => {
  if (!entry.value) return ''
  if (entry.value.due) return '现在就可以回访'
  const days = daysUntil(entry.value.due_at)
  return days <= 1 ? '明天再回访' : `${days} 天后回访`
})
const hasZhihu = computed(() => !!(entry.value?.url || entry.value?.author))

const liveEntry = computed(() => {
  if (!entry.value) return null
  return {
    ...entry.value,
    myNote: myNote.value.trim(),
    scene: scene.value.trim(),
    mood: mood.value
  }
})

const shareDraft = computed(() => {
  if (!liveEntry.value) return ''
  if (shareMode.value === 'homework') return buildHomeworkText(liveEntry.value)
  if (shareMode.value === 'ask') return buildAskMoreText(liveEntry.value)
  return buildIdeaText(liveEntry.value)
})

const shareTargetUrl = computed(() => {
  if (shareMode.value === 'homework' && entry.value?.url?.startsWith('https://')) {
    return entry.value.url
  }
  return 'https://www.zhihu.com/'
})

const shareCtaLabel = computed(() => {
  if (shareMode.value === 'homework') return hasZhihu.value ? '去原帖交作业 ↗' : '去知乎分享 ↗'
  if (shareMode.value === 'ask') return '去知乎发问 ↗'
  return '去知乎发想法 ↗'
})

watch(entry, val => {
  if (!val) return
  myNote.value = val.myNote || ''
  scene.value = val.scene || ''
  mood.value = val.mood || ''
  cardPreview.value = ''
  shareMode.value = val.url ? 'idea' : 'ask'
}, { immediate: true })

function persistNote() {
  if (!entry.value) return
  saveJournalNote(entry.value.label, {
    myNote: myNote.value,
    scene: scene.value,
    mood: mood.value
  })
}

async function copyShareText() {
  const ok = await copyText(shareDraft.value)
  toast(ok ? '已复制知乎分享文案 ✓' : '请手动复制上方文案')
}

async function downloadJournalCard() {
  if (!liveEntry.value || cardBusy.value) return
  cardBusy.value = true
  try {
    const dataUrl = await renderJournalCardCanvas(liveEntry.value)
    cardPreview.value = dataUrl
    downloadDataUrl(dataUrl, `pointatlas-手记-${liveEntry.value.label}.png`)
    toast('已生成并下载拍立得探索手记卡 ✓')
  } catch {
    toast('手记图生成失败，可以直接复制文案发回知乎。')
  } finally {
    cardBusy.value = false
  }
}
</script>

<template>
  <div class="overlay" @click.self="closeOverlay">
    <div v-if="entry" class="h-sheet jnl-detail-sheet" role="dialog" aria-modal="true" aria-labelledby="jnl-detail-title">
      <div class="h-sheet-head">
        <div class="tsheet-title-row">
          <h2 id="jnl-detail-title">{{ entry.label }}</h2>
          <span v-if="entry.fromTreasure" class="jnl-treasure-stamp">藏宝图打卡</span>
        </div>
        <button type="button" class="x" aria-label="关闭" @click="closeOverlay">×</button>
      </div>

      <div class="h-sheet-body">
        <!-- 拍立得大抬头 -->
        <div class="jnl-detail-hero">
          <div class="jnl-detail-photo">
            <img v-if="entry.photo" :src="entry.photo" :alt="entry.label" />
            <StampArt v-else :label="entry.label" :planet="planet?.id || ''" :thumb="entry.thumb" />
          </div>
          <div class="stamp-hero-text">
            <div class="tsheet-tags">
              <span v-if="planet" class="tag">{{ planet.name.replace(/星球$/, '') }}</span>
              <span v-if="entry.scene" class="jnl-scene-badge">📍 {{ entry.scene }}</span>
            </div>
            <p class="stage-line">
              <span class="stage-dot" aria-hidden="true">
                <i v-for="(s, i) in STAGES" :key="s" :class="{ on: i <= stageIndex }"></i>
              </span>
              {{ STAGE_LABEL[entry.stage] }}
            </p>
            <p class="muted">记录于 {{ formatAgo(entry.ts) }} · {{ nextReview }}</p>
            <p v-if="entry.due_at" class="muted">
              已回访 {{ entry.reviews }} 次 · 下次回访：{{ formatDay(entry.due_at) }}
            </p>
          </div>
        </div>

        <!-- 板块 1：我的发现小记（可编辑 + 心情贴纸） -->
        <section class="panel jnl-note-editor">
          <p class="panel-label">我的发现小记（随时补充孩子的话）</p>
          <div class="jnl-mood-row" role="group" aria-label="选择心情贴纸">
            <button
              v-for="m in JOURNAL_MOODS"
              :key="m.id"
              type="button"
              class="jnl-mood-btn"
              :aria-pressed="mood === m.id"
              @click="mood = mood === m.id ? '' : m.id"
            >
              {{ m.label }}
            </button>
          </div>
          <input
            v-model="scene"
            type="text"
            class="tmap-input"
            maxlength="40"
            placeholder="在哪发现的？（例如：公园凉亭、小区楼下…）"
          />
          <textarea
            v-model="myNote"
            class="tmap-textarea"
            rows="2"
            maxlength="180"
            placeholder="记一句孩子当时的发现、感受或冒出的新问题…"
            aria-label="我的发现感言"
          ></textarea>
          <div class="jnl-editor-foot">
            <span class="muted">只保存在本机浏览器，保护孩子隐私。</span>
            <button type="button" class="duo-3d-btn is-blue" @click="persistNote">保存笔记</button>
          </div>
        </section>

        <!-- 板块 2：那天聊了什么 -->
        <section v-if="entry.summary || entry.questions?.length || fact" class="panel">
          <p class="panel-label">那天刘看山讲了什么</p>
          <p v-if="entry.summary" class="jnl-detail-summary">{{ entry.summary }}</p>
          <p v-else-if="fact" class="jnl-detail-summary">{{ fact }}</p>
          <ul v-if="entry.questions?.length" class="jnl-q-list">
            <li v-for="q in entry.questions" :key="q"><i>问</i> {{ q }}</li>
          </ul>
        </section>

        <!-- 板块 3：知乎原帖出处 + 顺藤摸瓜延伸阅读 -->
        <section class="panel tsheet-zhihu">
          <p class="panel-label"><i>知</i> 知乎原帖与延伸阅读</p>
          <div v-if="hasZhihu" class="source">
            <strong class="tsheet-zhihu-title">{{ entry.title || '知乎真实科普内容' }}</strong>
            <span class="byline">知乎答主 · @{{ entry.author || '知乎社区' }}</span>
            <p v-if="entry.excerpt" class="tsheet-excerpt">“{{ entry.excerpt }}”</p>
            <p v-if="entry.url" class="excerpt">
              <a :href="entry.url" target="_blank" rel="noopener noreferrer">去知乎读完整原帖 ↗</a>
            </p>
          </div>
          <div v-else class="jnl-no-zhihu">
            <p class="muted">这篇发现当时由小百科伴读，尚未关联知乎原帖。</p>
            <button type="button" class="h-chip" @click="sendJournalToBounty(entry)">
              收入藏宝图 · 向知乎征集答案 →
            </button>
          </div>

          <!-- 顺藤摸瓜：从知乎拉 2–3 篇不同角度的延伸好帖 -->
          <div class="jnl-related-area">
            <button
              type="button"
              class="h-chip is-blue"
              :disabled="state.journalRelatedBusy"
              @click="loadRelatedZhihu(entry)"
            >
              {{ state.journalRelatedBusy ? '正在知乎找延伸好帖…' : '知 · 去知乎再多看几篇延伸好帖' }}
            </button>
            <ul v-if="state.journalRelated.length" class="jnl-related-list">
              <li v-for="rel in state.journalRelated" :key="rel.url">
                <a :href="rel.url" target="_blank" rel="noopener noreferrer">
                  <strong>{{ rel.title }} ↗</strong>
                  <small>@{{ rel.author }} · {{ rel.excerpt }}</small>
                </a>
              </li>
            </ul>
          </div>
        </section>

        <!-- 板块 4：3 模式反哺知乎社区 -->
        <section class="panel tsheet-receipt">
          <p class="panel-label"><i>知</i> 把这篇手记分享回知乎社区</p>
          <div class="jnl-share-tabs" role="tablist" aria-label="选择反哺知乎的方式">
            <button type="button" class="jnl-share-tab" :aria-selected="shareMode === 'idea'" @click="shareMode = 'idea'">
              发知乎想法
            </button>
            <button type="button" class="jnl-share-tab" :aria-selected="shareMode === 'homework'" @click="shareMode = 'homework'">
              原帖交作业
            </button>
            <button type="button" class="jnl-share-tab" :aria-selected="shareMode === 'ask'" @click="shareMode = 'ask'">
              带新问发帖
            </button>
          </div>
          <textarea
            class="tmap-textarea"
            rows="4"
            readonly
            :value="shareDraft"
            aria-label="知乎分享文案预览"
          ></textarea>
          <img v-if="cardPreview" :src="cardPreview" alt="拍立得探索手记卡预览" class="tsheet-receipt-preview" />
          <div class="tsheet-inline-actions">
            <button type="button" class="h-chip" @click="copyShareText">复制文案</button>
            <button type="button" class="h-chip" :disabled="cardBusy" @click="downloadJournalCard">
              {{ cardBusy ? '绘图中…' : '下载拍立得手记卡' }}
            </button>
            <a class="h-chip is-blue" :href="shareTargetUrl" target="_blank" rel="noopener noreferrer">
              {{ shareCtaLabel }}
            </a>
          </div>
        </section>

        <!-- 保留花卉图鉴原有图片许可署名 -->
        <section v-if="credit" class="panel">
          <p class="panel-label">图鉴插画来源</p>
          <div class="source">
            <span class="byline">
              {{ credit.species }}
              <template v-if="credit.author"> · {{ credit.author }}</template>
            </span>
            <p class="excerpt">
              许可：<a :href="credit.licenseUrl" target="_blank" rel="noopener noreferrer">{{ credit.license }}</a>
              · <a :href="credit.url" target="_blank" rel="noopener noreferrer">查看原图出处</a>
            </p>
          </div>
        </section>
      </div>

      <div class="h-sheet-foot">
        <button type="button" class="h-pill" @click="closeOverlay">收起</button>
        <button type="button" class="cta" @click="visitJournalEntry(entry)">
          {{ entry.due ? '去回访拍实物' : '再去拍一次' }}
        </button>
      </div>
    </div>
  </div>
</template>
