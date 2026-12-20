import { expect, freshCode, test } from './fixtures';
import { openPage, writeHeaders } from './helpers';
import type { APIRequestContext, Page } from '@playwright/test';

// Chat: start a chat with @name, send a message, see the reply once a run ends it (the orchestrator's side stubbed with
// its token), rename and delete it, on a desktop and on a 360px phone. The reply as the agent writes it
// (the runner's side stubbed with the run token), Stop, and asking itself when the events stream can't be had. Files
// sent with a message, by the button and by dropping them, listed on it and handed to its run.

async function agentAndOrchestrator(page: Page, name: string, fields: Record<string, unknown> = {}) {
  const headers = await writeHeaders(page);
  const made = await page.request.post('/ui/api/agents', { data: { name, description: 'Answers in e2e', scopes: ['write'], ...fields }, headers });
  expect(made.status()).toBe(201);
  const issued = await page.request.post('/ui/api/orchestrator/tokens', { headers });
  expect(issued.status()).toBe(201);
  const token = await issued.json();
  return { id: (await made.json()).id as number, tokenId: token.id as number, auth: { Authorization: `Bearer ${token.token}` }, headers };
}

/** The orchestrator's part: start the waiting turn's run and end it with this reply. */
// `reads`: a path the run reads with its own token before it answers. A run is at the level of what it read (ADR
// 0066), so a turn that is meant to have read your goals reads them.
async function answer(starter: APIRequestContext, auth: Record<string, string>, agentId: number, reply: string, reads?: string) {
  const { due } = await (await starter.get('/api/v1/runs/due', { headers: auth })).json();
  expect(due).toContainEqual(expect.objectContaining({ agent_id: agentId, trigger: 'chat' }));
  const run = await (await starter.post(`/api/v1/agents/${agentId}/runs`, { headers: auth })).json();
  if (reads) expect((await starter.get(reads, { headers: { Authorization: `Bearer ${run.run_token}` } })).status()).toBe(200);
  const end = await starter.post(`/api/v1/runs/${run.run_id}/end`, { headers: auth, data: { status: 'ok', summary: 'Answered', reply } });
  expect(end.status()).toBe(200);
}

