import { expect, type Locator, type Page } from '@playwright/test';

type Goal = {
  id: string; title: string; horizon: string | null; period_start: string | null; start_time: string | null; end_time: string | null;
  color: string | null; done_date: string | null; parent_id: string | null; tags: string[]; recurring: boolean; series_id: string | null;
  occurrence_date: string | null; created_at: string; notes_md: string; sort_period: number; private: boolean; ceiling: string | null;
};

/** Read every goal straight from the API, bypassing the UI, to check what was really saved. The window is
 *  wide but bounded: the API refuses windows that would expand a daily series for decades. */
export async function savedGoals(page: Page, query = 'from=2020-01-01&to=2035-01-01&include=subtree'): Promise<Goal[]> {
  const res = await page.request.get(`/ui/api/goals?${query}`);
  return (await res.json()).goals;
}

/** Collects Content-Security-Policy violations reported to the console. */
export function watchCsp(page: Page): string[] {
  const violations: string[] = [];
  page.on('console', (m) => /Content Security Policy/i.test(m.text()) && violations.push(m.text()));
  return violations;
}

/** The headers the SPA sends with a write: its CSRF token, and the server's Origin (not page.url()'s, which is
 *  about:blank before the first goto, so its Origin is null and the write is refused): the worker's own server's,
 *  which answered. */
export async function writeHeaders(page: Page) {
  const me = await page.request.get('/ui/api/me');
  const { csrf_token } = await me.json();
  return { 'X-CSRF-Token': csrf_token, Origin: new URL(me.url()).origin };
}

export async function createGoal(page: Page, body: Record<string, unknown>): Promise<Goal> {
  const res = await page.request.post('/ui/api/goals', { data: body, headers: await writeHeaders(page) });
  if (res.status() !== 201) throw new Error(`setup: POST goal ${body.title}: ${res.status()} ${await res.text()}`);
  return res.json();
}

/** Delete the goals a spec made in the current period, so later specs' columns aren't pushed below the fold. A delete
 *  that fails fails the test, after the others are tried: goals left behind were the cascade. */
export async function removeGoals(page: Page, match: (title: string) => boolean) {
  const headers = await writeHeaders(page);
  for (const g of (await savedGoals(page)).filter((g) => match(g.title))) {
    const res = await page.request.delete(`/ui/api/goals/${g.id}`, { headers });
    expect.soft(res.ok(), `cleanup: DELETE goal ${g.title}: ${res.status()}`).toBe(true);
  }
}

/** Delete an agent's chats, archived ones too, in every section: the list leaves those out, and chat.spec.ts
 *  starts from none. */
export async function removeChats(page: Page, agentId: number) {
  type Listed = { groups: { id: number }[]; conversations: { id: string; agent_id: number }[] };
  const headers = await writeHeaders(page);
  const list = async (path: string) => (await (await page.request.get(path)).json()) as Listed;
  const live = await list('/ui/api/chat/conversations');
  const archived = await Promise.all(['ungrouped', ...live.groups.map((g) => g.id)]
    .map((group) => list(`/ui/api/chat/conversations?archived=true&group=${group}`)));
  const ids = [live, ...archived].flatMap((l) => l.conversations).filter((c) => c.agent_id === agentId).map((c) => c.id);
  for (let i = 0; i < ids.length; i += 100) { // at most 100 a delete (the DELETE_MAX)
    const res = await page.request.post('/ui/api/chat/conversations/delete', { data: { ids: ids.slice(i, i + 100) }, headers });
    expect.soft(res.ok(), `cleanup: delete ${ids.length} chats: ${res.status()}`).toBe(true);
  }
}

/** `at` (the Reader's article unless another is given: a note's reading view or editor) laid out in its own
 *  faces. They swap in (font-display: swap), and Garamond sets the line narrower than the fallback serif: a measure from
 *  before the swap points a word or so off, and a link moves a pixel or two, so a click or tap on it finds it
 *  unstable and retries scrolled to it. Laid out first: `document.fonts.ready` waits only for the loads already
 *  started, and a face starts loading when a layout first needs it. */
