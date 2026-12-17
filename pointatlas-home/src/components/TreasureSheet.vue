<script setup>
// 宝藏线索卡弹窗：知乎原帖线索、照片观察任务、发现回执和提问草稿。
import { ref, computed, watch } from 'vue'
import {
  state,
  closeOverlay,
  startQuest,
  cancelQuest,
  loadTreasureMap,
  refreshSingleBounty,
  removeCustomTreasure,
  isTreasureFound,
  treasureFoundInfo,
  openPage,
  toast
} from '../store/home.js'
import { formatAgo } from '../lib/format.js'
import { zhihuPostUrl } from '../lib/api.js'
import { EXPLORE_ASSET_BASE } from '../config.js'
import { useEscape } from '../lib/useEscape.js'
import {
  discoveryLabel,
  buildReceiptText,
  buildBountyText,
  renderReceiptCanvas,
  downloadDataUrl,
  copyText
} from '../lib/treasure-share.js'
import { recommendTreasure, personaGrowthMeta } from '../lib/memory-treasure.js'
import StampArt from './StampArt.vue'
import SourceSticker from './SourceSticker.vue'
import ZhihuQuestion from './ZhihuQuestion.vue'

const childNote = ref('')
const receiptBusy = ref(false)
const receiptPreview = ref('')
const bountyBusy = ref(false)

useEscape(closeOverlay)

const item = computed(() => state.activeTreasure)
const found = computed(() => (item.value ? isTreasureFound(item.value) : false))
const progress = computed(() => (item.value ? treasureFoundInfo(item.value) : null))
const isActive = computed(() => !!item.value && state.activeQuest?.id === item.value.id)
const routeInfo = computed(() => {
  if (!item.value) return null
  if (item.value.route_id === 'custom') return { name: '我挖的宝藏', color: '#c98b6b' }
  return state.treasureRoutes.find(r => r.id === item.value.route_id) || null
})
const stars = computed(() => '★'.repeat(Math.max(1, Math.min(3, Number(item.value?.difficulty) || 1))))
const zhihuTargetUrl = computed(() => {
  const url = item.value?.zhihu_url || progress.value?.url || ''
  return zhihuPostUrl(url)
})
const receiptText = computed(() => (item.value ? buildReceiptText(item.value, progress.value, childNote.value) : ''))
const bountyText = computed(() => (item.value ? buildBountyText(item.value, childNote.value) : ''))
const growthMeta = computed(() => (item.value ? personaGrowthMeta(item.value.route_id, item.value.planet) : null))
const memoryReason = computed(() => {
  if (!item.value) return ''
  const rec = recommendTreasure([item.value], {}, state.memory, state.atlas)
  return rec?.item?.id === item.value.id ? rec.reason : ''
})

watch(item, () => {
  childNote.value = ''
})

watch([item, progress, childNote], () => {
  receiptPreview.value = ''
})

async function copyReceipt() {
  const ok = await copyText(receiptText.value)
  toast(ok ? '已复制发现回执，分享前请先检查内容 ✓' : '请手动复制上方文案')
}

async function downloadReceipt() {
  if (!item.value || !progress.value || receiptBusy.value) return
  const target = item.value
  const record = progress.value
  const note = childNote.value
  receiptBusy.value = true
  try {
    const dataUrl = await renderReceiptCanvas(target, record, note)
    if (!dataUrl || item.value !== target || progress.value !== record || note !== childNote.value) return
    receiptPreview.value = dataUrl
    downloadDataUrl(dataUrl, `pointatlas-发现回执-${target.target}.png`)
    toast('已生成发现回执卡，分享前请检查照片和文字 ✓')
  } catch {
    toast('回执图片合成失败，可以直接复制文案发回知乎。')
  } finally {
    receiptBusy.value = false
  }
}

async function retryBounty() {
  if (state.userMode !== 'parent' || !item.value || bountyBusy.value) return
  bountyBusy.value = true
  try {
    await refreshSingleBounty(item.value)
  } finally {
    bountyBusy.value = false
  }
}

function goExploreNow() {
  if (!item.value) return
  if (isActive.value) {
    closeOverlay()
    openPage('explore')
    return
  }
  startQuest(item.value)
}

function deleteCustom() {
  if (!item.value?.custom) return
  removeCustomTreasure(item.value.id)
  closeOverlay()
}
</script>

