<script setup>
import { ref, onMounted, onBeforeUnmount } from 'vue'

defineProps({ failed: Boolean, paused: Boolean, checking: Boolean })
const emit = defineEmits(['request-parent', 'sample', 'retry'])
const dialog = ref(null)
onMounted(() => dialog.value?.showModal())
onBeforeUnmount(() => dialog.value?.close())
</script>

<template>
  <dialog ref="dialog" class="moderation-gate" role="alertdialog" aria-modal="true"
    aria-labelledby="mg-title" aria-describedby="mg-desc" @cancel.prevent @keydown.esc.prevent.stop>
    <section class="mg-card">
      <span class="mg-badge" aria-hidden="true">知</span>
      <p class="mg-kicker">内容安全提醒</p>
      <h2 id="mg-title">{{ paused ? '探索暂停了一下' : '请家长来帮忙' }}</h2>
      <p id="mg-desc" v-if="failed">示例暂时打不开，请家长检查一下服务，或稍后再试。</p>
      <p id="mg-desc" v-else-if="paused">暂时连不上内容安全服务。照片和之前的对话还在，连接恢复后可以接着问。</p>
      <p id="mg-desc" v-else>暂时连不上内容安全服务。你可以先听屋脊兽的故事。要拍照或提问，请家长先确认。</p>
      <button type="button" class="mg-action" autofocus :disabled="checking" @click="emit('retry')">{{ checking ? '正在检查连接…' : '重新检查连接' }}</button>
      <button type="button" class="mg-action" @click="emit('sample')">{{ failed ? '重试示例' : '体验屋脊兽示例' }}</button>
      <button type="button" class="mg-action mg-parent" @click="emit('request-parent')">请家长切换到家长模式</button>
    </section>
  </dialog>
</template>

<style scoped>
.moderation-gate {
  position: fixed;
  inset: 0;
  width: min(440px, calc(100% - 32px));
  max-height: calc(100dvh - 32px);
  overflow: auto;
  overscroll-behavior: contain;
  margin: auto;
  padding: 0;
  border: none;
  border-radius: 24px;
  background: var(--result-paper, #fff);
  box-shadow: 0 12px 46px #235b9a14, 0 0 0 1px var(--atlas-rule);
}
.moderation-gate::backdrop { background: var(--atlas-grid), var(--atlas-page); }
.mg-card {
  width: min(440px, 100%);
  padding: 28px 26px 24px;
  border-radius: 24px;
  background: var(--result-paper, #fff);
  color: var(--result-ink, #183659);
  text-align: center;
}
.mg-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 44px;
  height: 44px;
  border-radius: 12px;
  background: var(--result-blue, #1165d5);
  color: #fff;
  font: 700 24px/1 var(--hand, system-ui);
  box-shadow: var(--atlas-lift);
}
.mg-kicker {
  margin: 14px 0 4px;
  color: #30629a;
  font: 600 13px/1.4 var(--body, system-ui);
  letter-spacing: .08em;
}
.mg-card h2 {
  margin: 0;
  font: 700 clamp(21px, 5vw, 25px)/1.3 var(--hand, system-ui);
  color: var(--result-ink, #183659);
}
.mg-card p:not(.mg-kicker) {
  margin: 12px auto 20px;
  max-width: 340px;
  color: #42617e;
  font: 400 15px/1.75 var(--body, system-ui);
}
.mg-action {
  width: 100%;
  min-height: 48px;
  padding: 0 18px;
  border: 0;
  border-radius: 999px;
  background: var(--atlas-blue);
  color: #fff;
  font: 700 15px/1 var(--body, system-ui);
  cursor: pointer;
  box-shadow: 0 4px 12px #0066f520;
}
.mg-action:hover { background: #0956be; }
.mg-action:active { transform: translateY(2px); box-shadow: none; }
.mg-action:focus-visible { outline: 3px solid var(--result-blue, #1165d5); outline-offset: 3px; }
.mg-action.mg-parent { margin-top: 12px; background: #eaf3ff; color: #1458a3; box-shadow: none; }
.mg-action.mg-parent:hover { background: #dbeaff; }
@media (max-height: 480px) {
  .mg-card { padding: 16px 20px; }
  .mg-badge, .mg-kicker { display: none; }
  .mg-card p:not(.mg-kicker) { margin: 6px auto 10px; }
}
</style>
