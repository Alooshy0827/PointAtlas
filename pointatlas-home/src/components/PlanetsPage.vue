<script setup>
// 星球页：独立页面。美术挂在自己的 .page-art 上，不与印章页、探索页共用。
import PlanetLibrary from './PlanetLibrary.vue'
</script>

<template>
  <section class="page" data-page="planets" aria-labelledby="planets-title">
    <div class="page-art" aria-hidden="true"></div>
    <header class="page-head">
      <h2 id="planets-title">星球</h2>
    </header>
    <div class="page-body">
      <PlanetLibrary />
    </div>
  </section>
</template>
