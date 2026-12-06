// Out (ADR 0067): Settings → Sources → Outgoing webhooks. A target is added with a test first, saved with
// the 6-digit code, its signing secret shown once and its address never again (only the host); Send a test says what
// happened in plain words, a private address only with "This is on my own network", loam's own never. It takes one event,
// a filter, and the fields ticked on the event's sample, the body as it will be sent shown below as you tick, all chosen
// with the code and changed only with it. On a desktop by keyboard and on a 360px phone by touch. The tool is
// server.py's fake web: hooks.example answers what /e2e/web puts there.
import type { Locator } from '@playwright/test';
import { enterCode, expect, test } from './fixtures';
import { audit, fits } from './fresh';

const HOOK = '/api/webhook/e2e-only-hook-Lm4';

for (const phone of [false, true]) {
  test.describe(phone ? '360px phone' : 'desktop', () => {
    if (phone) test.use({ viewport: { width: 360, height: 740 }, hasTouch: true, isMobile: true });

    test('a target is tested, saved with a code, shows its secret once and its host only, and goes', async ({ page }) => {
      expect((await page.request.post('/e2e/web', { data: { host: 'hooks.example', path: HOOK, type: 'application/json', body: '{}' } })).status()).toBe(204);
      const press = async (button: Locator) => (phone ? button.tap() : (await button.focus(), await button.press('Enter')));
      const toggle = async (box: Locator) => (phone ? box.tap() : (await box.focus(), await box.press('Space')));
      await page.goto('/#/settings/sources');
      const panel = page.getByRole('region', { name: 'Outgoing webhooks' });
      await expect(panel.getByText('None yet.')).toBeVisible();
      await press(panel.getByRole('button', { name: 'Add', exact: true }));

      const form = panel.getByRole('form', { name: 'Add a target' });
      const name = form.getByLabel('Name', { exact: true });
      await expect(name).toBeFocused();
      await name.fill('Home Assistant');
      const address = form.getByLabel('Address', { exact: true });
      const own = form.getByLabel(/This is on my own network/);
      const result = form.getByRole('status');
      const test_ = form.getByRole('button', { name: 'Send a test' });

      // Each kind of answer, in plain words
      await address.fill('https://127.0.0.1/hook');
      await press(test_);
      await expect(result).toHaveText("127.0.0.1 is an address loam never calls (loam itself, its own network or the cloud's metadata).");
      await address.fill('https://192.168.1.20:8123/api/webhook/x');
      await press(test_);
      await expect(result).toHaveText("192.168.1.20 is on a private network. If it's on your own network, switch that on.");
      await toggle(own);
      await expect(own).toBeChecked();
      await press(test_); // the switch takes the code, so nothing goes out before it's saved with it
      await expect(result).toHaveText('Save it first, then send a test.');
      await toggle(own);
      await expect(own).not.toBeChecked();
      await address.fill(`https://hooks.example${HOOK}`);
      await press(test_);
      await expect(result).toHaveText('Home Assistant answered 200: it works.');
      if (phone) await fits(page);
      await audit(page);

      // One event, a filter, its fields: saved with the code. What it sends starts as what loam sent earlier, notes
      // and a summary unticked; a nested field is ticked whole; the body below follows each tick
      await expect(form.getByLabel('A goal is done')).toBeChecked();
      await expect(form.getByRole('group', { name: 'Only goals tagged' })).toBeVisible();
      const sends = form.getByRole('group', { name: 'What it sends' });
      const preview = form.getByRole('figure', { name: 'As it will be sent' });
      const field = (name: string) => sends.getByRole('checkbox', { name: new RegExp(`^"${name}"`) });
      await expect(field('title')).toBeChecked();
      await expect(field('period_start')).not.toBeChecked();
      await expect(sends.getByRole('checkbox', { name: /Notes: everything you or an agent wrote in the goal\. Whoever runs this address gets it\.$/ })).not.toBeChecked();
      await expect(preview).toContainText('"title": "Book the room"');
      await expect(preview).not.toContainText('"parent"');
      await toggle(field('parent'));
      await expect(field('parent')).toBeChecked();
      await expect(preview).toContainText('"title": "Move house"');
      if (phone) await fits(page);
      await toggle(form.getByLabel('An agent’s run ended'));
      await expect(form.getByLabel('A goal is done')).not.toBeChecked();
      await expect(form.getByRole('group', { name: 'Only goals tagged' })).toHaveCount(0);
      await toggle(form.getByRole('group', { name: 'Only runs that' }).getByLabel('failed'));
      await expect(field('run_id')).toBeChecked();
      await expect(preview).not.toContainText('"parent"');
      await expect(sends.getByRole('checkbox', { name: /Summary: what the agent reported at the end of its run\. Whoever runs this address gets it\.$/ })).not.toBeChecked();
      await toggle(field('summary'));
      await expect(preview).toContainText('"summary": "Filed 3 articles under Reading."');
      await expect(preview).toContainText('"summary_truncated": false');
      await toggle(field('agent_id'));
      await expect(preview).not.toContainText('"agent_id"');
      if (phone) await fits(page);
      await audit(page);
      await press(form.getByRole('button', { name: 'Save' }));
      await enterCode(page);
      const once = panel.getByText('Copy Home Assistant’s signing secret now. It won’t be shown again.');
      await expect(once).toBeVisible();
      const secret = await panel.getByLabel('Signing secret').inputValue();
      expect(secret).toMatch(/^whsec_[A-Za-z0-9+/]{43}=$/);
      if (!phone) await expect(panel.getByRole('button', { name: 'Copy' })).toBeFocused();
      if (phone) await fits(page);
      await press(panel.getByRole('button', { name: 'Done, I’ve stored it' }));
      await expect(once).toHaveCount(0);
      const row = panel.getByRole('list', { name: 'Targets' }).getByRole('listitem').filter({ hasText: 'Home Assistant' });
      await expect(row).toContainText('hooks.example');
      await expect(row).toContainText('An agent’s run ended · that failed');
      await expect(row).toContainText('Sends run_id, agent, outcome, summary');
      await page.reload();
      await expect(row).toContainText('hooks.example');
      const page_ = await page.content();
      expect(page_).not.toContain(HOOK);
      expect(page_).not.toContain(secret);

      // A saved target's test, a name and a pause without a code
      await press(row.getByRole('button', { name: 'Change Home Assistant' }));
      const change = panel.getByRole('form', { name: 'Change Home Assistant' });
      await expect(change.getByLabel('New address (leave empty to keep it)')).toHaveValue('');
      await press(change.getByRole('button', { name: 'Send a test' }));
      await expect(change.getByRole('status')).toHaveText('Home Assistant answered 200: it works.');
      await change.getByLabel('Name', { exact: true }).fill('Lights');
      await press(change.getByRole('button', { name: 'Save' }));
      const lights = panel.getByRole('list', { name: 'Targets' }).getByRole('listitem').filter({ hasText: 'Lights' });
      await expect(lights).toBeVisible();

      // A filter and a field changed take the code
      await press(lights.getByRole('button', { name: 'Change Lights' }));
      const refilter = panel.getByRole('form', { name: 'Change Lights' });
      await toggle(refilter.getByRole('group', { name: 'Only runs that' }).getByLabel('were stopped'));
      await toggle(refilter.getByRole('group', { name: 'What it sends' }).getByRole('checkbox', { name: /^"summary"/ }));
      await press(refilter.getByRole('button', { name: 'Save' }));
      await enterCode(page);
      await expect(refilter).toHaveCount(0);
      await expect(lights).toContainText('An agent’s run ended · that failed or were stopped');
      await expect(lights).toContainText('Sends run_id, agent, outcome');
      await expect(lights).not.toContainText('summary');
      await press(lights.getByRole('button', { name: 'Pause Lights' }));
      await expect(lights).toContainText('Paused: loam sends nothing until you resume it.');
      await press(lights.getByRole('button', { name: 'Deliveries to Lights' }));
      await expect(lights.getByText('Nothing sent in the last 30 days.')).toBeVisible();
      if (phone) await fits(page);
      await audit(page);

      // Deleted, no code
      await press(lights.getByRole('button', { name: 'Delete Lights' }));
      await press(lights.getByRole('button', { name: 'Delete', exact: true }));
      await expect(panel.getByText('None yet.')).toBeVisible();
      if (!phone) await expect(panel.getByRole('button', { name: 'Add', exact: true })).toBeFocused();
      expect((await page.request.delete('/e2e/web')).status()).toBe(204);
    });
  });
}
