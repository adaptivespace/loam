<script lang="ts">
  // A new calendar event (P6): from Calendar's + New event (PlannerActions, the action overlay), or a double-click on Day
  // focus's grid.
  import { onMount } from 'svelte';
  import { board } from '../lib/board.svelte';
  import { bind } from '../lib/keys';
  import { toast } from '../lib/toasts.svelte';
  import EventForm from './EventForm.svelte';

  let { day, start }: { day: string; start?: string } = $props();
  const close = () => (board.newEvent = null);
  onMount(() => bind({ escape: close }, { exclusive: true }));
</script>

<div class="scrim" role="presentation" onpointerdown={(e) => e.target === e.currentTarget && close()}>
  <div class="dialog" role="dialog" aria-modal="true" aria-label="New event">
    <h2 class="label">New event</h2>
    <EventForm {day} {start} onCancel={close} onDone={(e) => { close(); toast(e ? `Added “${e.title}” to ${e.calendar}` : 'Added to your calendar'); }} />
  </div>
</div>

<style>
  .scrim { position: fixed; inset: 0; z-index: 40; background: var(--scrim); display: grid; place-items: center; padding: var(--s6) var(--s4); }
  h2 { margin: 0 0 var(--s3); }
  .dialog { width: min(480px, 100%); padding: var(--s5); background: var(--raised); border-radius: 12px; box-shadow: var(--shadow); }
</style>
