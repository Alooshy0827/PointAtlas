<script setup>
import StampArt from './StampArt.vue'

// 图案按题目 ID 绑定，不随题序改变。收集后优先用那次发现的照片。
defineProps({
  item: { type: Object, required: true },
  thumb: { type: String, default: '' }
})
const stamps = [
  'eng-manhole', 'eng-tactile-paving', 'eng-road-stud', 'eng-expansion-joint',
  'build-ridge-beast', 'build-dougong', 'build-drum-stone', 'build-sundial',
  'plant-ginkgo', 'plant-lotus-leaf', 'plant-sycamore-ball', 'plant-moss',
  'micro-lenticel', 'micro-cicada-shell', 'micro-spider-web', 'micro-snail-shell'
]
</script>

<template>
  <StampArt v-if="thumb || !stamps.includes(item.id)" :label="item.target" :planet="item.planet || ''" :thumb="thumb" />
  <svg v-else aria-hidden="true" viewBox="0 0 80 80" width="72" height="72" fill="none" stroke="#304b64" stroke-width="2.1"
    stroke-linecap="round" stroke-linejoin="round">
    <circle cx="40" cy="40" r="40" stroke="none" :fill="item.id.startsWith('eng') ? '#e1f2fa' : item.id.startsWith('build') ? '#fff1d5' : '#edf6d9'" />
    <g v-if="item.id === 'eng-manhole'" transform="rotate(-12 40 40)">
      <ellipse cx="40" cy="45" rx="30" ry="25" fill="#68798a" />
      <ellipse cx="40" cy="40" rx="30" ry="25" fill="#b0c6d4" />
      <ellipse cx="40" cy="40" rx="24" ry="20" fill="#879fb5" />
      <path d="m22 28 32 27m-39-16 24 21M34 20l30 24M47 21l16 13M19 48l31-26M30 58l32-26M16 36l17-15m11 38 18-15" stroke-width="1.5" />
      <ellipse cx="40" cy="40" rx="11" ry="9" fill="#ffcc61" />
      <path d="M33 39h14m-11 4h8M19 24q11-9 27-7" stroke="#fff5d6" />
    </g>
    <g v-else-if="item.id === 'eng-tactile-paving'">
      <path d="m0 30 50-20 35 21-51 35L0 49Z" fill="#b2cada" />
      <path d="m2 41 49-23 25 15-51 30L2 49Z" fill="#dc9232" />
      <path d="m2 41 50-26 24 14-51 29Z" fill="#ffd75a" />
      <path d="m26 29 24 15m-36-2 13-7m-6 11 13-7m-6 11 13-7" stroke="#986424" stroke-width="3.2" />
      <g fill="#fff4a4" stroke="#986424" stroke-width="1.5">
        <circle v-for="(p,i) in [[38,28],[46,24],[54,20],[46,32],[54,28],[62,24],[53,37],[61,33],[69,29]]"
          :key="i" :cx="p[0]" :cy="p[1]" r="2.4" />
      </g>
    </g>
    <g v-else-if="item.id === 'eng-road-stud'">
      <path d="M0 43 80 24v54H0Z" fill="#abc3d4" stroke="none" />
      <path d="m1 60 17-5m43-13 19-5" stroke="#fff" stroke-width="6" />
      <path d="m11 49 8-15 31-8 13 8 7 14-37 12Z" fill="#fefbef" />
      <path d="m11 49 22 11 4-16-18-10Zm26-5 26-10" fill="#c6dce8" />
      <path d="m40 46 21-7 3 7-25 8Z" fill="#ff9d35" />
      <path d="m48 45-2 5m9-7-2 5" stroke="#fff3ae" />
      <path d="m27 9-1 10m-12-5 6 7m18-9-5 7" stroke="#e99e19" stroke-width="3" />
    </g>
    <g v-else-if="item.id === 'eng-expansion-joint'" transform="rotate(12 40 40)">
      <path d="M0 9h80v65H0Z" fill="#a5bed2" stroke="none" />
      <path d="M0 27h80v26H0Z" fill="#3c556b" />
      <path v-for="n in 4" :key="n" :transform="'translate('+((n-1)*20)+' 0)'"
        d="M0 28h9v19H0ZM10 53h9V34h-9Z" fill="#ffce68" stroke-width="1.3" />
      <path d="M4 21h72M4 60h72" stroke-dasharray="4 8" stroke-width="3.6" />
    </g>
    <g v-else-if="item.id === 'build-ridge-beast'">
      <path d="M2 46Q28 60 80 50v22H22Z" fill="#69a6b2" />
      <path d="M6 53q28 15 73 6M30 58l-1 10m17-8v11m16-12 1 10" />
      <path d="M23 51q-6-6 4-14l-12-2 1-10 10-1 3-10 6 8q13-4 14 13l10 4q9-2 5-11 12 8 1 18l-3 6H50l-3-8-8 7Z" fill="#ee9d51" />
      <path d="M38 23q10 8-1 16l-4-6m18 8q7 0 6 8M15 30h7" />
      <circle cx="29" cy="27" r="2" fill="#304b64" />
    </g>
    <g v-else-if="item.id === 'build-dougong'">
      <path d="M33 46h15v30H33Z" fill="#c96549" />
      <path d="M14 28h52l-5 10H20ZM24 44h32l-6 11H30Z" fill="#d6734c" />
      <path d="M7 14h66v9H7ZM22 37h36v8H22Z" fill="#76bcb5" />
      <path d="M12 21h14v10H12Zm21 0h14v10H33Zm21 0h14v10H54ZM35 38h10v11H35Z" fill="#ffcf69" />
      <path d="M38 58v14" stroke="#f39a71" />
    </g>
    <g v-else-if="item.id === 'build-drum-stone'">
      <path d="M15 57h50v10H15ZM22 57V43h36v14" fill="#99b0b9" />
      <circle cx="40" cy="33" r="23" fill="#c3d0d3" />
      <circle cx="40" cy="33" r="18" stroke-dasharray="1 6" stroke-width="3.2" />
      <path d="M51 38Q37 49 29 37q-6-13 10-16 14 0 12 11-1 8-10 7-8-2-3-9l4 1" />
    </g>
    <g v-else-if="item.id === 'build-sundial'">
      <path d="m33 42-6 19h26l-7-19m-26 19h40v6H20Z" fill="#99b7bf" />
      <ellipse cx="39" cy="36" rx="30" ry="17" transform="rotate(-27 39 36)" fill="#f8d48b" />
      <ellipse cx="39" cy="36" rx="25" ry="13" transform="rotate(-27 39 36)" stroke-dasharray="1 6" stroke-width="4" />
      <path d="m39 36-13-26" stroke-width="3.2" />
      <path d="m39 36 15-7" stroke="#b78348" />
    </g>
    <g v-else-if="item.id === 'plant-ginkgo'" transform="rotate(-14 40 40)">
      <path d="M42 71q-4-12-2-20" stroke="#866734" stroke-width="3" />
      <path d="M40 55C36 41 20 45 9 31q1-7 8-7 0-7 10-7 5-6 11-2l3 16 4-16q10-5 13 2 10-1 10 9 8 5-2 10Q45 43 40 55Z" fill="#ffca3e" />
      <path d="M20 28l15 14m-5-21 10 28m5-5 15-20m-9-3-7 15" stroke="#c48822" stroke-width="1.7" />
    </g>
    <g v-else-if="item.id === 'plant-lotus-leaf'">
      <path d="M41 37Q39 58 28 72" stroke="#477c59" stroke-width="4" />
      <path d="M38 52C16 57-2 34 17 24q3-10 22-7 18-6 26 7 20 8 0 22-3 6-16 7l-8-16Z" fill="#77bf81" />
      <path d="M41 36 22 26m19 10 1-16m-1 16 18-11m-18 11 22 5m-22-5-23 6" stroke="#3e7955" stroke-width="1.5" />
      <circle cx="47" cy="30" r="7" fill="#b5eff2" /><path d="M45 27h3" stroke="white" />
    </g>
    <g v-else-if="item.id === 'plant-sycamore-ball'">
      <path d="M54 4Q39 13 38 33" stroke-width="3.3" />
      <path d="M43 17q10-9 25 1-8 16-25-1Z" fill="#84b172" />
      <circle cx="37" cy="46" r="22" fill="#d99447" stroke-width="5" stroke-dasharray="0.1 5" />
      <circle cx="37" cy="46" r="13" stroke="#875638" stroke-width="5" stroke-dasharray="0.2 7" />
      <path d="m30 35 6-3m-4 10 5 3" stroke="#ffdb86" stroke-width="4" />
    </g>
    <g v-else-if="item.id === 'plant-moss' || item.id === 'micro-lenticel'">
      <path d="M18-2Q23 30 10 80H74Q51 34 56-2Z" fill="#cb9364" />
      <path d="M29 3q4 24-5 45m18-23Q32 43 39 71M48 1l-1 16m4 13 4 25" stroke="#956744" stroke-width="3" />
      <path v-if="item.id === 'plant-moss'" d="M3 55q-4-14 10-17 2-14 14-9 21-4 15 11 17 1 11 15 19-9 19 15H4Z" fill="#81b85d" />
      <path v-if="item.id === 'plant-moss'" d="m13 47 4-4m5-2 3-4m5 16 3-3m-10 9 1-4m16 3 5-7" stroke="#e0e990" stroke-width="3" />
      <g v-else fill="#77553e" stroke="#f5d5a9" stroke-width="2">
        <ellipse v-for="(p,i) in [[32,19],[48,29],[26,41],[51,53],[32,64]]" :key="i" :cx="p[0]" :cy="p[1]" rx="8" ry="3" />
      </g>
    </g>
    <g v-else-if="item.id === 'micro-cicada-shell'" transform="rotate(-18 40 40)">
      <path d="M26 26 16 16l-5 12m42-2 11-10 5 11M26 36l-11 1-4 13m43-14 11 1 4 13M28 49l-9 4-1 12m34-16 9 4 1 12" stroke-width="3" />
      <path d="M24 30Q40 15 56 30q0 33-16 38-15-6-16-38Z" fill="#d9984e" />
      <rect x="25" y="12" width="30" height="17" rx="8" fill="#eab560" />
      <circle cx="27" cy="19" r="4" fill="#986837" /><circle cx="53" cy="19" r="4" fill="#986837" />
      <path d="M40 30v14m-10 2q10 5 20 0m-18 8q8 4 16 0" />
    </g>
    <g v-else-if="item.id === 'micro-spider-web'" stroke-width="1.7">
      <path v-for="n in 8" :key="n" :transform="'rotate('+n*45+' 40 40)'"
        d="M40 4v36M40 13Q46 23 59 21M40 21q5 8 14 5M40 30q2 4 7 3" />
      <circle cx="55" cy="45" r="5" fill="#f29b61" />
    </g>
    <g v-else>
      <path d="M12 43Q14 8 42 11q31 1 27 40l-8 12-15-1Q17 72 12 43Z" fill="#efa767" />
      <path d="M56 63Q48 55 57 43q1-21-17-21-23 0-19 22Q25 61 43 52q10-8 2-18-10-7-14 3-2 9 8 7" fill="#ffda91" />
      <path d="M20 26q3-6 12-8" stroke="#fff2c5" stroke-width="3.5" />
    </g>
  </svg>
</template>
