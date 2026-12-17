<script setup>
import { computed, ref, defineAsyncComponent, onMounted, onBeforeUnmount } from 'vue'
import {
  state,
  boot,
  settleOverlay,
  unlockParentMode,
  closeParentGate,
  askExternal,
  showChildLinkReminder,
  finishModeSwitch,
  toggleUserMode
} from './store/home.js'
import ExploreStage from './components/ExploreStage.vue'
import TopBar from './components/TopBar.vue'
import MessageStack from './components/MessageStack.vue'
import CardSheet from './components/CardSheet.vue'
import QuestBanner from './components/QuestBanner.vue'
import SettingsDialog from './components/SettingsDialog.vue'
import OnboardingOverlay from './components/OnboardingOverlay.vue'
import ParentGate from './components/ParentGate.vue'
import LinkConfirm from './components/LinkConfirm.vue'
import LinkReminder from './components/LinkReminder.vue'
import KidRestReminder from './components/KidRestReminder.vue'
import ModeSwitchOverlay from './components/ModeSwitchOverlay.vue'
import ModerationGate from './components/ModerationGate.vue'

// 重页面与条件弹层只在真正打开时加载，避免把首屏包体一次拉满。
const JournalPage = defineAsyncComponent(() => import('./components/JournalPage.vue'))
const TreasureMapPage = defineAsyncComponent(() => import('./components/TreasureMapPage.vue'))
const TopicOverlay = defineAsyncComponent(() => import('./components/TopicOverlay.vue'))
const JournalDetail = defineAsyncComponent(() => import('./components/JournalDetail.vue'))
const TreasureSheet = defineAsyncComponent(() => import('./components/TreasureSheet.vue'))

const stage = ref(null)
const limited = computed(() => state.page === 'explore' && state.userMode === 'child' && state.moderation !== 'ready')
const prompt = computed(() => limited.value && state.moderation === 'offline'
  && !state.exampleOnly && !state.parentGate && !state.modeSwitch)

onMounted(boot)

// 所有离开本站的 HTTP(S) 链接（知乎原文/答主外链及第三方外链）统一按模式处理：
// 儿童态先提醒切换家长模式；家长态仍走离站确认。
function externalHref(href) {
  try {
    const url = new URL(href, window.location.href)
    if (url.protocol !== 'http:' && url.protocol !== 'https:') return ''
    if (!/(?:^|\.)zhihu\.com$/i.test(url.hostname) && url.origin === window.location.origin) return ''
    return url.href
  } catch {
    return ''
  }
}

function onLinkClick(event) {
  if (event.type === 'auxclick' && event.button !== 1) return
  const anchor = event.target?.closest?.('a[href]')
  if (!anchor) return
  const href = anchor.getAttribute('href') || ''
  const targetUrl = externalHref(href)
  if (!targetUrl) return
  if (state.userMode === 'child') {
    event.preventDefault()
    event.stopImmediatePropagation()
    showChildLinkReminder()
    return
  }
  if (askExternal(targetUrl)) event.preventDefault()
}

onMounted(() => {
  document.addEventListener('click', onLinkClick, true)
  document.addEventListener('auxclick', onLinkClick, true)
})
onBeforeUnmount(() => {
  document.removeEventListener('click', onLinkClick, true)
  document.removeEventListener('auxclick', onLinkClick, true)
})
</script>

<template>
  <div class="home" :data-stage="state.homeStage" :data-page="state.page" :data-user-mode="state.userMode"
    :data-limited="limited || undefined"
    :inert="state.recheckingAccess && state.userMode === 'child' && state.page === 'explore'">
    <!-- 探索页：镜头、点选、识别、讲述都在这里；换页时不卸载，状态留着 -->
    <ExploreStage ref="stage" />

    <TopBar v-if="!limited" />
    <div v-else-if="state.exampleOnly" class="example-access" :inert="state.parentGate || !!state.modeSwitch">
      <span>示例体验</span>
      <button type="button" @click="toggleUserMode">请家长开启更多功能</button>
    </div>
    <QuestBanner v-if="!limited" />
    <MessageStack />
    <CardSheet v-if="!limited" />

    <!-- 手记 / 藏宝图是独立页面：各自占满视口，美术各自挂在自己的 .page-art 上 -->
    <JournalPage v-if="state.page === 'journal'" />
    <TreasureMapPage v-else-if="state.page === 'map'" />

    <!-- 退出动画播完再清空面板内容 -->
    <Transition name="sheet" @after-leave="settleOverlay">
      <TopicOverlay v-if="!limited && state.overlayShown === 'topic'" />
      <JournalDetail v-else-if="!limited && state.overlayShown === 'journal'" />
      <TreasureSheet v-else-if="!limited && state.overlayShown === 'treasure'" />
    </Transition>

    <Transition name="sheet">
      <SettingsDialog v-if="state.settings && !limited" />
    </Transition>

    <!-- 新手引导由顶栏或设置主动打开 -->
    <OnboardingOverlay v-if="!limited" />

    <!-- 重试只复查服务状态，不重发照片或问题。 -->
    <ModerationGate
      v-if="prompt"
      :failed="state.moderationReason === 'sample_failed'"
      :paused="stage?.pausedPhoto"
      :checking="stage?.checking"
      @retry="stage?.inspectServices()"
      @sample="state.exampleOnly = true"
      @request-parent="toggleUserMode"
    />

    <!-- 家长门禁：儿童态点顶栏模式按钮时弹出 -->
    <ParentGate v-if="state.parentGate" @unlock="unlockParentMode" @cancel="closeParentGate" />

    <!-- 护眼 / 每日时长提醒：只提醒不锁定，儿童态弹出，家长在设置里调阈值 -->
    <KidRestReminder v-if="state.restReminder && state.userMode === 'child' && !limited" />

    <!-- 模式切换前的「后端内容过滤机制」可视化：播完（或点跳过）才真正切模式 -->
    <ModeSwitchOverlay
      v-if="state.modeSwitch"
      :target="state.modeSwitch.target"
      :visible="true"
      @done="finishModeSwitch"
    />

    <!-- 离开应用去知乎前的确认 -->
    <LinkConfirm v-if="state.linkConfirm" />
    <LinkReminder v-if="state.linkReminder" />

  </div>
</template>
