<script setup>
import { defineAsyncComponent, onMounted, onBeforeUnmount } from 'vue'
import { state, boot, settleOverlay, unlockParentMode, closeParentGate, askExternal, finishModeSwitch } from './store/home.js'
import ExploreStage from './components/ExploreStage.vue'
import TopBar from './components/TopBar.vue'
import MessageStack from './components/MessageStack.vue'
import CardSheet from './components/CardSheet.vue'
import QuestBanner from './components/QuestBanner.vue'
import SettingsDialog from './components/SettingsDialog.vue'
import OnboardingOverlay from './components/OnboardingOverlay.vue'
import ParentGate from './components/ParentGate.vue'
import LinkConfirm from './components/LinkConfirm.vue'
import KidRestReminder from './components/KidRestReminder.vue'
import ModeSwitchOverlay from './components/ModeSwitchOverlay.vue'

// 重页面与条件弹层只在真正打开时加载，避免把首屏包体一次拉满。
const JournalPage = defineAsyncComponent(() => import('./components/JournalPage.vue'))
const TreasureMapPage = defineAsyncComponent(() => import('./components/TreasureMapPage.vue'))
const TopicOverlay = defineAsyncComponent(() => import('./components/TopicOverlay.vue'))
const JournalDetail = defineAsyncComponent(() => import('./components/JournalDetail.vue'))
const TreasureSheet = defineAsyncComponent(() => import('./components/TreasureSheet.vue'))

onMounted(boot)

// 家长模式点知乎外链：先弹确认再走；儿童模式外链本来就收起来了
function onLinkClick(event) {
  const anchor = event.target?.closest?.('a[href]')
  if (!anchor) return
  const href = anchor.getAttribute('href') || ''
  if (!/^https?:\/\/([a-z0-9-]+\.)*zhihu\.com\//i.test(href)) return
  if (state.userMode === 'child') {
    event.preventDefault()
    return
  }
  if (askExternal(href)) event.preventDefault()
}

onMounted(() => document.addEventListener('click', onLinkClick, true))
onBeforeUnmount(() => document.removeEventListener('click', onLinkClick, true))
</script>

<template>
  <div class="home" :data-stage="state.homeStage" :data-page="state.page" :data-user-mode="state.userMode">
    <!-- 探索页：镜头、点选、识别、讲述都在这里；换页时不卸载，状态留着 -->
    <ExploreStage />

    <TopBar />
    <QuestBanner />
    <MessageStack />
    <CardSheet />

    <!-- 手记 / 藏宝图是独立页面：各自占满视口，美术各自挂在自己的 .page-art 上 -->
    <JournalPage v-if="state.page === 'journal'" />
    <TreasureMapPage v-else-if="state.page === 'map'" />

    <!-- 退出动画播完再清空面板内容 -->
    <Transition name="sheet" @after-leave="settleOverlay">
      <TopicOverlay v-if="state.overlayShown === 'topic'" />
      <JournalDetail v-else-if="state.overlayShown === 'journal'" />
      <TreasureSheet v-else-if="state.overlayShown === 'treasure'" />
    </Transition>

    <Transition name="sheet">
      <SettingsDialog v-if="state.settings" />
    </Transition>

    <!-- 新手引导：每个功能第一次出现时弹一次 -->
    <OnboardingOverlay />

    <!-- 家长门禁：儿童态点顶栏模式按钮时弹出 -->
    <ParentGate v-if="state.parentGate" @unlock="unlockParentMode" @cancel="closeParentGate" />

    <!-- 护眼 / 每日时长提醒：只提醒不锁定，儿童态弹出，家长在设置里调阈值 -->
    <KidRestReminder v-if="state.restReminder && state.userMode === 'child'" />

    <!-- 模式切换前的「后端内容过滤机制」可视化：播完（或点跳过）才真正切模式 -->
    <ModeSwitchOverlay
      v-if="state.modeSwitch"
      :target="state.modeSwitch.target"
      :visible="true"
      @done="finishModeSwitch"
    />

    <!-- 离开应用去知乎前的确认 -->
    <LinkConfirm v-if="state.linkConfirm" />

  </div>
</template>