<template>
  <div class="overlay" @click.self="closeOverlay">
    <div v-if="item" class="h-sheet tsheet" role="dialog" aria-modal="true" aria-labelledby="treasure-title">
      <div class="h-sheet-head">
        <div class="tsheet-title-row">
          <h2 id="treasure-title">{{ item.target }}</h2>
          <span v-if="found" class="tmap-badge is-found">已点亮</span>
          <span v-else-if="isActive" class="tmap-badge is-quest">寻找中</span>
          <span v-else-if="item.bounty" class="tmap-badge is-bounty">迷雾悬赏</span>
        </div>
        <button type="button" class="x" aria-label="关闭" @click="closeOverlay">×</button>
      </div>

      <div class="h-sheet-body tsheet-body">
        <!-- 左栏：邮票图 + 标签 + 提示语 + 知乎原帖来源卡（电脑端 ≥900px 与右栏并排，手机端仍是上下结构） -->
        <div class="tsheet-col is-left">
        <!-- 顶部宝藏名片 -->
        <div class="stamp-hero">
          <StampArt :label="item.target" :planet="item.planet || ''" :thumb="progress?.thumb || ''" />
          <div class="stamp-hero-text">
            <div class="tsheet-tags">
              <span v-if="routeInfo" class="tag">{{ routeInfo.name }}</span>
              <span class="tsheet-diff" :title="`寻找难度 ${item.difficulty || 1} 颗星`">难度 {{ stars }}</span>
              <span v-if="!found && growthMeta?.delta && state.userMode !== 'child'" class="tsheet-growth-tag">
                点亮滋养看山 · {{ growthMeta.label }}
              </span>
            </div>
            <p v-if="found && progress" class="muted">
              {{ discoveryLabel(progress) }} · {{ formatAgo(progress.foundAt) }} · 「{{ progress.label || item.target }}」
            </p>
            <p v-else class="muted">
              拍照或选图，点中目标并认出它，就能点亮这一关。
            </p>
            <button v-if="item.custom" type="button" class="tsheet-remove" @click="deleteCustom">
              移出自定义藏宝
            </button>
          </div>
        </div>

        <!-- 板块 1：知乎原帖驱动区（整张卡片的核心来源） -->
        <SourceSticker
          v-if="item.zhihu_ready"
          label="这篇知乎原帖在聊什么？"
          :title="item.zhihu_title"
          :author="item.zhihu_author"
          :url="item.zhihu_url"
          :excerpt="item.zhihu_excerpt"
        />

        <section v-else-if="item.bounty" class="panel tsheet-bounty">
          <p class="panel-label">迷雾悬赏 · 寻找线索</p>
          <p class="muted">
            暂未找到适合这关的科普原帖。可以先和家长一起观察实物。
          </p>
          <div v-if="state.userMode === 'parent'" class="tsheet-inline-actions" data-parent-only>
            <button type="button" class="h-chip" :disabled="bountyBusy" @click="retryBounty">
              {{ bountyBusy ? '检索中…' : '按物品重找科普原帖' }}
            </button>
          </div>
        </section>

        <section v-else class="panel">
          <p class="panel-label">知乎原帖线索</p>
          <p class="muted">暂时没找到知乎原帖，可以先按下方线索观察照片。</p>
          <div class="tsheet-inline-actions">
            <button type="button" class="h-chip" :disabled="state.treasureBusy" @click="loadTreasureMap(true)">
              {{ state.treasureBusy ? '拉取中…' : '重试拉取知乎原帖' }}
            </button>
          </div>
        </section>
        <ZhihuQuestion
          v-if="state.userMode === 'parent'"
          :key="item.id"
          :record="'treasure:' + item.id"
          :draft="bountyText"
          :expanded="!!item.bounty"
        />
        </div>

        <!-- 右栏：观察任务与已点亮后的回执卡 -->
        <div class="tsheet-col is-right">
        <!-- 板块 2：观察任务 -->
        <section class="panel tsheet-mission" aria-labelledby="mission-heading">
          <h3 id="mission-heading"><span>一起观察</span>「{{ item.target }}」</h3>
          <dl class="mission-clues">
            <dt>去哪找</dt>
            <dd>{{ item.where_to_find }}</dd>
            <dt>怎么看</dt>
            <dd>{{ item.spot_tip }}</dd>
          </dl>
          <div class="mission-tip">
            <img :src="EXPLORE_ASSET_BASE + 'kanshan-line-front.png'" alt="" width="34" height="44" />
            <p><strong>刘看山</strong>{{ item.mission_prompt }}</p>
          </div>
          <p v-if="!found && memoryReason && state.userMode !== 'child'" class="mission-memory">
            <span aria-hidden="true">★</span>
            <span><strong>记忆联结</strong>{{ memoryReason }}</span>
          </p>
        </section>

        <!-- 板块 3：照片发现回执 -->
        <section v-if="found" class="panel tsheet-receipt" data-parent-only>
          <p class="panel-label"><i>知</i> 照片发现回执卡</p>
          <p class="muted">
            记下孩子看照片时的发现或问题。请家长检查照片和文字后再决定是否分享。
          </p>
          <input
            v-model="childNote"
            type="text"
            class="tmap-input"
            maxlength="80"
            placeholder="补充一句孩子的发现或新问题（可选）…"
          />
          <textarea
            class="tmap-textarea"
            rows="3"
            readonly
            :value="receiptText"
            aria-label="照片发现回执文案"
          ></textarea>
          <img v-if="receiptPreview" :src="receiptPreview" alt="照片发现回执卡预览" class="tsheet-receipt-preview" />
          <div class="tsheet-inline-actions">
            <button type="button" class="h-chip" @click="copyReceipt">复制回执文案</button>
            <button type="button" class="h-chip" :disabled="receiptBusy" @click="downloadReceipt">
              {{ receiptBusy ? '绘图中…' : '下载手绘回执卡' }}
            </button>
            <a class="h-chip is-blue" :href="zhihuTargetUrl || 'https://www.zhihu.com/'" target="_blank" rel="noopener noreferrer">
              {{ zhihuTargetUrl ? '去看原帖 ↗' : '去知乎分享 ↗' }}
            </a>
          </div>
        </section>
        </div>
      </div>

      <div class="h-sheet-foot">
        <button v-if="isActive" type="button" class="h-pill" @click="cancelQuest">取消任务</button>
        <button v-else type="button" class="h-pill" @click="closeOverlay">收起</button>
        <button type="button" class="cta" @click="goExploreNow">
          <template v-if="found">再找一张对比</template>
          <template v-else-if="isActive">继续找找</template>
          <template v-else>领任务，去找找！</template>
        </button>
      </div>
    </div>
  </div>
