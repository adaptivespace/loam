<script lang="ts">
  // The 6-digit code a change asks for (ADR 0052, ADR 0061). With `said`, the server's words: shown when a change turned
  // out to need it (lib/freshcode), the field focused each time it asks (again, after a wrong code), so the keyboard goes
  // on from Save to the code and Enter sends the change again (`onenter`: for a page whose Save isn't a form's). Without,
  // a field a form always has (Settings → Secrets). `tries` counts the asks (FreshCode's): a second wrong code says the
  // same words, so it's the count that makes each ask said anew (a new alert) and the field focused again.
  let { code = $bindable(''), said = '', tries = 0, onenter }: { code?: string; said?: string; tries?: number; onenter?: () => void } = $props();
  let input = $state<HTMLInputElement>();
  $effect(() => {
    void tries; // each ask, not only new words
    if (said) input?.focus();
  });
  const enter = (e: KeyboardEvent) => void (onenter && e.key === 'Enter' && (e.preventDefault(), onenter()));
</script>

{#key tries}{#if said}<p class="said" role="alert">{said}</p>{/if}{/key}
<label class="field"><span>The 6-digit code your authenticator shows now</span>
  <input class="input code" bind:this={input} bind:value={code} onkeydown={enter} inputmode="numeric" autocomplete="one-time-code" pattern={'[0-9]{6}'} maxlength="6" placeholder="000000" required />
</label>

<style>
  .said { margin: 0; color: var(--ink-2); text-wrap: pretty; }
  .code { font-family: var(--mono); letter-spacing: 0.3em; max-width: 12em; }
</style>
