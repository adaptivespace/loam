<script lang="ts">
  // Settings → Setup's "Your calendar" (ADR 0062), opened in the walkthrough's frame (Walkthrough.svelte):
  // a link to your calendar, or a calendar account, connected for one 6-digit code. loam tries it before it saves
  // anything and says what went wrong in plain words. What was typed leaves the page with the request: the link and the
  // password are emptied after each answer, but a code that was wrong (it's the code to type again), and the code always
  // (ConnectForm.svelte).
  import { api } from '../lib/api';
  import { connectBody, type How } from '../lib/calendar';
  import ConnectForm from './ConnectForm.svelte';

  /** onConnected: connected, so the step is done. onSkip: Skip for now. onLogin: the session ended meanwhile (a 401). */
  let { onConnected, onSkip, onLogin }: { onConnected: () => Promise<void>; onSkip: () => void; onLogin: () => void } = $props();

  let how = $state<How>('link');
  let fields = $state({ link: '', server: '', username: '', password: '', write: false });
</script>

<ConnectForm send={(code) => api.post('/integrations/connect', connectBody(how, fields, code))} again={how === 'link' ? 'link' : 'password'}
             forget={() => (fields = { ...fields, link: '', password: '' })} {onConnected} {onSkip} {onLogin}>
  <fieldset>
    <legend>How do you want to connect it?</legend>
    <!-- svelte-ignore a11y_autofocus -->
    <label class="choice"><input type="radio" name="how" value="link" bind:group={how} autofocus />
      <span><strong>A link to your calendar</strong><span class="hint">loam reads it; your calendar app keeps it up to date.</span></span></label>
    <label class="choice"><input type="radio" name="how" value="account" bind:group={how} />
      <span><strong>A calendar account</strong><span class="hint">A server, your username and a password, for a provider that offers it.</span></span></label>
  </fieldset>

  {#if how === 'link'}
    <label class="field"><span>The link to your calendar</span>
      <!-- staff-engineer: plain text, not a password field: a pasted link is checked by eye. It's never shown back by loam,
           and it's emptied after each answer, as a password is. -->
      <input class="input" name="link" bind:value={fields.link} inputmode="url" autocomplete="off" autocapitalize="off" spellcheck="false"
             maxlength="8192" placeholder="https://calendar.example.org/…" required aria-describedby="link-hint" />
    </label>
    <p class="hint" id="link-hint">Your calendar’s settings can make one: look for Share, Publish or a private address, and copy the link. It starts with https:// or webcal://.</p>
  {:else}
    <label class="field"><span>The server’s address</span>
      <input class="input" name="server" bind:value={fields.server} inputmode="url" autocomplete="off" autocapitalize="off" spellcheck="false"
             maxlength="500" placeholder="https://caldav.example.org" required aria-describedby="server-hint" />
    </label>
    <p class="hint" id="server-hint">Your provider’s help pages name it, often with “CalDAV” in it.</p>
    <label class="field"><span>Username</span>
      <input class="input" name="username" bind:value={fields.username} autocomplete="off" autocapitalize="off" spellcheck="false" maxlength="8192" required />
    </label>
    <label class="field"><span>Password</span>
      <input class="input" type="password" name="password" bind:value={fields.password} autocomplete="new-password" autocapitalize="off" spellcheck="false"
             maxlength="8192" required aria-describedby="password-hint" />
    </label>
    <p class="hint" id="password-hint">If your provider has app passwords, make one for loam in your account’s security settings and use it here.</p>
    <label class="choice"><input type="checkbox" name="write" bind:checked={fields.write} aria-describedby="write-hint" />
      <span><strong>Let loam add events too</strong><span class="hint" id="write-hint">You can then add, move and delete events in these calendars from loam, and agents you allow to can add theirs. Without it, loam only reads them. You can change this later in Settings → Sources.</span></span></label>
  {/if}

  {#snippet after()}
    <p class="hint">loam checks it works before it saves anything. Remove it any time in Settings → Sources: what loam saved for it goes with it.</p>
  {/snippet}
</ConnectForm>

<style>
  fieldset { border: 0; margin: 0; padding: 0; display: grid; gap: var(--s2); min-width: 0; }
  legend { padding: 0; margin-bottom: var(--s2); font-size: var(--fs-sm); font-weight: 500; color: var(--ink-2); }
  .choice { display: flex; gap: var(--s2); align-items: flex-start; cursor: pointer; }
  .choice input { margin-top: 3px; }
  .choice > span { display: grid; gap: 2px; min-width: 0; }
  .hint { margin: 0; font-size: var(--fs-sm); color: var(--ink-3); text-wrap: pretty; overflow-wrap: anywhere; }
  .field + .hint { margin-top: calc(-1 * var(--s2)); }
</style>
