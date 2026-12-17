<script setup>
defineProps({ kind: { type: String, required: true }, sky: { type: Boolean, default: true } })
</script>

<template>
  <!-- 水彩色块与略带弧度的墨线。无文字、无交互，不盖住任务触点。 -->
  <svg viewBox="0 0 180 112" width="148" height="92" aria-hidden="true" focusable="false"
    fill="none" stroke="#496781" stroke-width="2.5" stroke-linejoin="round" stroke-linecap="round">
    <g v-if="kind === 'chest'" stroke="#664432" stroke-width="3" transform="rotate(-5 90 60)">
      <ellipse cx="90" cy="98" rx="67" ry="7" fill="#e8c983" stroke="none" opacity=".55" />
      <path d="M41 50q-2-31 17-32l66 1q15 0 18 29l-4 45q-38 6-96-2Z" fill="#b6582b" />
      <path d="M42 52q1-29 18-32l46-2q17 0 17 32l-2 45-78-3Z" fill="#ee8d41" />
      <path d="M48 37h67M50 75l62 2m21-6 6-1" stroke="#bb552f" />
      <path d="M43 46q36 3 80 1l20-4v11l-19 5-82-2ZM47 45q0-21 14-26h11q-10 7-9 28Zm53 2q0-21-13-28h12q13 5 16 28Z" fill="#ffd35c" />
      <path d="m44 57 13 1v35H45Zm64 2h13v36h-13Zm-65 28 79 2 16-3v8l-17 4-77-2Z" fill="#ffce4e" />
      <path d="m70 44 23 1v20l-12 8-11-8Z" fill="#ffe47c" />
      <path d="m81 54 1 8" stroke-width="4" /><circle cx="81" cy="54" r="3" fill="#664432" />
      <path d="M49 51h14m36 1h15m-63 12v8m59-41-4-4" stroke="#fff6bb" />
      <g fill="#ffcf4f" stroke="#d79128" stroke-width="2">
        <path d="m24 28 4 11 10 4-10 4-4 12-4-12-10-4 10-4Zm127-21 3 10 11 4-11 3-3 11-4-11-10-3 10-4Z" />
        <ellipse cx="147" cy="90" rx="13" ry="5" /><ellipse cx="148" cy="84" rx="12" ry="5" />
        <ellipse cx="33" cy="84" rx="6" ry="12" transform="rotate(-24 33 84)" />
      </g>
      <path d="m38 15-5-7m15 6-2-7m111 60 11-6m-9 15 9-2" stroke="#efa934" stroke-width="4" />
    </g>
    <g v-else>
      <ellipse cx="88" cy="93" rx="78" ry="9" stroke="none" :fill="['bridge','pond'].includes(kind) ? '#a4dbeb' : '#d1e4b8'" />
      <g v-if="sky && !['lantern','grove'].includes(kind)">
        <circle cx="136" cy="27" r="16" fill="#ffda77" stroke="none" />
        <path d="M95 34q2-9 12-7 8-17 22-4 9-2 10 9Z" fill="#fffdf7" stroke="#99c4d6" stroke-width="2" />
        <path d="M26 31q5-1 8 4 2-7 9-7m15-14q4 0 6 4 3-5 8-5" stroke-width="2" />
      </g>
      <g v-if="kind === 'town'">
        <path d="M25 87V54l26-1v34m41-1V48l31 1v35" fill="#b7d8e9" />
        <path d="M52 87V33l34-3 7 9v47Z" fill="#f8ca86" />
        <path d="M69 31V15m-6 5h12m11 11v55M58 43h19M58 53h19M58 63h19M58 73h19" />
        <path d="M32 62h2m7 0h2m-11 9h2m7 0h2m58-13h14m-14 9h14m-14 9h14" stroke-width="4" />
      </g>
      <g v-else-if="kind === 'bus'" transform="rotate(-3 85 63)">
        <path d="M22 83V49q1-10 14-11h65q12 0 16 9l7 31-4 6Z" fill="#ffcb68" />
        <path d="M29 47h59v18H29Zm70-1h12l9 19H99Z" fill="#b8e5ef" />
        <path d="M47 48v16m21-17v18m26-22v39M24 72h67" />
        <path d="M31 52h10m11 0h10m11 0h10m20 0h6" stroke="#fffdf1" stroke-width="4" />
        <circle v-for="x in [43,103]" :key="x" :cx="x" cy="83" r="8" fill="#47647d" />
        <path d="M42 83h2m58 0h2" stroke="white" stroke-width="5" />
        <path d="M144 93V55m-8 37h16" /><circle cx="144" cy="49" r="10" fill="#f58b64" />
        <path d="M140 49h8" stroke="white" stroke-width="4" />
      </g>
      <g v-else-if="kind === 'bridge'">
        <path d="M16 82q66-40 149-2l-1 11h-29q-48-44-90 0H16Z" fill="#f0b991" />
        <path d="M19 76V62q57-41 143-2v16M41 51v14m24-22v15m23-17v16m28-13v15m24-9v16" />
        <path d="M31 94h27m30-9h16m-28 12h43m9-1h16" stroke="#51a0c0" />
        <path d="m59 76 4 4m11-10 2 4m15-6v4m16-4-1 5m17 3-3 4" stroke="#a9745c" stroke-width="2" />
      </g>
      <g v-else-if="kind === 'pavilion'">
        <path d="M55 49v40h9V49Zm52 0v40h9V49Z" fill="#df8362" />
        <path d="M36 84h96v7H36Zm11-34h78v9H47Z" fill="#ebbd7a" />
        <path d="M24 36q29 10 61-19 29 28 61 18l-10 14q-50 8-101 1Z" fill="#79b2b2" />
        <path d="M85 12v6M75 29 55 43m30-15v16m11-15 21 13M66 76h40m-32 0v8m24-8v8" />
        <circle cx="85" cy="11" r="4" fill="#ffca63" />
      </g>
      <g v-else-if="kind === 'lantern'">
        <path d="M14 18q69 35 151-2M51 32v15m39-12v8m43-12v11" />
        <g v-for="x in [51,91,133]" :key="x" :transform="'translate('+x+' '+(x===91 ? 56 : 61)+')'">
          <ellipse rx="17" ry="20" fill="#f58a65" />
          <ellipse rx="8" ry="20" stroke="#ba5645" />
          <path d="M-8-21H8M-8 21H8M0 21v11" stroke="#d39a38" stroke-width="4" />
        </g>
      </g>
      <g v-else-if="kind === 'grove'">
        <path d="M27 92q-2-12-9-23 18 2 22 16 0-25 19-32L50 91m68-1q10-22 17-23l-3 14q13-29 25-22l-14 33" fill="#8ebd78" />
        <path d="M68 92q7-17 3-42h21q-4 24 1 42Z" fill="#ffebc9" />
        <path d="M45 56Q66 0 103 33q25 21 8 24L57 60Z" fill="#f08062" />
        <g fill="#fff2ce" stroke="none">
          <circle cx="67" cy="40" r="5"/><circle cx="85" cy="35" r="6"/><circle cx="100" cy="48" r="5"/>
        </g>
        <path d="M117 88v-8m-16-3q14-27 30 0Z" fill="#f4c35d" />
        <path d="m24 36 7-9m2 14 6-4m91-11-4-6" stroke="#c5974b" />
      </g>
      <g v-else-if="kind === 'pond'">
        <path d="M17 88q0-25 22-39m-14 42Q23 59 10 49m149 39q0-28 11-42M83 94V51" stroke="#578668" />
        <path d="M25 82q14-18 42 1l-20 6q-9 5-22-7Zm77 4q17-22 45-5-4 12-45 5Z" fill="#8fc881" />
        <path d="M82 63Q61 47 82 25q22 28 0 38Z" fill="#ffd3ca" />
        <path d="M83 64Q59 65 51 39q28-1 32 25 1-25 30-27-5 25-30 27Z" fill="#f5998b" />
        <path d="M46 95h30m25-1h21" stroke="#51a0c0" />
      </g>
      <g v-else>
        <path d="M30 86q-22-8-7-22 3-29 24-11 28 7 12 33Z" fill="#acd283" />
        <path d="M40 91V62m1 15-10-8m10 4 8-10" />
        <path d="M67 77h53m-44 1v14m34-14v14M69 53h49v16H69Z" fill="#efb77a" />
        <path d="M79 53v24m29-24v24" />
      </g>
      <g v-if="['park','town','pavilion'].includes(kind)">
        <path d="M133 80q-12-9-2-21 6-28 20-10 23 30 3 34Z" fill="#8bc382" />
        <path d="M144 92V58m0 16-8-7m8 1 9-10" />
      </g>
      <path d="M8 95h11m135-1h14m-69 10h21m-75-2h11" stroke="#87a680" stroke-width="2" />
    </g>
  </svg>
</template>
