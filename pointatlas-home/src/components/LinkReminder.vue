<script setup>
// 儿童模式点到知乎原文/外链：只提醒需要先切家长模式，不跳转也不直接弹家长确认框。
import { ref, onMounted, onBeforeUnmount } from 'vue'
import { dismissLinkReminder } from '../store/home.js'
import { useEscape } from '../lib/useEscape.js'

const dialog = ref(null)
onMounted(() => dialog.value.showModal())
onBeforeUnmount(() => dialog.value?.close())
useEscape(dismissLinkReminder)
</script>

<template>
  <dialog
    ref="dialog"
    class="gate link-dialog"
    role="alertdialog"
    aria-modal="true"
    aria-labelledby="link-reminder-title"
    aria-describedby="link-reminder-note"
    @cancel.prevent="dismissLinkReminder"
  >
    <div class="gate-card">
      <strong class="gate-title" id="link-reminder-title">儿童模式提醒</strong>
      <p class="gate-note" id="link-reminder-note">当前处于儿童模式，请点击右上角模式按钮，切换到家长模式后再打开链接。</p>
      <div class="link-confirm-actions">
        <button type="button" class="onb-ok" @click="dismissLinkReminder">知道了</button>
      </div>
    </div>
  </dialog>
</template>
