<script lang="ts">
  import Login from './Login.svelte';

  /** waiting: changes the outbox holds for the session. */
  let { onSuccess, waiting = 0 }: { onSuccess: () => void; waiting?: number } = $props();
</script>

<div class="scrim">
  <div class="dialog" role="dialog" aria-modal="true" aria-labelledby="expired-title">
    <h2 id="expired-title">Your session ended</h2>
    <p>Log in again to carry on. {waiting ? `${waiting} change${waiting === 1 ? '' : 's'} will sync after you log in.` : 'Your last change will be sent once you’re back.'}</p>
    <Login {onSuccess} compact />
  </div>
</div>

<style>
  .scrim { position: fixed; inset: 0; background: var(--scrim); display: grid; place-items: center; z-index: 80; padding: var(--s4); }
  .dialog { width: min(100%, 360px); background: var(--raised); border-radius: 10px; box-shadow: var(--shadow); padding: var(--s5); }
  h2 { margin: 0 0 var(--s1); font-size: var(--fs-lg); }
  p { margin: 0 0 var(--s5); color: var(--ink-2); font-size: var(--fs-sm); }
</style>
