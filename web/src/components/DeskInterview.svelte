<script lang="ts">
  // A new spark by talking to your chief of staff, screen E2 of the agreed prototype: the conversation (Chat's
  // pattern, the agent in sans under its @name) beside "Your new spark", the brief as it fills in, each line with where
  // it came from. Each answer is a run, so a reply takes a moment: the page says one is coming and follows it. The
  // interview works by typing, or by tapping the replies the agent suggests; a line is changed by editing it or by
  // saying so. Where the spark looks is "Your Reader", or "Your Reader and the web": never a query, a feed or a sender.
  import { onMount, tick, untrack } from 'svelte';
  import { api, HttpError } from '../lib/api';
  import { type Message, type Thread, onItsWay, open, turnLabel } from '../lib/chat';
  import { type BriefLine, type Draft, type Weekday, WEEKDAYS, briefLines, checkInLine, chosen, namedIds, under } from '../lib/desk';
  import { renderMarkdown } from '../lib/markdown';
  import { toast } from '../lib/toasts.svelte';

  // Talking a spark over is the same page for a draft of an existing spark: its brief loaded, saved over the spark.
  let { id, onadded }: { id: number; onadded: (spark: number) => void } = $props();

  let draft = $state<Draft | null>(null);
  let thread = $state<Thread | null>(null);
  let failed = $state('');
  let text = $state('');
  let sending = $state(false);
  let composer = $state<HTMLTextAreaElement>();
  let editing = $state<BriefLine['key'] | null>(null);
  let edited = $state('');
  let day = $state<Weekday>('mon'); // a weekly spark's, edited beside its cadence
  let code = $state('');
  let name = $state('');
  let codeError = $state('');
  let codeInput = $state<HTMLInputElement>();
  let adding = $state(false);

  const coming = $derived(thread ? open(thread.messages) : false);
  // What the live region says: that a reply is coming, then that it came. Only when one was coming.
  let said = $state('');
  let wasComing = false;
  $effect(() => {
    if (coming) said = 'Your chief of staff is replying…';
    else if (wasComing) said = 'Your chief of staff replied';
    wasComing = coming;
  });
  // The titles of the documents your loam-written messages name by id: shown beside them, as text.
  let titles = $state<Record<string, string>>({});
  $effect(() => {
    const wanted = [...new Set((thread?.messages ?? []).filter((m) => m.author_id === 0).flatMap((m) => namedIds(m.text)))]
      .filter((d) => !(d in untrack(() => titles)));
    if (!wanted.length) return;
    api.get<{ titles: Record<string, string> }>(`/desk/titles?${wanted.map((d) => `id=${d}`).join('&')}`)
      .then((r) => (titles = { ...titles, ...r.titles }), () => {});
  });
  const lines = $derived(draft ? briefLines(draft) : []);
  // What loam shows under the agent's messages: the examples under the one that asked about them, and at confirm
  // its own Add to the Desk (Save changes) under the one that proposed it. A reply the agent suggests never adds a spark.
  const examplesUnder = $derived(draft?.examples.length && thread ? under(draft.examples_message_id, thread.messages) : null);
  const addUnder = $derived(draft?.step === 'confirm' && thread ? under(draft.step_message_id, thread.messages) : null);
  const over = $derived(draft?.spark_id ?? null); // the spark talked over, or null for a new one

  async function load() {
    try {
      // The thread first, then the draft: the draft is never older than the thread, so what it places (the examples,
      // Add to the Desk) never goes under a message it has since moved on from.
      const conversation = draft?.conversation_id ?? (await api.get<Draft>(`/desk/drafts/${id}`)).conversation_id;
      const t = await api.get<Thread>(`/chat/conversations/${conversation}`);
      const d = await api.get<Draft>(`/desk/drafts/${id}`);
      if (draft?.code !== d.code || !code) code = d.code ?? code;
      if (draft?.name !== d.name || !name) name = d.name ?? name;
      [draft, thread] = [d, t];
      if (!code && name) void propose();
    } catch (err) {
      failed = err instanceof HttpError && err.status === 404 ? 'This spark isn’t in the making any more.' : 'Couldn’t load the interview';
    }
  }

  // While a reply is on its way, ask again every 2 s: each answer is a run, which takes a moment.
  $effect(() => {
    if (!coming) return;
    const timer = setInterval(() => void load(), 2_000);
    return () => clearInterval(timer);
  });

  onMount(() => void load());

  async function send(message: string) {
    if (!draft || !message.trim() || sending) return;
    sending = true;
    try {
      thread = await api.post<Thread>(`/chat/conversations/${draft.conversation_id}/messages`, { text: message.trim() });
      text = '';
    } catch (err) {
      toast(err instanceof HttpError ? err.message : 'Couldn’t send that', { tone: 'error' });
    } finally {
      sending = false;
    }
  }

  async function judge(document_id: string, verdict: 'yes' | 'no') {
    try {
      draft = await api.post<Draft>(`/desk/drafts/${id}/verdicts`, { document_id, verdict });
      await load();
    } catch (err) {
      toast(err instanceof HttpError ? err.message : 'Couldn’t send that', { tone: 'error' });
    }
  }

  async function patch(body: Record<string, unknown>): Promise<boolean> {
    try {
      draft = await api.patch<Draft>(`/desk/drafts/${id}`, body);
      return true;
    } catch (err) {
      if (err instanceof HttpError && 'code' in body) codeError = err.message;
      else toast(err instanceof HttpError ? err.message : 'Couldn’t change the brief', { tone: 'error' });
      return false;
    }
  }

  async function propose() {
    if (!name.trim()) return;
    code = (await api.get<{ code: string }>(`/desk/code?name=${encodeURIComponent(name.trim())}`)).code;
  }

  async function saveCode() {
    codeError = '';
    const c = code.trim().toUpperCase();
    if (c && c !== draft?.code && !(await patch({ code: c }))) return;
    code = c;
  }

  async function saveName() {
    if (name.trim() && name.trim() !== draft?.name && (await patch({ name: name.trim() })) && !draft?.code) await propose();
  }

  function edit(line: BriefLine) {
    if (line.key === 'starts_from' || !draft) return;
    editing = line.key;
    day = draft.brief.weekday ?? 'mon';
    edited = line.key === 'cadence' ? (draft.brief.cadence ?? 'daily')
      : line.key === 'follows' ? (draft.brief.follows ?? '') : (draft.brief[line.key] ?? []).join('\n');
  }

  async function saveLine() {
    if (!editing) return;
    const value = editing === 'follows' || editing === 'cadence' ? edited.trim() : edited.split('\n').map((l) => l.trim()).filter(Boolean);
    const weekday = editing === 'cadence' && value === 'weekly' ? { weekday: day } : {}; // Monday is kept as none (Brief.dumped)
    if (await patch({ [editing]: value, ...weekday })) editing = null;
  }

  async function add() {
    if (adding) return;
    adding = true;
    try {
      await saveCode();
      if (codeError) return await showCodeError();
      if (name.trim() && name.trim() !== draft?.name) await patch({ name: name.trim() });
      const spark = await api.post<{ id: number }>(`/desk/drafts/${id}/spark`);
      onadded(spark.id);
    } catch (err) {
      if (err instanceof HttpError && err.status === 409) {
        codeError = err.message;
        await showCodeError();
      } else toast(err instanceof HttpError ? err.message : 'Couldn’t add it to the Desk', { tone: 'error' });
    } finally {
      adding = false;
    }
  }

  /** A refused code, from the chat's Add to the Desk too: on a phone the panel is below the chat, so go to it. */
  async function showCodeError() {
    await tick();
    codeInput?.focus();
    codeInput?.scrollIntoView({ block: 'center' });
  }

  async function discard() {
    try {
      await api.del(`/desk/drafts/${id}`);
      location.hash = over ? `#/desk/${over}` : '#/desk';
    } catch (err) {
      toast(err instanceof HttpError ? err.message : 'Couldn’t discard it', { tone: 'error' });
    }
  }

  async function keepTalking() {
    await tick();
    composer?.focus();
  }

  function keydown(e: KeyboardEvent) {
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      void send(text);
    }
  }

  /** The next message of yours after `i`, if any: what answered its question. */
  const after = (messages: Message[], i: number) => messages.slice(i + 1).find((m) => m.author_id === 0)?.text;