export const facesLoaded = (page: Page, at: Locator = page.locator('article .body')) => at.evaluate(async (el) => {
  el.getBoundingClientRect();
  await document.fonts.ready;
});

/** Where the first and the last character of `text` are on screen in the Reader's article, for a mouse to press, drag
 *  or Shift-click there; measured in its own faces. */
export const ends = async (page: Page, text: string) => {
  await facesLoaded(page);
  return page.locator('article .body').evaluate((body, wanted) => {
    const w = document.createTreeWalker(body, NodeFilter.SHOW_TEXT);
    for (let n = w.nextNode(); n; n = w.nextNode()) {
      const i = (n as Text).data.indexOf(wanted);
      if (i < 0) continue;
      const box = (at: number) => {
        const r = document.createRange();
        r.setStart(n, at);
        r.setEnd(n, at + 1);
        return r.getBoundingClientRect();
      };
      const [a, z] = [box(i), box(i + wanted.length - 1)];
      return { from: { x: a.left + 1, y: a.top + a.height / 2 }, to: { x: z.right - 1, y: z.top + z.height / 2 } };
    }
    throw new Error(`${wanted} isn't in the article`);
  }, text);
};

/** Calendar's Day | Week switch atop its list (docs/UI.md), on the mode that's showing. Below 860 px the list
 *  folds into its strip, the switch with it: attached, not visible (display: none, which role queries skip unless told
 *  to include it), until calendarList opens it. */
export const focusOn = (page: Page, mode: 'Day' | 'Week') =>
  page.getByRole('group', { name: 'Focus', includeHidden: true }).getByRole('button', { name: mode, pressed: true, includeHidden: true });

/** Calendar's strip below 860 px: "Calendar: show the list, 2 unplanned" folded, "Calendar, 2 unplanned" open. */
export const calendarStrip = (page: Page) =>
  page.getByRole('button', { name: /^Calendar(: show the list)?, \d+ unplanned$/, includeHidden: true }); // hidden when wide

/** Calendar's list, opened from its strip when it's folded (below 860 px): its Day | Week switch, Unplanned. */
export async function calendarList(page: Page) {
  const strip = calendarStrip(page);
  await strip.waitFor({ state: 'attached' }); // the page rendered (a wide frame's strip is there too, hidden)
  if (await strip.isVisible() && (await strip.getAttribute('aria-expanded')) !== 'true') await strip.click();
}

/** Calendar's list folded again where it's open below the fold (on a phone it covers the day or the week). */
export async function calendarFold(page: Page) {
  const strip = calendarStrip(page);
  await strip.waitFor({ state: 'attached' });
  if (await strip.isVisible() && (await strip.getAttribute('aria-expanded')) === 'true') await strip.click();
  await expect(strip).not.toHaveAttribute('aria-expanded', 'true');
}

import { today } from '../src/lib/periods';
export const todayInLoam = (at?: string) => today('Europe/Berlin', at ? new Date(at) : undefined);

/** Where the date-sensitive specs pin the clock (pinClock), besides running at the real time: the Sunday Berlin
 *  leaves summer time (CEST → CET at 03:00), in the morning, just after midnight (still the 24th in UTC, so a UTC date
 *  shows) and after the 10:00 standup (so the event is over); a plain Sunday, the last day of an ISO week; a weekday. */
export const PINNED = ['2026-10-25T09:00:00+01:00', '2026-10-25T00:30:00+02:00', '2026-10-25T11:00:00+01:00', '2026-11-01T09:00:00+01:00', '2026-10-21T09:00:00+02:00'];

/** Briefings kept, not sent (Daily), one per closing thought, oldest first, as briefings.spec.ts makes them: an
 *  agent whose only email account is switched off posts them (409 when none of your addresses is set, else 403 from the
 *  gateway), with only the day summary and the closing line on, so what other specs left in this loam asks for
 *  no section of its own; the configuration is put back after. `code`: a fresh 6-digit code, for the account (ADR 0061).
 *  `cleanup` removes the agent and its account; the briefings stay. */
