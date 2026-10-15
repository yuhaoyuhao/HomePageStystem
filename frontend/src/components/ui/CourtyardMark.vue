<template>
  <svg class="courtyard-mark" viewBox="0 0 48 48" fill="none" aria-hidden="true" focusable="false">
    <path class="courtyard-roof" d="M7 19 24 8 41 19l-3 4H10l-3-4Z" />
    <path class="courtyard-wall" d="M10 23h28v17H10V23ZM4 30h6v10H4V30Zm34 0h6v10h-6V30Z" />
    <path class="courtyard-opening" d="M19 40V27h10v13" />
    <path class="courtyard-door" d="m19 28 4 2v11l-4-2V28Zm10 0-4 2v11l4-2V28Z" />
    <path class="courtyard-detail" d="M14 19h20M18 15h12M3 43h42" />
  </svg>
</template>

<style scoped>
.courtyard-mark { width: 36px; height: 36px; flex-shrink: 0; color: var(--primary-ink); stroke: currentColor; stroke-width: 1.6; stroke-linecap: round; stroke-linejoin: round; }
.courtyard-roof { fill: var(--primary-soft); }
.courtyard-wall { fill: var(--card); }
.courtyard-opening { fill: var(--primary-light); }
.courtyard-door { fill: var(--primary-mid); }
.courtyard-detail { stroke: var(--primary); }
</style>
