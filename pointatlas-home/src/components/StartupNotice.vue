<script setup>
const demoVideo = new URL('demo/pointatlas.mp4', document.baseURI).href
defineProps({
  issue: String,
  checking: Boolean,
  canPlay: Boolean,
  showAction: { type: Boolean, default: true },
  onPhoto: Boolean,
  live: Boolean
})
defineEmits(['check', 'show', 'close'])
</script>

<template>
  <div class="startup-notice" :class="{ 'on-photo': onPhoto, 'on-video': live }">
    <div class="startup-copy" role="status">
      <strong>{{ issue }}</strong>
      <span v-if="canPlay">用示例图也能点选、追问、看出处。</span>
      <span v-else>可以先看照片，稍后再试。</span>
    </div>
    <div class="startup-actions">
      <button v-if="showAction && (canPlay || !onPhoto)" type="button" class="show-photo" @click="$emit('show')">
        <svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="4" width="18" height="16" rx="3"/><circle cx="8.5" cy="9" r="1.5"/><path d="m4 17 4-4 3 3 5-5 5 5"/></svg>
        查看示例图
      </button>
      <button type="button" class="check-again" :disabled="checking" @click="$emit('check')">
        {{ checking ? '检查中…' : '重新检查' }}
      </button>
      <a v-if="showAction" class="show-demo" data-parent-only :href="demoVideo" target="_blank"
        rel="noopener noreferrer" aria-label="在新标签页看演示视频">看演示视频</a>
    </div>
    <button v-if="live" type="button" class="close-notice" aria-label="收起自检提示" @click="$emit('close')">×</button>
  </div>
</template>

<style scoped>
.startup-notice {
  display: flex; align-items: center; gap: 18px;
  max-width: 100%; padding: 13px 16px;
  border: 1px solid var(--atlas-rule); border-radius: 19px; box-shadow: var(--atlas-lift);
  background: #fff; color: var(--atlas-ink);
  font: 400 15px/1.55 var(--body, system-ui), sans-serif;
  text-align: left;
}
.startup-copy { flex: 1; min-width: 0; }
.startup-copy strong { font: 650 16px/1.55 var(--body, system-ui), sans-serif; color: var(--atlas-ink); }
.startup-copy strong::before {
  content: '!'; display: inline-grid; place-items: center; width: 18px; height: 18px;
  background: #ffd46b; color: #664109;
  font: 750 14px/1 system-ui; border-radius: 50%; margin-right: 7px;
}
.startup-copy span { display: block; color: var(--atlas-body); margin-top: 2px; }
.startup-actions { display: flex; align-items: center; flex-wrap: wrap; justify-content: center; gap: 4px 12px; }
.startup-notice :is(button, .show-demo) {
  display: inline-flex; align-items: center; justify-content: center; gap: 6px;
  min-height: 44px; cursor: pointer; border: 0; border-radius: 22px;
  font: 600 14px/1.3 var(--body, system-ui), sans-serif;
  color: #425974; padding: 0 3px; background: none; white-space: nowrap;
}
.startup-notice :is(button, .show-demo):focus-visible { outline: 3px solid #1468d7; outline-offset: 3px; }
.startup-notice .show-demo { text-decoration: none; color: var(--atlas-blue); }
.startup-notice .show-demo:hover { text-decoration: underline; }
.startup-notice .show-photo { background: #1467d3; color: #fff; padding: 0 15px; font-size: 15px; }
.startup-notice .show-photo:hover { background: #0d54ad; }
.startup-notice .show-photo svg {
  width: 19px; height: 19px; fill: none; stroke: currentColor; stroke-width: 1.85;
  stroke-linecap: round; stroke-linejoin: round;
}
.startup-notice .check-again:hover { text-decoration: underline; }
.startup-notice .check-again:disabled { cursor: wait; }
.startup-notice .close-notice { min-width: 40px; font-size: 22px; }
.startup-notice.on-photo {
  flex-direction: column; align-items: flex-start; gap: 8px; padding: 12px 15px;
  margin-top: 18px;
}
.startup-notice.on-video {
  position: absolute; top: calc(88px + env(safe-area-inset-top)); left: 50%;
  transform: translateX(-50%); width: max-content; max-width: calc(100% - 28px);
  z-index: 2; box-shadow: 0 6px 22px #0002;
}
@media (max-width: 680px) {
  .startup-notice, .startup-notice.on-photo { flex-direction: column; gap: 6px; align-items: center; text-align: center; }
  .startup-notice { padding: 11px 14px; }
  .startup-notice.on-video { padding-inline: 30px; }
  .startup-notice .close-notice { position: absolute; top: 0; right: 0; }
  .startup-copy strong { font-size: 15px; }
  .startup-copy span { font-size: 14px; }
}
</style>
