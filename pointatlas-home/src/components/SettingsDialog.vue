<script setup>
import { state, clearAll } from '../store/home.js'
</script>

<template>
  <div class="overlay" @click.self="state.settings = false">
    <div class="h-sheet" role="dialog" aria-modal="true" aria-labelledby="settings-title">
      <div class="h-sheet-head">
        <h2 id="settings-title">设置</h2>
        <button type="button" class="x" aria-label="关闭" @click="state.settings = false">×</button>
      </div>

      <div class="h-sheet-body">
        <section class="panel">
          <div class="row">
            <span>本机记忆与印章</span>
            <button type="button" class="h-chip" @click="clearAll">清空</button>
          </div>
        </section>

        <p class="note-fallback">
          指间万象不需要登录，也没有服务端账号。图鉴与陪伴记忆只存在这台设备的浏览器里，
          换设备不会自动同步；照片不会长期保存。清空后无法恢复。
        </p>
      </div>

      <div class="h-sheet-foot">
        <button type="button" class="h-pill solid" @click="state.settings = false">好了</button>
      </div>
    </div>
  </div>
</template>
