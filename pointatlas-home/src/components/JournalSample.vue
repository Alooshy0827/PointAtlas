<script setup>
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { useEscape } from '../lib/useEscape.js'

defineProps({ photo: { type: String, required: true } })
const emit = defineEmits(['close', 'explore'])
const dialog = ref(null)
const selected = ref(0)
const details = [
  { label: '左边的角', text: '细长的角向上弯，尖尖的两端伸进蓝天里。' },
  { label: '右边的花纹', text: '眼睛上方有一圈弯弯的花纹，顺着它看，线条一直卷到里面。' }
]

useEscape(() => emit('close'))
onMounted(() => dialog.value.showModal())
onBeforeUnmount(() => dialog.value?.close())
</script>

<template>
  <dialog ref="dialog" class="journal-sample" aria-labelledby="journal-sample-title"
    @cancel.prevent="emit('close')" @click.self="emit('close')">
    <header>
      <strong>示例手记 · 不会保存</strong>
      <button type="button" class="sample-close" aria-label="关闭示例手记" autofocus @click="emit('close')">×</button>
    </header>
    <div class="sample-spread">
      <section class="sample-photo">
        <span>建筑观察 · 故宫</span>
        <h2 id="journal-sample-title">屋檐上的小兽</h2>
        <figure>
          <div class="photo-frame">
            <img :src="photo" alt="故宫屋檐上，两只小兽朝着不同的方向" />
            <button v-for="(part, i) in details" :key="part.label" type="button" class="photo-point"
              :aria-label="part.label" :aria-pressed="selected === i" @click="selected = i">{{ i + 1 }}</button>
          </div>
          <figcaption>摄影 Jan Bockaert · CC BY-SA 2.0 · 已裁切调色</figcaption>
        </figure>
        <p class="sample-caption" aria-live="polite"><b>{{ details[selected].label }}</b>{{ details[selected].text }}</p>
      </section>
      <section class="sample-note">
        <h3>我的发现</h3>
        <p>我先看到右边的大脑袋。再往左找，咦，还有一只小的！一只朝左，一只朝右，像在给屋顶站岗。</p>
        <h3>看山陪我观察</h3>
        <p>点照片上的 ① 和 ②，看看两只小兽各有什么特别的地方。要是只看它们的影子，你能认出来吗？</p>
        <h3>我还想知道</h3>
        <p>为什么要把小兽放在这么高的屋檐上呢？</p>
        <blockquote>下次看到屋檐，我要数数上面有几只小兽。</blockquote>
      </section>
    </div>
    <footer>
      <button type="button" @click="emit('explore', 'sample')">打开示例首页</button>
      <button type="button" class="primary" @click="emit('explore', 'camera')">去拍一张</button>
    </footer>
  </dialog>
</template>

<style scoped>
.journal-sample {
  width: min(850px, calc(100% - 32px)); max-width: none; max-height: calc(100dvh - 40px);
  display: flex; flex-direction: column; margin: auto; padding: 0; overflow: hidden;
  color: #26415c; background: #fffaf0; border: 3px solid #6998cb;
  border-radius: 18px; box-shadow: 0 18px 66px #17385755; font: 400 1rem/1.65 var(--body);
}
.journal-sample:not([open]) { display: none; }
.journal-sample::backdrop { background: rgb(20 44 66 / 53%); }
header, footer { flex: none; display: flex; align-items: center; gap: 12px; padding: 10px 24px; }
header { justify-content: space-between; border-bottom: 1px solid #cfdeea; }
header strong {
  background: #ffeb9e; padding: 3px 12px; border-radius: 6px; color: #614b21; font-size: .875rem;
}
button { font: inherit; color: inherit; cursor: pointer; }
button:focus-visible { outline: 3px solid #4594ff; outline-offset: 3px; }
.sample-close {
  border: 0; background: none; font-size: 1.6rem; line-height: 1; width: 44px; height: 44px; color: #174573;
}
.sample-spread {
  display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  overflow-y: auto; min-height: 0; overscroll-behavior: contain;
}
.sample-photo, .sample-note { padding: clamp(20px, 3vw, 32px); }
.sample-photo {
  background: linear-gradient(to left, #997f5222, transparent 16px), #f9efd9;
  border-right: 1px solid #d7c6a9;
}
.sample-photo > span { color: #735a3c; font-size: .83rem; font-weight: 600; }
h2 { margin: 2px 0 18px; font: 700 1.75rem/1.4 var(--hand); color: #185895; }
figure {
  position: relative; margin: 0 0 18px; background: #fffdfa; padding: 9px;
  box-shadow: 1px 4px 9px #664f2b30; transform: rotate(-1deg);
}
figure::before {
  position: absolute; z-index: 1; content: ''; width: 25%; height: 18px; left: 37%; top: -8px;
  background: #9ed1b7d9; transform: rotate(4deg);
}
.photo-frame { position: relative; }
img { width: 100%; aspect-ratio: 16 / 9; display: block; object-fit: cover; }
figcaption { margin-top: 7px; font-size: .75rem; color: #526670; line-height: 1.4; }
.photo-point {
  display: grid; place-items: center; width: 44px; height: 44px;
  border: none; background: none; isolation: isolate; padding: 0; font-weight: 700;
  position: absolute; left: 20%; top: 36%; transform: translate(-50%, -50%); color: #17395f;
}
.photo-point:last-child { left: 82%; top: 35%; }
.photo-point::before {
  content: ''; position: absolute; z-index: -1; inset: 7px; border-radius: 50%;
  background: #fff; border: 2px solid #fff; box-shadow: 0 0 0 2px #17395f, 1px 3px 6px #0004;
}
.photo-point[aria-pressed="true"]::before { background: #ffde66; box-shadow: 0 0 0 5px #ffdc6e75; }
.sample-caption { margin: 0; font-size: .93rem; }
.sample-caption b { color: #10569f; margin-right: .6em; }
.sample-note {
  background: repeating-linear-gradient(transparent 0 27px, #5892ba14 27px 28px),
    linear-gradient(to right, #bea57421, transparent 14px);
}
h3 { margin: 0 0 4px; color: #145f9d; font-size: .92rem; }
p { margin: 0 0 15px; }
blockquote { margin: 0; background: #e4f2df; padding: 10px 14px; border-radius: 6px; color: #355c46; }
footer { justify-content: flex-end; border-top: 1px solid #cfdeea; padding-block: 14px 17px; }
footer button {
  min-height: 44px; padding: 4px 18px; font-size: .94rem; font-weight: 600;
  border: 1.5px solid #6d9dcc; border-radius: 12px; background: #fff; color: #225999;
}
footer .primary { color: #fff; background: #155bb4; border-color: #155bb4; }
@media (max-width: 680px) {
  .journal-sample { width: calc(100% - 20px); max-height: calc(100dvh - 24px); font-size: .94rem; }
  .sample-spread { display: block; }
  .sample-photo { border: 0; background: #f9efd9; }
  .sample-note { background: repeating-linear-gradient(transparent 0 27px, #5892ba14 27px 28px); }
  header, footer { padding: 8px 12px; }
  footer button { flex: 1 1 auto; padding: 4px 8px; font-size: .88rem; }
}
</style>