</template>

<style scoped>
/* 间距归整组控制，避免通用 .panel p 的边距让线索和提示连在一起。 */
.tsheet-mission {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 18px;
  color: #223f5e;
}
.tsheet-mission h3 {
  margin: 0;
  font: 700 1.1rem/1.5 var(--hand);
  color: #234b76;
}
.tsheet-mission h3 span {
  color: #0b5cbf;
  white-space: nowrap;
  background: linear-gradient(transparent 68%, #ffe189 68% 93%, transparent 93%);
}
.mission-clues {
  display: grid;
  grid-template-columns: max-content minmax(0, 1fr);
  align-items: start;
  gap: 14px;
  margin: 0;
}
.mission-clues dt {
  padding: 3px 10px;
  border-radius: 8px 10px 7px 9px;
  background: #def0df;
  color: #265b56;
  font: 700 .9rem/1.5 var(--hand);
}
.mission-clues dd {
  margin: 0;
  font: 400 max(16px, .94rem)/1.65 var(--body);
  text-wrap: pretty;
}
.mission-tip {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  align-items: start;
  gap: 12px;
  padding: 14px 16px;
  border-radius: 12px 16px 14px 12px;
  background: #fff0bd;
  color: #55411b;
}
.mission-tip img { object-fit: contain; }
.mission-tip p {
  margin: 0;
  font: 400 .94rem/1.7 var(--body);
}
.mission-tip strong {
  display: block;
  margin-bottom: 4px;
  color: #80560f;
  font: 700 1rem/1.4 var(--hand);
}
.mission-memory {
  display: flex;
  align-items: baseline;
  gap: 7px;
  color: #53657a;
  font: 400 .875rem/1.65 var(--body);
}
.mission-memory > span:first-child { color: #b27119; }
.mission-memory strong { margin-right: .6em; color: #784c2e; }
@media (min-width: 900px) and (max-height: 700px) {
  .tsheet-mission { gap: 14px; }
  .mission-clues { gap: 10px 12px; }
  .mission-tip { padding-block: 12px; }
  .mission-tip strong { display: inline; margin-right: .6em; }
}
@media (max-width: 480px) {
  .tsheet-mission { gap: 16px; }
  .mission-clues { gap: 12px 10px; }
  .mission-clues dt { padding-inline: 7px; }
  .mission-tip { display: block; padding: 12px 14px; }
  .mission-tip img { float: left; width: 24px; height: 30px; margin-right: 8px; }
  .mission-tip strong { line-height: 30px; margin-bottom: 8px; }
}
</style>
