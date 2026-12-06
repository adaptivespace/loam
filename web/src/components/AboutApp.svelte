<script lang="ts">
  // Settings → About: the licence, and a link to the source of the version running, for whoever is logged in (AGPL-3.0
  // §13). The server says where (/me: LOAM_SOURCE_URL at the image's LOAM_REVISION, loam.config).
  import { session } from '../lib/session.svelte';
  import SettingsHead from './SettingsHead.svelte';

  // A commit as git shows it short; a release's tag as it is.
  const version = $derived(session.revision && /^[0-9a-f]{40}$/.test(session.revision) ? session.revision.slice(0, 7) : session.revision);
</script>

<section aria-labelledby="app-about-h">
  <SettingsHead id="app-about-h" title="About" lead="loam is free software: you may use, study, share and change it under the GNU Affero General Public License, version 3 or (at your option) any later version." />
  <p>
    {#if version}Version <code>{version}</code>. {/if}
    <a href={session.source} target="_blank" rel="noopener noreferrer">{version ? 'Source code of this version' : 'Source code'}</a>
  </p>
</section>

<style>
  code { font: var(--fs-sm) var(--mono); }
</style>
