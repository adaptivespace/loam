<script lang="ts">
  // A page's own settings (lib/pagesettings), at #/<page>/settings in place of the page: the Daily briefing's
  // (BriefingConfig), the Reader's mailbox (ReaderInbox) or the Desk's editor and sparks (DeskSettings), with the way
  // back to the page above them. They were Settings pages before; they keep Settings' column and its way back.
  import { PAGE_SETTINGS, type PageWithSettings } from '../lib/pagesettings';
  import BriefingConfig from './BriefingConfig.svelte';
  import DeskSettings from './DeskSettings.svelte';
  import Icon from './Icon.svelte';
  import ReaderInbox from './ReaderInbox.svelte';

  let { page }: { page: PageWithSettings } = $props();
</script>

<div class="pane">
  <div class="content" class:wide={page === 'daily'}>
    <a class="back" href="#/{page}"><Icon name="caret" size={14} />{PAGE_SETTINGS[page]}</a>
    {#if page === 'daily'}<BriefingConfig />{:else if page === 'reader'}<ReaderInbox />{:else}<DeskSettings />{/if}
  </div>
</div>

<style>
  /* Settings' pane: it scrolls, so a page's sticky parts stick to it. */
  .pane { flex: 1; min-height: 0; overflow: auto; }
  .content { max-width: calc(720px + 2 * var(--s6)); padding: var(--s5) var(--s6) var(--s7); }
  .content.wide { max-width: calc(1180px + 2 * var(--s6)); } /* the Daily briefing: the mail beside the editor */
  .back { display: inline-flex; align-items: center; gap: 2px; min-height: 32px; margin: 0 0 var(--s2); color: var(--ink-2); text-decoration: none; font-size: var(--fs-sm); }
  .back:hover { color: var(--ink); }
  .back :global(svg) { transform: rotate(180deg); }
  @media (max-width: 899px) { .content { padding: var(--s4) var(--s5) var(--s7); } }
  @media (max-width: 699px) { .content { padding: var(--s3) var(--s4) var(--s7); } }
</style>
