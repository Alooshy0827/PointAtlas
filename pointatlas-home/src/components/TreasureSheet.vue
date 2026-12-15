<script setup>
// 宝藏线索卡弹窗：展示真实知乎原帖线索、出门观察任务、实地回执卡（反哺答主）与迷雾悬赏发问。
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
import { useEscape } from '../lib/useEscape.js'
import {
  buildReceiptText,
  buildBountyText,
  renderReceiptCanvas,
  downloadDataUrl,
  copyText
} from '../lib/treasure-share.js'
import { recommendTreasure, personaGrowthMeta } from '../lib/memory-treasure.js'
import StampArt from './StampArt.vue'
import SourceSticker from './SourceSticker.vue'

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
  return url.startsWith('https://') ? url : 'https://www.zhihu.com/'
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
  receiptPreview.value = ''
})

async function copyReceipt() {
  const ok = await copyText(receiptText.value)
  toast(ok ? '已复制实地回执文案，去原帖评论区交作业吧 ✓' : '请手动复制上方文案')
}

async function copyBounty() {
  const ok = await copyText(bountyText.value)
  toast(ok ? '已复制知乎征集问题文案 ✓' : '请手动复制上方文案')
}

async function downloadReceipt() {
  if (!item.value || receiptBusy.value) return
  receiptBusy.value = true
  try {
    const dataUrl = await renderReceiptCanvas(item.value, progress.value, childNote.value)
    receiptPreview.value = dataUrl
    downloadDataUrl(dataUrl, `pointatlas-实地回执-${item.value.target}.png`)
    toast('已生成并下载手绘实地回执卡 ✓')
  } catch {
    toast('回执图片合成失败，可以直接复制文案发回知乎。')
  } finally {
    receiptBusy.value = false
  }
}

async function retryBounty() {
  if (!item.value || bountyBusy.value) return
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
              实景打卡：{{ formatAgo(progress.foundAt) }} · 识别为「{{ progress.label || item.target }}」
            </p>
            <p v-else class="muted">
              拍到实物并点选识别，即可点亮这处藏宝坐标。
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
          <p class="panel-label">? 迷雾悬赏 · 向知乎社区征集线索</p>
          <p class="muted">
            知乎上暂未匹配到适合小朋友的详细科普。拍下实物后，带家长一起去知乎发问征集答主解谜吧！
          </p>
          <div data-parent-only>
            <textarea
              class="tmap-textarea"
              rows="3"
              readonly
              :value="bountyText"
              aria-label="知乎征集问题文案"
            ></textarea>
            <div class="tsheet-inline-actions">
              <button type="button" class="h-chip" @click="copyBounty">复制提问文案</button>
              <a class="h-chip is-blue" href="https://www.zhihu.com/" target="_blank" rel="noopener noreferrer">
                去知乎发问 ↗
              </a>
              <button type="button" class="h-chip" :disabled="bountyBusy" @click="retryBounty">
                {{ bountyBusy ? '检索中…' : '刷新查新回答' }}
              </button>
            </div>
          </div>
        </section>

        <section v-else class="panel">
          <p class="panel-label">知乎原帖线索</p>
          <p class="muted">当前暂未拉取到在线知乎原帖，可先按下方线索出门探索。</p>
          <div class="tsheet-inline-actions">
            <button type="button" class="h-chip" :disabled="state.treasureBusy" @click="loadTreasureMap(true)">
              {{ state.treasureBusy ? '拉取中…' : '重试拉取知乎原帖' }}
            </button>
          </div>
        </section>
        </div>

        <!-- 右栏：出门实地验证（去哪找 / 怎么看 / 刘看山引语 / 记忆联结）与已点亮后的回执卡 -->
        <div class="tsheet-col is-right">
        <!-- 板块 2：根据知乎原帖发起的出门实地验证任务 -->
        <section class="panel tsheet-mission">
          <p class="panel-label">出门实地验证「{{ item.target }}」</p>
          <ul class="tsheet-clues">
            <li><b>去哪找</b><span>{{ item.where_to_find }}</span></li>
            <li><b>怎么看</b><span>{{ item.spot_tip }}</span></li>
          </ul>
          <p class="tsheet-fox">刘看山：{{ item.mission_prompt }}</p>
          <p v-if="!found && memoryReason && state.userMode !== 'child'" class="tsheet-memory-note">★ 记忆联结：{{ memoryReason }}</p>
        </section>

        <!-- 板块 3：已点亮后专属 — 知乎实地回执卡（反哺原帖答主） -->
        <section v-if="found" class="panel tsheet-receipt" data-parent-only>
          <p class="panel-label"><i>知</i> 实地寻宝回执卡 · 反哺原帖答主</p>
          <p class="muted">
            把孩子在现实中拍到的发现或冒出的新问题写下来，家长确认后去原帖评论区给答主交作业！
          </p>
          <input
            v-model="childNote"
            type="text"
            class="tmap-input"
            maxlength="80"
            placeholder="补充一句孩子的现场发现或新问题（可选）…"
          />
          <textarea
            class="tmap-textarea"
            rows="3"
            readonly
            :value="receiptText"
            aria-label="知乎实地回执文案"
          ></textarea>
          <img v-if="receiptPreview" :src="receiptPreview" alt="实地回执卡预览" class="tsheet-receipt-preview" />
          <div class="tsheet-inline-actions">
            <button type="button" class="h-chip" @click="copyReceipt">复制回执文案</button>
            <button type="button" class="h-chip" :disabled="receiptBusy" @click="downloadReceipt">
              {{ receiptBusy ? '绘图中…' : '下载手绘回执卡' }}
            </button>
            <a class="h-chip is-blue" :href="zhihuTargetUrl" target="_blank" rel="noopener noreferrer">
              {{ item.zhihu_ready ? '去原帖交作业 ↗' : '去知乎分享 ↗' }}
            </a>
          </div>
        </section>
        </div>
      </div>

      <div class="h-sheet-foot">
        <button v-if="isActive" type="button" class="h-pill" @click="cancelQuest">取消任务</button>
        <button v-else type="button" class="h-pill" @click="closeOverlay">收起</button>
        <button type="button" class="cta" @click="goExploreNow">
          <template v-if="found">再去拍一张对比</template>
          <template v-else-if="isActive">继续去拍</template>
          <template v-else>领任务，出发去拍！</template>
        </button>
      </div>
    </div>
  </div>
</template>