export async function keptBriefings(page: Page, name: string, closings: string[], code: string): Promise<{ cleanup: () => Promise<void> }> {
  const headers = await writeHeaders(page);
  const agent = await (await page.request.post('/ui/api/agents', { headers, data: { name, scopes: ['read', 'reading'] } })).json();
  const mail = { config: { imap_host: 'imap.example.org' }, secret_refs: { imap_username: 'MAIL_E2E_USERNAME', imap_password: 'MAIL_E2E_PASSWORD' } };
  const account = await (await page.request.post('/ui/api/accounts', {
    headers, data: { code, connector: 'imap-smtp', name: `${name}@`, type: 'agent', agent_id: agent.id, ...mail } })).json();
  const cleanup = async () => {
    expect.soft((await page.request.delete(`/ui/api/accounts/${account.id}`, { headers })).ok(), `cleanup: DELETE account ${account.id}`).toBe(true);
    expect.soft((await page.request.delete(`/ui/api/agents/${agent.id}`, { headers })).ok(), `cleanup: DELETE agent ${agent.id}`).toBe(true);
  };
  try {
    const grant = await page.request.patch(`/ui/api/agents/${agent.id}`, { headers, data: { grants: [{ account_id: account.id, level: 'send' }] } });
    if (!grant.ok()) throw new Error(`grant: ${grant.status()}`);
    const { token } = await (await page.request.post(`/ui/api/agents/${agent.id}/tokens`, { headers })).json();
    const config = (await (await page.request.get('/ui/api/briefing/config')).json()).config;
    const two = { ...config, sections: config.sections.map((s: { key: string }) => ({ ...s, on: ['day_summary', 'closing_thought'].includes(s.key) })) };
    if (!(await page.request.put('/ui/api/briefing/config', { headers, data: two })).ok()) throw new Error('briefing config');
    try {
      for (const closing_thought of closings) {
        const res = await page.request.post('/api/v1/briefing', {
          headers: { Authorization: `Bearer ${token}` },
          data: { sections: { day_summary: 'Just the **E2E** task.', closing_thought }, themes: [] },
        });
        if (![403, 409].includes(res.status())) throw new Error(`briefing: ${res.status()} ${await res.text()}`); // kept, not sent
      }
    } finally {
      await page.request.put('/ui/api/briefing/config', { headers, data: config });
    }
  } catch (e) {
    await cleanup();
    throw e;
  }
  return { cleanup };
}

/** A theme's tabs across the top of its pages: `Plan`, `Read`, `Explore` or `Do`. */
export const themeTabs = (page: Page, theme: string) => page.getByRole('navigation', { name: theme, exact: true });

/** A page as a person reaches it: its theme in the left bar (or, with `phone`, the tab bar), then its tab across
 *  the top. */
export async function openPage(page: Page, theme: string, tab: string, phone = false) {
  await page.getByRole('navigation', { name: phone ? 'Sections' : 'Main' }).getByRole('link', { name: theme, exact: true }).click();
  await themeTabs(page, theme).getByRole('link', { name: tab, exact: true }).click();
}

/** One of a note's actions under its ⋯ (Knowledge's top line, #118): Markdown or Preview, Rename or move, Share, Delete. */
export async function noteAction(pane: Locator, name: string) {
  await pane.getByRole('button', { name: 'More actions' }).click();
  await pane.getByRole('menu', { name: 'More actions' }).getByRole('menuitem', { name, exact: true }).click();
}

/** A row of a note's colophon (#118), its value by its label: Last updated, Created, Sources, Tagged, Related, Linked
 *  from, Kept in. */
export const colophonRow = (pane: Locator, label: string) =>
  pane.locator('footer[aria-label="About this note"] dl > div').filter({ has: pane.page().locator('dt').getByText(label, { exact: true }) }).locator('dd');