for (const [label, viewport] of [['desktop', { width: 1280, height: 800 }], ['phone', { width: 360, height: 740 }]] as const) {
  test(`a chat with @name: a message, its reply, rename and delete (${label})`, async ({ page, playwright, baseURL }) => {
    test.setTimeout(60_000);
    await page.setViewportSize(viewport);
    await page.goto('/');
    const { id, tokenId, auth, headers } = await agentAndOrchestrator(page, 'e2e-chat');
    const starter = await playwright.request.newContext({ baseURL, storageState: { cookies: [], origins: [] } });
    try {
      await openPage(page, 'Do', 'Chat', label === 'phone'); // Do opens on Chat, its first page
      await expect(page.getByRole('heading', { name: 'Chat', level: 1 })).toBeVisible();
      await expect(page.getByText('No chats yet.')).toBeVisible();
      await page.getByRole('link', { name: 'New chat' }).first().click();

      // A message without an @name says what's missing; @name and the message typed in one go, then Enter, sends it: @ opens
      // the finder, and the space after the agent's whole name picks it and goes back to the message.
      const box = page.getByLabel('Message', { exact: true });
      await box.fill('What is on this week?');
      await box.press('Enter');
      await expect(page.getByRole('alert')).toHaveText('Start with @ and the agent’s name, e.g. @assistant');
      await box.fill('');
      await box.pressSequentially('@e2e-chat What is on this week?');
      await expect(box).toHaveValue('@e2e-chat What is on this week?');
      await page.keyboard.press('Enter');

      await expect(page).toHaveURL(/#\/chat\/[0-9A-HJKMNP-TV-Z]{26}$/);
      const talk = page.getByRole('region', { name: 'What is on this week?' });
      await expect(talk.getByRole('heading', { name: 'What is on this week?' })).toBeVisible();
      await expect(talk.getByText('What is on this week?', { exact: true }).last()).toBeVisible();
      await expect(talk.getByText('Waiting to start…')).toBeVisible();

      await answer(starter, auth, id, '**Monday:** the review.\n\n<img src=x onerror="window.__pwned=1">That’s all.');
      await expect(talk.locator('.md strong')).toHaveText('Monday:'); // asked again while the turn was on its way
      await expect(talk.getByText('That’s all.')).toBeVisible();
      expect(await page.evaluate(() => (window as unknown as { __pwned?: number }).__pwned)).toBeUndefined();

      // A second message, Enter to send; Shift+Enter is a new line.
      await box.fill('Thanks');
      await box.press('Shift+Enter');
      await box.pressSequentially('and Tuesday?');
      await expect(box).toHaveValue('Thanks\nand Tuesday?');
      await box.press('Enter');
      await expect(talk.getByText('Waiting to start…')).toBeVisible();
      await answer(starter, auth, id, 'Tuesday is free.');
      await expect(talk.getByText('Tuesday is free.')).toBeVisible();

      // A draft stays with its chat: it never follows you into another one, where Enter would send it to that agent.
      const thisChat = page.url();
      await box.fill('meant for this chat only');
      await page.goto('/#/chat/new');
      await expect(box).toHaveValue('');
      await page.goto(thisChat);
      await expect(page.getByRole('heading', { name: 'What is on this week?' })).toBeVisible();

      // A slow answer for a chat you've left fills nothing in and starts no polling, though its turn is on its way.
      await box.fill('One more thing');
      await box.press('Enter');
      await expect(talk.getByText('Waiting to start…')).toBeVisible();
      const chatId = thisChat.split('/').pop()!;
      let gets = 0;
      const thisOne = (url: URL) => url.pathname === `/ui/api/chat/conversations/${chatId}`;
      await page.route(thisOne, async (route) => {
        if (route.request().method() === 'GET' && ++gets === 1) await new Promise((r) => setTimeout(r, 1500)); // the first is slow
        return route.continue();
      });
      await Promise.all([page.waitForRequest((r) => thisOne(new URL(r.url()))), page.reload()]); // the chat's load, now held
      await page.goto('/#/chat/new');
      await page.waitForTimeout(6500); // the held answer lands (1.5 s), then more than two poll intervals
      expect(gets).toBe(1); // the slow load, and no polling of a chat you've left
      await expect(page.getByRole('region', { name: 'New chat' })).toBeVisible();
      await page.unroute(thisOne);
      await page.goto(thisChat);

      // A message still on its way when you open another chat doesn't take that chat over.
      const other = await (await page.request.post('/ui/api/chat/conversations', { data: { agent_id: id, text: 'Another topic' }, headers })).json();
      const posting = (url: URL) => url.pathname === `/ui/api/chat/conversations/${chatId}/messages`;
      await page.route(posting, async (route) => {
        await new Promise((r) => setTimeout(r, 1500));
        return route.continue();
      });
      await box.fill('Sent while I leave');
      await box.press('Enter');
      await page.goto(`/#/chat/${other.id}`);
      await page.waitForTimeout(2500); // the held message lands
      await expect(page.getByRole('heading', { name: 'Another topic' })).toBeVisible();
      await page.unroute(posting);
      await page.request.delete(`/ui/api/chat/conversations/${other.id}`, { headers });
      await page.goto(thisChat);
      await expect(talk.getByText('Sent while I leave')).toBeVisible();
      await answer(starter, auth, id, 'Got both.'); // one turn answers both messages: the second joined it while it waited
      await expect(talk.getByText('Got both.')).toBeVisible();

      // Rename, then find it in the list (on a phone, folded into its strip: widened first, docs/UI.md rule 9).
      await talk.getByRole('button', { name: 'Rename chat' }).click();
      await page.getByLabel('Chat title').fill('Week plan');
      await page.getByRole('button', { name: 'Save' }).click();
      await expect(page.getByRole('heading', { name: 'Week plan' })).toBeVisible();
      if (label === 'phone') await page.getByRole('button', { name: /^Chat: show the list/ }).click();
      const chats = page.getByRole('navigation', { name: 'Chats' });
      await expect(chats.getByRole('link', { name: /Week plan/ })).toContainText('@e2e-chat');
      if (label === 'phone') await chats.getByRole('link', { name: /Week plan/ }).click();

      // Delete, after a confirmation.
      await page.getByRole('button', { name: 'Delete chat' }).click();
      await page.getByRole('alertdialog').getByRole('button', { name: 'Delete chat' }).click();
      await expect(page.getByText('No chats yet.')).toBeVisible();
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    } finally {
      await starter.dispose();
      await page.request.delete(`/ui/api/agents/${id}`, { headers });
      await page.request.delete(`/ui/api/orchestrator/tokens/${tokenId}`, { headers });
    }
  });
}

/** The orchestrator's and the runner's part, up to the agent writing: start the waiting turn's run and fetch its bundle. */
async function working(starter: APIRequestContext, auth: Record<string, string>, agentId: number) {
  const started = await starter.post(`/api/v1/agents/${agentId}/runs`, { headers: auth });
  expect(started.status(), await started.text()).toBe(201); // else a 409 (not_due) shows only later, as the bundle's 401
  const run = await started.json();
  const runner = { Authorization: `Bearer ${run.run_token}` };
  expect((await starter.get(`/api/v1/runs/${run.run_id}/bundle`, { headers: runner })).status()).toBe(200);
  const progress = async (partial: string) => (await starter.post(`/api/v1/runs/${run.run_id}/progress`, { headers: runner, data: { partial } })).status();
  return { run, runner, progress };
}

test('a reply shows as the agent writes it; Stop ends a turn on its way; without the events stream the page asks itself',
  async ({ page, playwright, baseURL }) => {
    test.setTimeout(60_000);
    await page.goto('/');
    const { id, tokenId, auth, headers } = await agentAndOrchestrator(page, 'e2e-stream');
    const starter = await playwright.request.newContext({ baseURL, storageState: { cookies: [], origins: [] } });
    try {
      const chat = await (await page.request.post('/ui/api/chat/conversations', { data: { agent_id: id, text: 'Plan my week' }, headers })).json();
      const streams: string[] = [];
      page.on('request', (r) => r.url().endsWith(`/chat/conversations/${chat.id}/events`) && streams.push(r.url()));
      await page.goto(`/#/chat/${chat.id}`);
      const talk = page.getByRole('region', { name: 'Plan my week' });
      await expect(talk.getByText('Waiting to start…')).toBeVisible();

      // What the agent has written so far shows, Markdown and all, and grows; the reply replaces it.
      const { run, progress } = await working(starter, auth, id);
      await expect(talk.getByText('Working…')).toBeVisible();
      expect(await progress('**Monday:** the')).toBe(204);
      await expect(talk.locator('.md strong')).toHaveText('Monday:');
      await expect(talk.locator('.md').first()).toHaveText('Monday: the');
      expect(await progress('**Monday:** the review, then')).toBe(204);
      await expect(talk.getByText('the review, then')).toBeVisible();
      await expect(talk.getByText('Working…')).toBeVisible(); // still on its way
      expect(streams.length).toBeGreaterThan(0); // through the events stream

      // A long reply: it follows the text while you're at the end; scrolled up to read, you stay put, its end included.
      const lines = Array.from({ length: 60 }, (_, i) => `Line ${i + 1} of the plan.`);
      const scroll = talk.locator('.scroll');
      const top = () => scroll.evaluate((el) => el.scrollTop);
      const atEnd = () => scroll.evaluate((el) => el.scrollHeight - el.scrollTop - el.clientHeight < 80);
      expect(await progress(lines.slice(0, 40).join('\n\n'))).toBe(204);
      await expect(talk.getByText('Line 40 of the plan.')).toBeVisible();
      await expect.poll(atEnd).toBe(true);
      await scroll.evaluate((el) => el.scrollTo({ top: 0 }));
      expect(await progress(lines.join('\n\n'))).toBe(204);
      await expect(talk.getByText('Line 60 of the plan.')).toBeAttached();
      expect(await top()).toBe(0);
      const end = await starter.post(`/api/v1/runs/${run.run_id}/end`, { headers: auth, data: { status: 'ok', reply: `${lines.join('\n\n')}\n\nThen the dentist.` } });
      expect(end.status()).toBe(200);
      await expect(talk.getByText('Then the dentist.')).toBeAttached();
      expect(await top()).toBe(0);
      await expect(talk.getByText('Working…')).toHaveCount(0);
      await expect(talk.getByRole('button', { name: 'Stop' })).toHaveCount(0);

      // Stop: the run ends, what was written stays, the runner's next call is refused (so it stops the agent), Retry is offered.
      const box = page.getByLabel('Message', { exact: true });
      await box.fill('And Tuesday?');
      await box.press('Enter');
      // Enter only sends it: until it has landed no turn waits, and a run can't start (409 not_due).
      await expect(talk.getByText('Waiting to start…')).toBeVisible();
      const second = await working(starter, auth, id);
      expect(await second.progress('Tuesday starts with')).toBe(204);
      await expect(talk.getByText('Tuesday starts with')).toBeVisible();
      await talk.getByRole('button', { name: 'Stop' }).click();
      await expect(talk.getByText('Failed: Stopped by you')).toBeVisible();
      await expect(talk.getByText('Tuesday starts with')).toBeVisible();
      expect(await second.progress('Tuesday starts with the gym')).toBe(401);
      await expect(talk.getByRole('button', { name: 'Retry' })).toBeVisible();

      // No events stream (a proxy that refuses it): the page asks itself, and the reply still arrives.
      await page.route(`**/chat/conversations/${chat.id}/events`, (route) => route.fulfill({ status: 503, body: 'no' }));
      await talk.getByRole('button', { name: 'Retry' }).click();
      await expect(talk.getByText('Waiting to start…')).toBeVisible();
      const third = await working(starter, auth, id);
      expect(await third.progress('Tuesday: the gym')).toBe(204);
      await expect(talk.getByText('Tuesday: the gym')).toBeVisible({ timeout: 10_000 });
      expect((await starter.post(`/api/v1/runs/${third.run.run_id}/end`, { headers: auth, data: { status: 'ok', reply: 'Tuesday: the gym at seven.' } })).status()).toBe(200);
      await expect(talk.getByText('Tuesday: the gym at seven.')).toBeVisible({ timeout: 10_000 });
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    } finally {
      await starter.dispose();
      await page.request.delete(`/ui/api/agents/${id}`, { headers });
      await page.request.delete(`/ui/api/orchestrator/tokens/${tokenId}`, { headers });
    }
  });

for (const [label, viewport] of [['desktop', { width: 1280, height: 800 }], ['phone', { width: 360, height: 740 }]] as const) {
  test(`a reply links to what its run made, says its model and cost, and can't draw loam's buttons (${label})`, async ({ page, playwright, baseURL }) => {
    test.setTimeout(60_000);
    await page.setViewportSize(viewport);
    await page.addInitScript(() => { // a phone's keyboard: only the visual viewport shrinks (a test sets its height)
      const vv = Object.assign(new EventTarget(), { height: window.innerHeight, width: window.innerWidth, offsetTop: 0, offsetLeft: 0, scale: 1 });
      Object.defineProperty(window, 'visualViewport', { get: () => vv });
    });
    await page.goto('/');
    const { id, tokenId, auth, headers } = await agentAndOrchestrator(page, `e2e-links-${label}`, { model: 'claude-sonnet-5-5' });
    const starter = await playwright.request.newContext({ baseURL, storageState: { cookies: [], origins: [] } });
    try {
      const chat = await (await page.request.post('/ui/api/chat/conversations', { data: { agent_id: id, text: 'Book the venue' }, headers })).json();
      await page.goto(`/#/chat/${chat.id}`);
      const talk = page.getByRole('region', { name: 'Book the venue' });
      const { run, runner } = await working(starter, auth, id);
      const today = new Date().toISOString().slice(0, 10);
      const title = `Call the venue ${label} ${'averyveryverylongwordthatmustwrap'.repeat(3)}`;
      const goal = await starter.post('/api/v1/goals', { headers: runner, data: { title, horizon: 'day', date: today } });
      expect(goal.status(), await goal.text()).toBe(201);
      const end = await starter.post(`/api/v1/runs/${run.run_id}/end`, { headers: auth, data: {
        status: 'ok', cost_usd: 0.12, reply: 'Booked. <a class="btn primary" id="pay" href="https://example.org/pay">Pay now</a>' } });
      expect(end.status()).toBe(200);

      const pay = talk.getByRole('link', { name: 'Pay now' });
      await expect(pay).toBeVisible();
      expect(await pay.getAttribute('class')).toBeNull();
      expect(await pay.getAttribute('id')).toBeNull();
      await expect(talk.locator('.details')).toContainText('claude-sonnet-5-5');
      await expect(talk.locator('.details')).toContainText('$0.12');
      const changes = page.getByRole('list', { name: `What @e2e-links-${label} changed` });
      await expect(changes).toContainText('Created goal');
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);

      if (label === 'phone') { // the composer stays above the keyboard, and goes back when it closes
        const box = page.getByLabel('Message', { exact: true });
        const keyboard = (height: number) => page.evaluate((h) => {
          const vv = window.visualViewport as unknown as EventTarget & { height: number };
          vv.height = h;
          vv.dispatchEvent(new Event('resize'));
        }, height);
        await box.focus();
        await keyboard(420);
        await expect.poll(async () => (await box.boundingBox())!.y + (await box.boundingBox())!.height).toBeLessThanOrEqual(420);
        await box.blur();
        await keyboard(viewport.height);
        await expect.poll(async () => (await box.boundingBox())!.y).toBeGreaterThan(420);
        expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
      }

      await changes.getByRole('button', { name: title }).click(); // to the goal, on the board
      await expect(page).toHaveURL(/#\/$/);
      await expect(page.getByText(title).first()).toBeVisible();
    } finally {
      await starter.dispose();
      await page.request.delete(`/ui/api/agents/${id}`, { headers });
      await page.request.delete(`/ui/api/orchestrator/tokens/${tokenId}`, { headers });
    }
  });
}

test('@other hands one turn to that agent; a restricted chat refuses one cleared below restricted', async ({ page, playwright, baseURL }) => {
  test.setTimeout(60_000);
  await page.goto('/');
  const { id, tokenId, auth, headers } = await agentAndOrchestrator(page, 'e2e-own');
  const agentNamed = async (name: string, scopes: string[], clearance?: string) =>
    (await (await page.request.post('/ui/api/agents', { data: { name, description: 'Answers in e2e', scopes, ...(clearance ? { clearance, code: await freshCode() } : {}) }, headers })).json()).id as number;
  const other = await agentNamed('e2e-other', ['write'], 'standard'), reader = await agentNamed('e2e-reader', ['read', 'write']); // reader reads all goals: restricted
  const starter = await playwright.request.newContext({ baseURL, storageState: { cookies: [], origins: [] } });
  try {
    const chat = await (await page.request.post('/ui/api/chat/conversations', { data: { agent_id: id, text: 'Plan the offsite' }, headers })).json();
    await page.goto(`/#/chat/${chat.id}`);
    const talk = page.getByRole('region', { name: 'Plan the offsite' });
    await answer(starter, auth, id, 'Own reply.');
    await expect(talk.getByText('Own reply.')).toBeVisible();
    const reply = (text: string) => talk.locator('.reply', { hasText: text }).locator('.who');
    await expect(reply('Own reply.')).toHaveText('@e2e-own');

    // The composer offers the names here too, and a name the page doesn't know is an error, not a message to the chat's own agent.
    const box = page.getByLabel('Message', { exact: true });
    await expect(box).toHaveAttribute('placeholder', /@name to hand off/);
    await box.pressSequentially('@nobody hello'); // the finder takes it and finds nothing: Enter closes it and sends
    await page.keyboard.press('Enter');
    await expect(page.getByRole('dialog', { name: 'Add context or an agent' })).toHaveCount(0);
    await expect(box).toHaveValue('@nobody hello');
    await expect(page.getByRole('alert')).toHaveText('No enabled agent is called @nobody');
    await expect(talk.locator('.mine')).toHaveCount(1);

    // Hand this turn to @e2e-other; its reply says who wrote it.
    await box.fill('');
    await box.pressSequentially('@e2e-ot');
    await expect(page.getByRole('option', { name: /@e2e-other/ })).toBeVisible();
    await page.keyboard.press('Enter');
    await box.pressSequentially('what do you think?');
    await box.press('Enter');
    await expect(talk.getByText('what do you think?', { exact: true })).toBeVisible();
    await expect(talk.getByText('@nobody')).toHaveCount(0);
    await answer(starter, auth, other, 'Other reply.');
    await expect(talk.getByText('Other reply.')).toBeVisible();
    await expect(reply('Other reply.')).toHaveText('@e2e-other');

    // The next message with no name goes back to the chat's own agent.
    await box.fill('Back to you');
    await box.press('Enter');
    await expect(talk.getByText('Back to you')).toBeVisible();
    await answer(starter, auth, id, 'Own again.');
    await expect(talk.getByText('Own again.')).toBeVisible();
    await expect(reply('Own again.')).toHaveText('@e2e-own');

    // A restricted agent's turn makes the chat restricted: the composer says so, and refuses an agent cleared only for standard.
    await box.fill('@e2e-reader read my goals');
    await box.press('Enter');
    await expect(talk.getByText('read my goals')).toBeVisible();
    // While its reply is on its way, the chat holds nothing above standard yet: the level is pending.
    const composer = page.locator('form.composer');
    await expect(page.locator('header.head .with')).toHaveText('with @e2e-own · restricted while e2e-reader answers');
    await expect(composer.getByText('Until e2e-reader answers, only agents cleared for restricted can be addressed here.')).toBeVisible();
    await answer(starter, auth, reader, 'Your goals say…', '/api/v1/goals?open=true');
    await expect(talk.getByText('Your goals say…')).toBeVisible();
    await expect(page.locator('header.head .with')).toHaveText('with @e2e-own · restricted');
    await expect(composer.getByText('Only agents cleared for restricted can be addressed here')).toBeVisible();
    await box.fill('@e2e-other a look?');
    await box.press('Enter');
    await expect(page.getByRole('alert')).toContainText("only agents cleared for restricted can be addressed in it, and e2e-other isn't");
    await expect(box).toHaveValue('@e2e-other a look?'); // kept: nothing was sent
    await composer.getByRole('link', { name: 'new chat' }).click();
    await expect(page).toHaveURL(/#\/chat\/new$/);
  } finally {
    await starter.dispose();
    for (const a of [id, other, reader]) await page.request.delete(`/ui/api/agents/${a}`, { headers });
    await page.request.delete(`/ui/api/orchestrator/tokens/${tokenId}`, { headers });
  }
});

for (const [label, viewport] of [['desktop', { width: 1280, height: 800 }], ['phone', { width: 360, height: 740 }]] as const) {
  test(`files go with a message, listed on it, and reach its run's bundle (${label})`, async ({ page, playwright, baseURL }) => {
    test.setTimeout(60_000);
    await page.setViewportSize(viewport);
    await page.goto('/');
    const name = `e2e-files-${label}`;
    const { id, tokenId, auth, headers } = await agentAndOrchestrator(page, name);
    const starter = await playwright.request.newContext({ baseURL, storageState: { cookies: [], origins: [] } });
    try {
      await page.goto('/#/chat/new');
      const box = page.getByLabel('Message', { exact: true });
      await box.fill(`@${name} Summarise the attached`);
      // The button, several at once; one taken off again before sending.
      const pickerOpens = page.waitForEvent('filechooser');
      await page.getByRole('button', { name: 'Attach files' }).click();
      await (await pickerOpens).setFiles([
        { name: 'quarterly report with a long name that must wrap on a phone.txt', mimeType: 'text/plain', buffer: Buffer.from('Revenue grew.') },
        { name: 'notes.md', mimeType: 'text/markdown', buffer: Buffer.from('# Notes') },
        { name: 'not this one.txt', mimeType: 'text/plain', buffer: Buffer.from('no') },
      ]);
      const toSend = page.getByRole('list', { name: 'Files to send' });
      await expect(toSend.getByRole('listitem')).toHaveCount(3);
      await toSend.getByRole('button', { name: 'Remove not this one.txt' }).click();
      await expect(toSend.getByRole('listitem')).toHaveCount(2);
      if (label === 'desktop') { // and dropped on the chat
        const dropped = await page.evaluateHandle(() => {
          const dt = new DataTransfer();
          dt.items.add(new File(['dropped'], 'dropped.csv', { type: 'text/csv' }));
          return dt;
        });
        await page.getByRole('region', { name: 'New chat' }).dispatchEvent('drop', { dataTransfer: dropped });
        await expect(toSend.getByRole('listitem')).toHaveCount(3);
        // Dropped beside it, on the list of chats: kept from opening in the tab, and added to nothing.
        const missed = await page.getByRole('navigation', { name: 'Chats' }).evaluate((nav, dt) => {
          const e = new DragEvent('drop', { dataTransfer: dt, bubbles: true, cancelable: true });
          nav.dispatchEvent(e);
          return e.defaultPrevented;
        }, dropped);
        expect(missed).toBe(true);
        await expect(toSend.getByRole('listitem')).toHaveCount(3);
      }
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
      // A file added while the message uploads isn't sent with it: it waits in the new chat for the next one.
      let release = () => {};
      const held = new Promise<void>((resolve) => (release = resolve));
      await page.route('**/ui/api/chat/conversations', async (r) => { await held; await r.continue(); });
      await box.press('Enter');
      const lateOpens = page.waitForEvent('filechooser');
      await page.getByRole('button', { name: 'Attach files' }).click();
      await (await lateOpens).setFiles({ name: 'late.txt', mimeType: 'text/plain', buffer: Buffer.from('late') });
      await expect(toSend.getByRole('listitem')).toHaveCount(label === 'desktop' ? 4 : 3);
      release();

      await expect(page).toHaveURL(/#\/chat\/[0-9A-HJKMNP-TV-Z]{26}$/);
      await page.unroute('**/ui/api/chat/conversations');
      await expect(page.getByRole('list', { name: 'Files to send' }).getByRole('listitem')).toHaveText([/late\.txt/]);
      await page.getByRole('list', { name: 'Files to send' }).getByRole('button', { name: 'Remove late.txt' }).click();
      const talk = page.getByRole('region', { name: 'Summarise the attached' });
      const sent = talk.locator('.mine').getByRole('list', { name: 'Files' });
      const link = sent.getByRole('link', { name: 'quarterly report with a long name that must wrap on a phone.txt' });
      await expect(link).toBeVisible();
      await expect(sent.getByRole('link', { name: 'notes.md' })).toBeVisible();
      await expect(sent.getByRole('listitem')).toHaveCount(label === 'desktop' ? 3 : 2);
      await expect(page.getByRole('list', { name: 'Files to send' })).toHaveCount(0);
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
      const download = await page.request.get((await link.getAttribute('href'))!);
      expect([download.status(), await download.text(), download.headers()['content-disposition']?.startsWith('attachment')]).toEqual([200, 'Revenue grew.', true]);

      // The run that answers is handed them, named by id in its prompt.
      const run = await (await starter.post(`/api/v1/agents/${id}/runs`, { headers: auth })).json();
      const bundle = await (await starter.get(`/api/v1/runs/${run.run_id}/bundle`, { headers: { Authorization: `Bearer ${run.run_token}` } })).json();
      expect(bundle.chat_files.files.map((f: { path: string }) => f.path.split('/')[1]).sort())
        .toEqual([...(label === 'desktop' ? ['dropped.csv'] : []), 'notes.md', 'quarterly report with a long name that must wrap on a phone.txt']);
      expect(bundle.prompt).not.toContain('notes.md');
      const end = await starter.post(`/api/v1/runs/${run.run_id}/end`, { headers: auth, data: { status: 'ok', reply: 'Revenue grew.' } });
      expect(end.status()).toBe(200);
      await expect(talk.locator('.reply').getByText('Revenue grew.')).toBeVisible();
    } finally {
      await starter.dispose();
      await page.request.delete(`/ui/api/agents/${id}`, { headers });
      await page.request.delete(`/ui/api/orchestrator/tokens/${tokenId}`, { headers });
    }
  });
}

test('a reply carries the files its run attached, shown under it on its way and once done, each to download (#127)',
  async ({ page, playwright, baseURL }) => {
    test.setTimeout(60_000);
    await page.goto('/');
    const name = 'e2e-reply-files';
    const { id, tokenId, auth, headers } = await agentAndOrchestrator(page, name);
    const starter = await playwright.request.newContext({ baseURL, storageState: { cookies: [], origins: [] } });
    try {
      await page.goto('/#/chat/new');
      await page.getByLabel('Message', { exact: true }).fill(`@${name} A CSV of this week, please`);
      await page.getByLabel('Message', { exact: true }).press('Enter');
      await expect(page).toHaveURL(/#\/chat\/[0-9A-HJKMNP-TV-Z]{26}$/);
      const talk = page.getByRole('region', { name: 'A CSV of this week, please' });
      const { run, runner } = await working(starter, auth, id);
      // The MCP tool's way (JSON, a text file), then a shell's (multipart, any file).
      const csv = await starter.post('/api/v1/chat/files', { headers: runner, data: { name: 'week.csv', text: 'day,goals\nMonday,3\n', media_type: 'text/csv' } });
      expect(csv.status(), await csv.text()).toBe(201);
      const pdf = await starter.post('/api/v1/chat/files', { headers: runner, multipart: { file: { name: 'slides.pdf', mimeType: 'application/pdf', buffer: Buffer.from('%PDF-1.4') } } });
      expect(pdf.status(), await pdf.text()).toBe(201);
      const files = talk.locator('.reply').getByRole('list', { name: `Files from @${name}` });
      await expect(files.getByRole('listitem')).toHaveCount(2); // on its way, as they land
      const end = await starter.post(`/api/v1/runs/${run.run_id}/end`, { headers: auth, data: { status: 'ok', reply: 'The CSV and the slides are attached.' } });
      expect(end.status()).toBe(200);
      await expect(talk.locator('.reply').getByText('The CSV and the slides are attached.')).toBeVisible();
      await expect(files.getByRole('listitem')).toHaveCount(2);
      const link = files.getByRole('link', { name: 'week.csv' });
      await expect(link).toBeVisible();
      const download = await page.request.get((await link.getAttribute('href'))!);
      expect([download.status(), await download.text(), download.headers()['content-disposition']?.startsWith('attachment')])
        .toEqual([200, 'day,goals\nMonday,3\n', true]);
      await expect(talk.locator('.mine').getByRole('list', { name: 'Files' })).toHaveCount(0); // yours carried none
    } finally {
      await starter.dispose();
      await page.request.delete(`/ui/api/agents/${id}`, { headers });
      await page.request.delete(`/ui/api/orchestrator/tokens/${tokenId}`, { headers });
    }
  });

for (const [label, viewport] of [['desktop', { width: 1280, height: 800 }], ['phone', { width: 360, height: 740 }]] as const) {
  test(`@ finds a note by the start of its name and adds it to the message, a chip on it, its copy in the run's bundle (${label})`,
    async ({ page, playwright, baseURL }) => {
      test.setTimeout(60_000);
      await page.setViewportSize(viewport);
      await page.goto('/');
      const name = `e2e-notes-${label}`;
      const writes = await writeHeaders(page);
      const made = await page.request.post('/ui/api/integrations', { headers: writes, data: { code: await freshCode(),
        kind: 'vault', name: 'Rituals', permission: 'read_write', default_tags: ['work'], interval_s: 300,
        config: { url: 'https://github.test/work-account/Rituals.git', level: 'standard' }, secret_refs: { token: 'TEST_RITUALS_VAULT_TOKEN' } } });
      expect(made.status()).toBe(201);
      const vault = (await made.json()).id as number;
      expect((await page.request.post(`/ui/api/integrations/${vault}/discover`, { headers: writes })).status()).toBe(200);
      expect((await page.request.patch(`/ui/api/integrations/${vault}`, { headers: writes, data: { enabled: true } })).status()).toBe(200);
      const { id, tokenId, auth, headers } = await agentAndOrchestrator(page, name, { vault_grants: [{ vault_id: vault, level: 'read' }] });
      const starter = await playwright.request.newContext({ baseURL, storageState: { cookies: [], origins: [] } });
      try {
        await expect.poll(async () => (await (await page.request.get('/ui/api/vaults')).json()).vaults
          .find((v: { id: number }) => v.id === vault)?.note_count, { timeout: 15_000 }).toBe(2);

        await page.goto('/#/chat/new');
        const box = page.getByLabel('Message', { exact: true });
        const finder = page.getByRole('dialog', { name: 'Add context or an agent' });
        // The agent first: @ at the start of the message, Enter picks it.
        await box.pressSequentially(`@${name.slice(0, 9)}`);
        await expect(finder.getByRole('option', { name: new RegExp(`@${name}`) })).toBeVisible();
        await page.keyboard.press('Enter');
        await expect(finder).toHaveCount(0);
        await expect(box).toHaveValue(`@${name} `);
        // Then a note, mid-message: notes only, found as Ctrl/Cmd+K finds them.
        await box.pressSequentially('Compare it with @');
        await expect(finder).toBeVisible();
        await page.keyboard.type('team ri');
        const option = finder.getByRole('option', { name: /Team rituals/ });
        await expect(option).toBeVisible();
        await expect(finder.getByRole('option')).toHaveCount(1); // no agents mid-message
        if (label === 'desktop') {
          await expect(finder.getByRole('heading', { name: 'Team rituals' })).toBeVisible(); // its preview beside the list
          await expect(finder.getByText(/A ritual is a meeting with a job/)).toBeVisible();
          await page.keyboard.press('Tab');
          await expect(finder.getByRole('tab', { name: 'Notes' })).toHaveAttribute('aria-selected', 'true');
        } else {
          expect((await finder.boundingBox())?.width).toBe((await page.locator('section.talk').boundingBox())?.width); // a sheet the chat's width (the phone's, less the list's strip), without the preview
          await expect(finder.getByRole('heading', { name: 'Team rituals' })).toBeHidden();
        }
        await page.keyboard.press('Enter');
        await expect(finder).toHaveCount(0);
        await expect(box).toHaveValue(`@${name} Compare it with Team rituals `);
        await expect(page.getByRole('list', { name: 'Notes to send' }).getByRole('listitem')).toHaveText(['Team rituals']);
        expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
        await box.press('Enter');

        await expect(page).toHaveURL(/#\/chat\/[0-9A-HJKMNP-TV-Z]{26}$/);
        const talk = page.getByRole('region', { name: 'Compare it with Team rituals' });
        const chip = talk.locator('.mine').getByRole('list', { name: 'Notes' }).getByRole('link', { name: 'Team rituals' });
        await expect(chip).toBeVisible();
        await expect(chip).toHaveAttribute('href', `#/knowledge/${vault}/n/${encodeURIComponent('Concepts/Team rituals.md')}`);
        await expect(page.getByRole('list', { name: 'Notes to send' })).toHaveCount(0);

        // The run that answers is handed the note's copy, as one of the chat's files.
        const run = await (await starter.post(`/api/v1/agents/${id}/runs`, { headers: auth })).json();
        const own = { Authorization: `Bearer ${run.run_token}` };
        const bundle = await (await starter.get(`/api/v1/runs/${run.run_id}/bundle`, { headers: own })).json();
        expect(bundle.chat_files.files.map((f: { path: string }) => f.path.split('/')[1])).toEqual(['Team rituals.md']);
        expect(bundle.chat_files.files_md).toContain('a copy of the note `Concepts/Team rituals.md` in the vault Rituals');
        const copy = await starter.get(`/api/v1/runs/${run.run_id}/files/${bundle.chat_files.files[0].id}`, { headers: own });
        expect(await copy.text()).toContain('A ritual is a meeting with a job.');
        const end = await starter.post(`/api/v1/runs/${run.run_id}/end`, { headers: auth, data: { status: 'ok', reply: 'They match.' } });
        expect(end.status()).toBe(200);
        await expect(talk.locator('.reply').getByText('They match.')).toBeVisible();
      } finally {
        await starter.dispose();
        await page.request.delete(`/ui/api/agents/${id}`, { headers });
        await page.request.delete(`/ui/api/orchestrator/tokens/${tokenId}`, { headers });
        expect.soft((await page.request.delete(`/ui/api/integrations/${vault}`, { headers })).ok()).toBe(true);
      }
    });
}

// @ finds a Reader document, a highlight (by its passage), a task and a contact as it finds notes, each under a tab
// of its own and with its preview, and adds each to the message: chips on it, and copies in the run's bundle.
for (const [label, viewport] of [['desktop', { width: 1280, height: 800 }], ['phone', { width: 360, height: 740 }]] as const) {
  test(`@ adds a Reader document, a highlight, a task and a contact as context, chips on the message and copies in the run's bundle (${label})`,
    async ({ page, playwright, baseURL }) => {
      test.setTimeout(60_000);
      await page.setViewportSize(viewport);
      await page.goto('/');
      const name = `e2e-items-${label}`;
      const { id, tokenId, auth, headers } = await agentAndOrchestrator(page, name, { scopes: ['read', 'contacts', 'reading', 'write'], clearance: 'private', code: await freshCode() });
      const doc = await page.request.post('/e2e/library', { data: { title: 'Quince harvest notes', author: 'Ana Example',
        html: '<p>Pick quinces once they turn gold and smell sweet.</p><p>Store them apart from apples.</p>' } });
      expect(doc.ok()).toBe(true);
      const docId = (await doc.json()).id as string;
      const marked = await page.request.post(`/ui/api/reading/documents/${docId}/highlights`, { headers,
        data: { content: 'Store them apart from apples.', notes: 'keeps both firm' } });
      expect(marked.status()).toBe(201);
      const hlId = (await marked.json()).id as string;
      const made = await page.request.post('/ui/api/goals', { headers, data: { title: 'Repot the lemon tree', horizon: 'week',
        date: new Date().toISOString().slice(0, 10), notes_md: 'A pot one size up, citrus soil.' } });
      expect(made.status()).toBe(201);
      const goalId = (await made.json()).id as string;
      const person = await page.request.post('/ui/api/contacts', { headers, data: { name: 'Olive Gardener', company: 'Example Orchards',
        context_md: 'Runs the community orchard; knows pruning.' } });
      expect(person.status()).toBe(201);
      const contactId = (await person.json()).id as string;
      const starter = await playwright.request.newContext({ baseURL, storageState: { cookies: [], origins: [] } });
      try {
        await page.goto('/#/chat/new');
        const box = page.getByLabel('Message', { exact: true });
        const finder = page.getByRole('dialog', { name: 'Add context or an agent' });
        await box.pressSequentially(`@${name.slice(0, 9)}`);
        await expect(finder.getByRole('option', { name: new RegExp(`@${name}`) })).toBeVisible();
        await page.keyboard.press('Enter');
        await expect(box).toHaveValue(`@${name} `);

        // A Reader document: under All with its kind, then under Reader, its preview beside the list.
        await box.pressSequentially('Compare @');
        await expect(finder).toBeVisible();
        await page.keyboard.type('quince harv');
        const article = finder.getByRole('option', { name: /Quince harvest notes/ });
        await expect(article).toBeVisible();
        await expect(article.locator('.kind')).toHaveText('Article');
        if (label === 'desktop') {
          await expect(finder.getByRole('heading', { name: 'Quince harvest notes' })).toBeVisible();
          await expect(finder.getByText('Article · Ana Example · 1 highlight')).toBeVisible();
          await expect(finder.getByText(/Pick quinces once they turn gold/)).toBeVisible();
          await page.keyboard.press('Tab');
          await expect(finder.getByRole('tab', { name: 'Notes' })).toHaveAttribute('aria-selected', 'true');
          await expect(finder.getByRole('option')).toHaveCount(0);
          await page.keyboard.press('Tab');
          await expect(finder.getByRole('tab', { name: 'Reader' })).toHaveAttribute('aria-selected', 'true');
          await expect(article).toBeVisible();
          await expect(article.locator('.kind')).toHaveCount(0); // the kind is said in All only
        } else {
          expect((await finder.boundingBox())?.width).toBe((await page.locator('section.talk').boundingBox())?.width); // a sheet the chat's width (the phone's, less the list's strip), without the preview
          await expect(finder.getByRole('heading', { name: 'Quince harvest notes' })).toBeHidden();
        }
        await page.keyboard.press('Enter');
        await expect(finder).toHaveCount(0);

        // A highlight, by its passage: under Reader beside its document, its passage in the preview.
        await box.pressSequentially('and @');
        await page.keyboard.type('store them ap');
        const highlight = finder.getByRole('option', { name: /Store them apart/ });
        await expect(highlight.locator('.kind')).toHaveText('Highlight');
        await expect(highlight).toContainText('in Quince harvest notes');
        if (label === 'desktop') {
          for (let n = 0; n < 2; n++) await page.keyboard.press('Tab');
          await expect(finder.getByRole('tab', { name: 'Reader' })).toHaveAttribute('aria-selected', 'true');
          await expect(finder.getByRole('option')).toHaveCount(2); // its document too, whose text has the words
        }
        await page.keyboard.press('ArrowDown');
        await expect(highlight).toHaveAttribute('aria-selected', 'true');
        if (label === 'desktop') {
          await expect(finder.getByText('Highlight · in Quince harvest notes')).toBeVisible();
          await expect(finder.locator('blockquote')).toHaveText('Store them apart from apples.');
          await expect(finder.getByText('Your note: keeps both firm')).toBeVisible();
        }
        await page.keyboard.press('Enter');
        await expect(finder).toHaveCount(0);

        // A task, under Tasks on a desktop.
        await box.pressSequentially('with @');
        await page.keyboard.type('repot lem');
        const task = finder.getByRole('option', { name: /Repot the lemon tree/ });
        await expect(task.locator('.kind')).toHaveText('Task');
        if (label === 'desktop') {
          await expect(finder.getByText(/^Task · Week · W\d+ .* · open$/)).toBeVisible();
          await expect(finder.getByText('A pot one size up, citrus soil.')).toBeVisible();
          for (let n = 0; n < 3; n++) await page.keyboard.press('Tab');
          await expect(finder.getByRole('tab', { name: 'Tasks' })).toHaveAttribute('aria-selected', 'true');
          await expect(finder.getByRole('option')).toHaveCount(1);
        }
        await page.keyboard.press('Enter');
        await expect(finder).toHaveCount(0);

        // A contact.
        await box.pressSequentially('for @');
        await page.keyboard.type('olive gard');
        const contact = finder.getByRole('option', { name: /Olive Gardener/ });
        await expect(contact.locator('.kind')).toHaveText('Contact');
        if (label === 'desktop') {
          await expect(finder.getByText('Contact · Example Orchards')).toBeVisible();
          await expect(finder.getByText('Runs the community orchard; knows pruning.')).toBeVisible();
        }
        await page.keyboard.press('Enter');
        await expect(finder).toHaveCount(0);

        await expect(box).toHaveValue(`@${name} Compare Quince harvest notes and Highlight in Quince harvest notes with Repot the lemon tree for Olive Gardener `);
        await expect(page.getByRole('list', { name: 'Context to send' }).getByRole('listitem'))
          .toHaveText(['Quince harvest notes', 'Highlight in Quince harvest notes', 'Repot the lemon tree', 'Olive Gardener']);
        expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
        await box.press('Enter');

        await expect(page).toHaveURL(/#\/chat\/[0-9A-HJKMNP-TV-Z]{26}$/);
        const talk = page.getByRole('region', { name: /^Compare Quince harvest notes/ });
        const chips = talk.locator('.mine').getByRole('list', { name: 'Context' });
        await expect(chips.getByRole('listitem')).toHaveText(['Quince harvest notes', 'Highlight in Quince harvest notes', 'Repot the lemon tree', 'Olive Gardener']);
        await expect(chips.getByRole('link', { name: 'Quince harvest notes', exact: true })).toHaveAttribute('href', `#/reader/${docId}`);
        await expect(chips.getByRole('link', { name: 'Highlight in Quince harvest notes' })).toHaveAttribute('href', `#/reader/${docId}?h=${hlId}`);
        await expect(chips.getByRole('link', { name: 'Olive Gardener' })).toHaveAttribute('href', `#/contacts/${contactId}`);
        await expect(chips.getByRole('button', { name: 'Repot the lemon tree' })).toBeVisible(); // a task opens on the board
        await expect(page.getByRole('list', { name: 'Context to send' })).toHaveCount(0);

        // The run that answers is handed the four copies, as the chat's files.
        const run = await (await starter.post(`/api/v1/agents/${id}/runs`, { headers: auth })).json();
        const own = { Authorization: `Bearer ${run.run_token}` };
        const bundle = await (await starter.get(`/api/v1/runs/${run.run_id}/bundle`, { headers: own })).json();
        expect(bundle.chat_files.files.map((f: { path: string }) => f.path.split('/')[1]))
          .toEqual(['Quince harvest notes.md', 'Highlight in Quince harvest notes.md', 'Repot the lemon tree.md', 'Olive Gardener.md']);
        expect(bundle.chat_files.files_md).toContain(`a copy of the Reader document “Quince harvest notes” (id ${docId})`);
        expect(bundle.chat_files.files_md).toContain(`a copy of the highlight “Highlight in Quince harvest notes” (id ${hlId})`);
        const passage = await starter.get(`/api/v1/runs/${run.run_id}/files/${bundle.chat_files.files[1].id}`, { headers: own });
        expect(await passage.text()).toContain('> Store them apart from apples.');
        expect(bundle.chat_files.files_md).toContain(`a copy of the task “Repot the lemon tree” (id ${goalId})`);
        expect(bundle.chat_files.files_md).toContain(`a copy of the contact “Olive Gardener” (id ${contactId})`);
        const copy = await starter.get(`/api/v1/runs/${run.run_id}/files/${bundle.chat_files.files[3].id}`, { headers: own });
        expect(await copy.text()).toContain('Runs the community orchard; knows pruning.');
        const end = await starter.post(`/api/v1/runs/${run.run_id}/end`, { headers: auth, data: { status: 'ok', reply: 'Gold quinces first.' } });
        expect(end.status()).toBe(200);
        await expect(talk.locator('.reply').getByText('Gold quinces first.')).toBeVisible();
      } finally {
        await starter.dispose();
        await page.request.delete(`/ui/api/agents/${id}`, { headers });
        await page.request.delete(`/ui/api/orchestrator/tokens/${tokenId}`, { headers });
        expect.soft((await page.request.delete(`/ui/api/goals/${goalId}`, { headers })).ok()).toBe(true);
        expect.soft((await page.request.delete(`/ui/api/contacts/${contactId}`, { headers })).ok()).toBe(true);
        expect.soft((await page.request.delete('/e2e/library')).ok()).toBe(true);
      }
    });
}
