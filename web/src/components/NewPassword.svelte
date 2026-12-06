<script lang="ts">
  // A new password's field, with how many characters it has of the 12 it needs (lib/password): setup's account and
  // Settings → Password's new one. The form checks it with tooShort before sending.
  import { MIN_PASSWORD } from '../lib/password';

  let { value = $bindable(''), label = 'Password' }: { value?: string; label?: string } = $props();
</script>

<label class="field"><span>{label} <em class:ok={value.length >= MIN_PASSWORD}>{value.length}/{MIN_PASSWORD}</em></span>
  <input class="input" type="password" bind:value autocomplete="new-password" required />
</label>

<style>
  em { font-style: normal; float: right; color: var(--ink-3); font-weight: 400; }
  em.ok { color: var(--ink-2); }
</style>
