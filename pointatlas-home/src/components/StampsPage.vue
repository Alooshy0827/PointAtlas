<script setup>
// 印章页：独立页面。美术挂在自己的 .page-art 上，不与星球页、探索页共用。
import StampLibrary from './StampLibrary.vue'
</script>

<template>
  <section class="page" data-page="stamps" aria-labelledby="stamps-title">
    <div class="page-art" aria-hidden="true"></div>
    <header class="page-head">
      <h2 id="stamps-title">印章</h2>
    </header>
    <div class="page-body">
      <StampLibrary />
    </div>
  </section>
</template>
