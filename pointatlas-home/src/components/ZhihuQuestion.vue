<script setup>
import { computed, nextTick, onBeforeUnmount, ref } from 'vue'
import { state } from '../store/home.js'
import { discoverTreasure } from '../lib/api.js'
import { copyText } from '../lib/treasure-share.js'
import { questionUrl, matchAnswer, readThread, saveThread, removeThread } from '../lib/zhihu-thread.js'

// 父组件以手记名或关卡 ID 作为 Vue key，翻页即销毁旧查询及草稿。
const props = defineProps({
  record: { type: String, required: true },
  draft: { type: String, required: true },
  expanded: Boolean
})
const journal = props.record.startsWith('journal:')
const target = journal ? '手记' : '关卡'
const thread = ref(readThread(props.record))
const open = ref(props.expanded)
const field = ref(null)
const url = ref('')
const status = ref('')
const busy = ref(false)
const removing = ref(false)
const candidate = ref(null)
const heading = computed(() => {
  if (!thread.value) return '向知乎提问 · 关联回答'
  const count = thread.value.answers.length
  return count ? '知乎问题 · 已存 ' + count + ' 条回答' : '已关联知乎问题 · 查回答'
})
let request
const allowed = () => state.userMode === 'parent' && state.overlayShown === (journal ? 'journal' : 'treasure')

async function focusLink() {
  open.value = true
  await nextTick()
  field.value?.focus()
  field.value?.scrollIntoView({ block: 'center' })
}
defineExpose({ focusLink })

async function copyDraft() {
  if (!allowed()) return
  const ok = await copyText(props.draft)
  status.value = ok ? '已复制草稿，请核对隐私后到知乎手动发布。' : '请长按或选中上方草稿复制。'
}

function persist(question, answer = null) {
  if (!allowed()) return
  if (!question) {
    status.value = '请粘贴完整的知乎问题链接，格式如 https://www.zhihu.com/question/123。'
    return
  }
  const saved = saveThread(props.record, question, answer)
  thread.value = readThread(props.record)
  if (!saved) {
    status.value = '未能保存，请检查本机存储空间或重新打开这篇记录。'
    return
  }
  url.value = ''
  candidate.value = null
  status.value = answer ? '已保存到本机，原讲解出处保持不变。' : '问题链接已保存在本机。可以手动查询回答了。'
}

function unlink() {
  if (!allowed()) return
  const removed = removeThread(props.record, thread.value.question)
  removing.value = false
  candidate.value = null
  thread.value = readThread(props.record)
  status.value = removed ? '已解除本机关联，知乎上的内容保持不变。' : '解除失败，请重新打开后再试。'
}

async function lookup() {
  if (!allowed() || !thread.value || busy.value) return
  candidate.value = null
  if (navigator.onLine === false) {
    status.value = '当前离线，已存内容仍可查看。联网后再试。'
    return
  }
  busy.value = true
  status.value = '正在按问题链接查找回答…'
  const controller = new AbortController()
  request = controller
  const timeout = setTimeout(() => controller.abort(), 15000)
  const { question, answers } = thread.value
  try {
    // 不走新建关卡路径，且只提交去除跟踪参数的问题 URL。
    const data = await discoverTreasure({ query: question }, controller.signal)
    if (!allowed() || controller.signal.aborted) return
    const answer = matchAnswer(question, data)
    if (!answer) status.value = '暂未取得可核对的回答。可以稍后再查，或打开原问题查看。'
    else if (answers.some(item => item.url === answer.url)) status.value = '这次匹配到的回答已保存。打开原问题可查看其他回答。'
    else {
      candidate.value = answer
      status.value = '匹配到一条未保存的回答，请先核对原文。'
    }
  } catch {
    status.value = '这次未能完成查询，请稍后再试。已存内容不受影响。'
  } finally {
    clearTimeout(timeout)
    busy.value = false
    request = null
  }
}

onBeforeUnmount(() => request?.abort())
</script>

