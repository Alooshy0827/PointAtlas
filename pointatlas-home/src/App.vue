<script setup>
import { onMounted } from 'vue'
import { state, boot } from './store/home.js'
import ExploreStage from './components/ExploreStage.vue'
import TopBar from './components/TopBar.vue'
import MessageStack from './components/MessageStack.vue'
import CardSheet from './components/CardSheet.vue'
import CollectionOverlay from './components/CollectionOverlay.vue'
import TopicOverlay from './components/TopicOverlay.vue'
import StampDetail from './components/StampDetail.vue'
import SettingsDialog from './components/SettingsDialog.vue'

onMounted(boot)
</script>

<template>
  <div class="home" :data-stage="state.homeStage">
    <!-- 探索流程：镜头、点选、识别、讲述都在这里，不再跳页 -->
    <ExploreStage />

    <TopBar />
    <MessageStack />
    <CardSheet />

    <TopicOverlay v-if="state.overlay === 'topic'" />
    <CollectionOverlay v-else-if="state.overlay === 'collection'" />
    <StampDetail v-else-if="state.overlay === 'detail'" />
    <SettingsDialog v-if="state.settings" />

  </div>
</template>
