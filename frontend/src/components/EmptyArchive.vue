<template>
  <svg aria-hidden="true" class="archive-art" viewBox="0 0 232 148" fill="none">
    <defs>
      <linearGradient id="folder-back" x1="0" x2="1" y2="1">
        <stop stop-color="#83d9bb"/><stop offset="1" stop-color="#30b791"/>
      </linearGradient>
      <linearGradient id="folder-front" x2="0.5" y2="1">
        <stop stop-color="#e3fff6"/><stop offset="1" stop-color="#80dec2"/>
      </linearGradient>
      <linearGradient id="badge" x2="0.6" y2="1">
        <stop stop-color="#29d99e"/><stop offset="1" stop-color="#00a175"/>
      </linearGradient>
      <radialGradient id="floor">
        <stop stop-color="#12836e" stop-opacity=".22"/><stop offset="1" stop-color="#12836e" stop-opacity="0"/>
      </radialGradient>
    </defs>
    <ellipse cx="119" cy="127" rx="90" ry="11" fill="url(#floor)"/>
    <circle cx="116" cy="72" r="68" fill="#43c99c" opacity=".07"/>
    <g stroke-linecap="round">
      <path d="M26 90Q5 60 72 89t134-25q6-8 1-14" stroke="#64d4b3" stroke-dasharray="3 6" stroke-width="1.5"/>
      <path d="M41 43h10m-5-5v10m137-21h8m-4-4v8" stroke="#6ad6b0" stroke-width="2.4"/>
      <circle cx="31" cy="110" r="3" fill="#6ad6b0"/><circle cx="203" cy="94" r="2.5" fill="#61c9ad"/>
      <path d="M55 53a9 9 0 0 1 9-10h32q5 0 9 6l5 6h48q10 0 10 11l-3 50q0 9-9 9H72q-10 0-11-9Z" fill="url(#folder-back)"/>
      <rect width="77" height="82" x="83" y="30" rx="6" transform="rotate(11 121 71)" fill="#d2f6ed" stroke="#81d9c3"/>
      <g transform="rotate(-9 107 64)">
        <rect x="72" y="19" width="76" height="91" rx="7" fill="white" stroke="#bfece0" stroke-width="2"/>
        <rect x="84" y="32" width="22" height="19" rx="3" fill="#c2efe3"/>
        <path d="m85 48 6-7 4 4 3-3 7 7Z" fill="#65c8af"/>
        <circle cx="100" cy="37" r="2.3" fill="white"/>
        <path d="M115 36h20" stroke="#69cdb2" stroke-width="4"/>
        <path d="M115 46h13M86 60h47m-47 9h37" stroke="#c8e9e3" stroke-width="4"/>
      </g>
      <path d="M62 116 71 77q1-7 10-7h85q11 0 8 10l-10 38q-2 7-11 7H70q-10 0-8-9Z" fill="url(#folder-front)" stroke="#75d8b9" stroke-width="1.2"/>
      <path d="m68 95 4-16q1-7 9-7h84" stroke="white" stroke-opacity=".85" stroke-width="2"/>
      <circle cx="163" cy="109" r="23" fill="url(#badge)" stroke="var(--surface)" stroke-width="3.5"/>
      <path d="M163 98v15m-7-6 7 7 7-7m-14 12h14" stroke="white" stroke-width="3" stroke-linejoin="round"/>
    </g>
  </svg>
</template>