</script>

{#if failed}
  <p class="muted" role="alert">{failed} <a href="#/desk">Back to the Desk</a></p>
{:else if !draft || !thread}
  <p class="muted">Loading…</p>
{:else}
  <div class="interview">
    <section class="talk" aria-label="Conversation with your chief of staff">
      <p class="sr-only" aria-live="polite">{said}</p>
      <ol class="messages">
        {#each thread.messages as m, i (m.id)}
          {#if m.author_id === 0}
            <li class="mine"><div class="bubble">{m.text}</div>
              {#if namedIds(m.text).some((d) => titles[d])}
                <ul class="named" aria-label="The documents it names">
                  {#each namedIds(m.text) as d (d)}{#if titles[d]}<li>{titles[d]}</li>{/if}{/each}
                </ul>
              {/if}</li>
          {:else if onItsWay(m)}
            <li class="reply coming"><span class="who">@{m.author}</span>
              {#if m.partial}<div class="say">{@html renderMarkdown(m.partial)}</div>{/if}
              <span class="state">{turnLabel(m)}</span></li>
          {:else if m.state === 'failed'}
            <li class="reply"><span class="who">@{m.author}</span><p class="state failed">No reply: {m.error ?? 'the run failed'}. Say it again to try once more.</p></li>
          {:else}
            <li class="reply">
              <span class="who">@{m.author}</span>
              <div class="say">{@html renderMarkdown(m.text)}</div>
              {#if m.replies?.length || m.id === addUnder}
                <!-- loam's own button beside the agent's replies, never inside their group: it isn't the agent's to offer. -->
                <div class="next">
                  {#if m.id === addUnder}
                    <button type="button" class="btn primary choice" disabled={adding || coming || sending || !draft.brief.follows}
                            onclick={add}>{over ? 'Save changes' : 'Add to the Desk'}</button>
                  {/if}
                  {#if m.replies?.length}
                    {@const picked = chosen(m.replies, after(thread.messages, i))}
                    <div class="choices" role="group" aria-label="Suggested replies">
                      {#each m.replies as r (r)}
                        <button type="button" class="btn choice" aria-pressed={picked === r} disabled={picked !== null || coming || sending}
                                onclick={() => send(r)}>{r}</button>
                      {/each}
                    </div>
                  {/if}
                </div>
              {/if}
              {#if m.id === examplesUnder}
                <ul class="examples" aria-label="Examples from the last two weeks">
                  {#each draft.examples as e (e.document_id)}
                    <li class="example">
                      <div><div class="t">{e.title}</div>{#if e.source}<div class="m">{e.source}{e.minutes ? ` · ${e.minutes} min` : ''}</div>{/if}</div>
                      <div class="choices" role="group" aria-label={e.title}>
                        <button type="button" class="btn choice" aria-pressed={e.verdict === 'yes'} disabled={coming} onclick={() => judge(e.document_id, 'yes')}>Yes, this</button>
                        <button type="button" class="btn choice" aria-pressed={e.verdict === 'no'} disabled={coming} onclick={() => judge(e.document_id, 'no')}>Not this</button>
                      </div>
                    </li>
                  {/each}
                </ul>
              {/if}
            </li>
          {/if}
        {/each}
      </ol>
      <form class="composer" onsubmit={(e) => { e.preventDefault(); void send(text); }}>
        <label class="sr-only" for="desk-say">Your answer</label>
        <textarea id="desk-say" bind:this={composer} bind:value={text} rows="1" placeholder="Type your answer" onkeydown={keydown}></textarea>
        <button class="btn primary" type="submit" disabled={!text.trim() || sending}>Send</button>
      </form>
    </section>

    <aside class="newspark" aria-labelledby="desk-newspark-h">
      <h2 id="desk-newspark-h">{over ? 'Your spark' : 'Your new spark'}</h2>
      <div class="card">
        <div class="names">
          <label class="field"><span>Code</span>
            <input class="input mono" maxlength="3" bind:this={codeInput} bind:value={code} onchange={saveCode} aria-invalid={codeError ? 'true' : undefined}
                   aria-describedby={codeError ? 'desk-code-error' : undefined} /></label>
          <label class="field"><span>Name</span><input class="input" maxlength="60" bind:value={name} onchange={saveName} /></label>
        </div>
        {#if codeError}<p class="error" id="desk-code-error" role="alert">{codeError}</p>{/if}
        <p class="hint">The brief, as you talk. Change a line by editing it, or by saying so.</p>
        <ul class="lines">
          {#each lines as l (l.key)}
            <li>
              {#if editing === l.key}
                <form class="editor" onsubmit={(e) => { e.preventDefault(); void saveLine(); }}>
                  <label class="field"><span>{l.label}</span>
                    {#if l.key === 'cadence'}
                      <select class="input" bind:value={edited}>
                        <option value="daily">Every morning</option><option value="weekly">Weekly</option>
                        <option value="when-it-matters">Only when something big happens</option>
                      </select>
                    {:else}
                      <textarea class="input" rows={l.key === 'follows' ? 2 : 3} bind:value={edited}></textarea>
                      {#if l.key !== 'follows'}<span class="p">One per line</span>{/if}
                    {/if}
                  </label>
                  {#if l.key === 'cadence' && edited === 'weekly'}
                    <label class="field"><span>Day</span>
                      <select class="input" bind:value={day}>
                        {#each Object.entries(WEEKDAYS) as [k, label] (k)}<option value={k}>{label}</option>{/each}
                      </select>
                    </label>
                  {/if}
                  <div class="actions"><button class="btn primary" type="submit">Save</button><button class="btn quiet" type="button" onclick={() => (editing = null)}>Cancel</button></div>
                </form>
              {:else}
                <button type="button" class="line" onclick={() => edit(l)} disabled={l.key === 'starts_from'}>
                  <span class="k">{l.label}</span><span class="v">{l.value}</span>{#if l.from}<span class="p">{l.from}</span>{/if}
                </button>
              {/if}
            </li>
          {/each}
        </ul>
        {#if over}<p class="notice" role="note"><strong>Nothing changes until you press Save changes.</strong> Then the brief above applies from the next
          page; pages already published stay as they are.</p>
        {:else}<p class="hint">{checkInLine(draft)}</p>{/if}
        <div class="actions">
          <button class="btn primary" type="button" onclick={add} disabled={adding || !draft.brief.follows}>{over ? 'Save changes' : 'Add to the Desk'}</button>
          <button class="btn" type="button" onclick={keepTalking}>Keep talking</button>
          <button class="btn quiet" type="button" onclick={discard}>{over ? 'Leave it as it is' : 'Discard'}</button>
        </div>
      </div>
    </aside>
  </div>
{/if}

<style>
  .muted { color: var(--ink-3); }
  .interview { display: grid; gap: var(--s5); padding-top: var(--s5); }
  @container (min-width: 860px) { .interview { grid-template-columns: minmax(0, 1.7fr) minmax(280px, 1fr); align-items: start; } }
  .talk { min-width: 0; display: flex; flex-direction: column; background: var(--surface); border: 1px solid var(--line); border-radius: var(--radius); }
  .messages { list-style: none; margin: 0; padding: var(--s5); display: flex; flex-direction: column; gap: var(--s5); font-size: var(--fs-lg); line-height: 1.55; }
  .reply { display: flex; flex-direction: column; align-items: flex-start; gap: var(--s2); max-width: 100%; }
  .who { font-size: var(--fs-sm); font-weight: 600; color: var(--ink-2); }
  .say { overflow-wrap: anywhere; max-width: 100%; }
  .say :global(p) { margin: 0 0 0.6em; }
  .say :global(p:last-child) { margin-bottom: 0; }
  .state { font-size: var(--fs-sm); color: var(--ink-3); }
  .failed { color: var(--danger); margin: 0; }
  .mine { align-self: flex-end; max-width: 85%; }
  .bubble { padding: var(--s2) var(--s3); border-radius: 12px 12px 4px 12px; background: var(--accent-soft); overflow-wrap: anywhere; white-space: pre-wrap; }
  .named { list-style: none; margin: var(--s1) 0 0; padding: 0; text-align: right; font: 400 var(--fs-sm) / 1.4 var(--serif); color: var(--ink-2);
           overflow-wrap: anywhere; }
  .choices { display: flex; flex-wrap: wrap; gap: var(--s2); }
  .choice { min-height: 44px; height: auto; padding: var(--s2) var(--s4); text-align: left; background: var(--surface); }
  .next { display: flex; flex-wrap: wrap; gap: var(--s2); }
  .choice.primary { background: var(--accent); color: var(--accent-ink); }
  .choice[aria-pressed='true'] { background: var(--accent-soft); border-color: var(--accent); color: var(--ink); font-weight: 600; opacity: 1; }
  .examples { list-style: none; margin: 0; padding: 0; display: grid; gap: var(--s2); align-self: stretch; font: var(--fs-md) / 1.45 var(--font); }
  .example { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s2) var(--s4); padding: var(--s3); border: 1px solid var(--line); border-radius: var(--radius);
             background: var(--paper); }
  .example > div:first-child { flex: 1 1 240px; min-width: 0; }
  .example .t { font: 400 17px / 1.3 var(--serif); overflow-wrap: break-word; }
  .example .m { margin-top: 2px; font-size: var(--fs-sm); color: var(--ink-3); }
  .composer { display: flex; align-items: flex-end; gap: var(--s2); padding: var(--s3) var(--s4); border-top: 1px solid var(--line); }
  .composer textarea { flex: 1; min-width: 0; min-height: 44px; max-height: 40vh; resize: none; field-sizing: content; padding: 11px var(--s3);
                       border: 1px solid var(--line); border-radius: var(--radius); background: var(--raised); font-size: var(--fs-lg); line-height: 1.4; outline: none; }
  .composer textarea:focus { border-color: var(--accent); box-shadow: 0 0 0 3px var(--accent-soft); }
  .newspark { display: grid; gap: var(--s3); min-width: 0; }
  h2 { margin: 0; font-size: var(--fs-lg); font-weight: 700; }
  .card { min-width: 0; padding: var(--s4); background: var(--surface); border: 1px solid var(--line); border-radius: var(--radius); }
  .names { display: grid; grid-template-columns: 84px minmax(0, 1fr); gap: var(--s2); }
  .field { display: grid; gap: 6px; }
  .field > span { font-size: var(--fs-sm); font-weight: 500; color: var(--ink-2); }
  .card .input { height: 44px; width: 100%; font-size: var(--fs-lg); }
  .card textarea.input { height: auto; padding: var(--s2) var(--s3); line-height: 1.4; resize: vertical; }
  .mono { font-family: var(--mono); font-weight: 600; text-transform: uppercase; letter-spacing: 0.06em; }
  .error { margin: var(--s2) 0 0; color: var(--danger); font-size: var(--fs-sm); }
  .hint { margin: var(--s3) 0 var(--s1); font-size: var(--fs-sm); color: var(--ink-3); }
  .card .notice { margin: var(--s3) 0 0; font-size: var(--fs-md); color: var(--ink); }
  .lines { list-style: none; margin: 0; padding: 0; }
  .line { width: 100%; min-height: 44px; display: grid; gap: 2px; padding: var(--s3) var(--s2); border: 0; border-top: 1px solid var(--line); border-radius: 0;
          background: none; text-align: left; color: var(--ink); }
  .line:hover:not(:disabled) { background: var(--hover); }
  .line:disabled { cursor: default; opacity: 1; }
  .line .k { font-size: var(--fs-xs); font-weight: 600; letter-spacing: 0.06em; text-transform: uppercase; color: var(--ink-3); }
  .line .v { font-size: var(--fs-lg); line-height: 1.45; overflow-wrap: anywhere; }
  .p { font-size: var(--fs-sm); color: var(--ink-3); }
  .editor { display: grid; gap: var(--s2); padding: var(--s3) 0; border-top: 1px solid var(--line); }
  .actions { display: flex; flex-wrap: wrap; gap: var(--s2); margin-top: var(--s3); }
  .actions :global(.btn) { min-height: 44px; }
  @media (max-width: 760px) { .messages { padding: var(--s4); } }
</style>