<template>
  <section v-if="state.userMode === 'parent'" class="zh-thread" data-parent-only>
    <button type="button" class="zh-heading" :aria-expanded="open" @click="open = !open">
      <span aria-hidden="true">知</span>{{ heading }}<span aria-hidden="true">{{ open ? '⌃' : '⌄' }}</span>
    </button>
    <div v-if="open" class="zh-body">
      <template v-if="!thread">
        <p>核对草稿，删去姓名、地点等隐私，再到知乎手动发布。</p>
        <textarea :value="draft" rows="3" readonly aria-label="知乎提问草稿"></textarea>
        <div class="zh-actions">
          <button type="button" @click="copyDraft">复制提问草稿</button>
          <a href="https://www.zhihu.com/" target="_blank" rel="noopener noreferrer">去知乎提问 ↗</a>
        </div>
        <form @submit.prevent="persist(questionUrl(url))">
          <label>已发布？把问题链接存到{{ target }}
            <input ref="field" v-model="url" type="url" inputmode="url" maxlength="2048"
              placeholder="https://www.zhihu.com/question/…" autocomplete="off" required />
          </label>
          <button type="submit" class="primary" :disabled="!url.trim()">保存问题链接</button>
        </form>
      </template>
      <template v-else>
        <a ref="field" :href="thread.question" target="_blank" rel="noopener noreferrer">
          查看知乎问题 #{{ thread.question.split('/').pop() }} ↗
        </a>
        <p>每次最多匹配一条同题回答。全部回答请看知乎原问题。</p>
        <div v-if="!removing" class="zh-actions">
          <button type="button" class="primary" :disabled="busy" @click="lookup">{{ busy ? '查询中…' : '查询新回答' }}</button>
          <button type="button" :disabled="busy" @click="removing = true">解除关联</button>
        </div>
        <div v-else class="zh-actions">
          <p>移除本机的链接和已存回答？</p>
          <button type="button" @click="removing = false">保留</button>
          <button type="button" @click="unlink">确认移除</button>
        </div>
      </template>
      <p v-if="status" role="status">{{ status }}</p>
      <template v-if="thread">
        <article v-for="item of (candidate ? [candidate, ...thread.answers] : thread.answers)" :key="item.url">
          <small>{{ item === candidate ? '待核对' : '本机已存' }} · 知乎答主 @{{ item.author }}</small>
          <strong>{{ item.title }}</strong>
          <p>{{ item.excerpt }}</p>
          <div class="zh-actions">
            <a :href="item.url" target="_blank" rel="noopener noreferrer">查看回答 ↗</a>
            <button v-if="item === candidate && !removing" type="button" class="primary" @click="persist(thread.question, item)">
              保存到{{ target }}
            </button>
          </div>
        </article>
      </template>
    </div>
  </section>
</template>

<style scoped>
.zh-thread {
  min-width: 0;
  color: var(--atlas-ink);
  background: var(--atlas-wash);
  border: 1px solid var(--atlas-rule);
  border-radius: 16px;
  font-size: 15px;
  line-height: 1.55;
  overflow-wrap: anywhere;
}
.zh-thread button, .zh-thread a { color: var(--atlas-blue); font: inherit; font-weight: 700; cursor: pointer; }
.zh-heading {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 11px 13px;
  min-height: 48px;
  background: none;
  border: 0;
  text-align: left;
}
.zh-heading span:first-child { background: var(--atlas-blue); color: white; border-radius: 6px; padding: 0 4px; }
.zh-heading span:last-child { margin-left: auto; }
.zh-body, .zh-body form, .zh-body article { display: grid; grid-template-columns: minmax(0, 1fr); gap: 9px; }
.zh-body { padding: 0 13px 13px; }
.zh-body p, .zh-body small { margin: 0; color: var(--atlas-body); font-size: 14px; }
.zh-body p[role=status] { color: var(--atlas-ink); }
.zh-body form { border-top: 1px solid var(--atlas-rule); padding-top: 12px; }
.zh-body article, .zh-body input, .zh-body textarea {
  box-sizing: border-box;
  width: 100%;
  padding: 10px;
  font: inherit;
  color: inherit;
  background: white;
  border-radius: 12px;
  border: 1px solid var(--atlas-rule);
  resize: vertical;
}
.zh-body input { margin-top: 6px; font-size: 16px; }
.zh-actions { display: flex; align-items: center; gap: 8px 12px; flex-wrap: wrap; }
.zh-body button {
  justify-self: start;
  padding: 8px 14px;
  min-height: 44px;
  border: 1px solid var(--atlas-rule);
  background: white;
  border-radius: 24px;
}
.zh-body a { padding: 7px 0; text-decoration: none; }
.zh-body a:hover { text-decoration: underline; }
.zh-body button.primary { background: var(--atlas-blue); color: white; }
.zh-body button:disabled { opacity: .55; cursor: default; }
</style>
