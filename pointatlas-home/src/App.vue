<script setup>
import { onMounted } from 'vue'
import { state, boot, settleOverlay } from './store/home.js'
import ExploreStage from './components/ExploreStage.vue'
import TopBar from './components/TopBar.vue'
import MessageStack from './components/MessageStack.vue'
import CardSheet from './components/CardSheet.vue'
import QuestBanner from './components/QuestBanner.vue'
import JournalPage from './components/JournalPage.vue'
import TreasureMapPage from './components/TreasureMapPage.vue'
import TopicOverlay from './components/TopicOverlay.vue'
import JournalDetail from './components/JournalDetail.vue'
import TreasureSheet from './components/TreasureSheet.vue'
import SettingsDialog from './components/SettingsDialog.vue'

onMounted(boot)
</script>

<template>
  <div class="home" :data-stage="state.homeStage" :data-page="state.page">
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

  </div>
</template>
