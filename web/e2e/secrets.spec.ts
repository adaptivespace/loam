// ADR 0061: Settings → Secrets, loam's own secret store. Write-only: a value saved leaves the page with
// the save, and the list names it, never shows it. Saving, replacing and removing each ask for a fresh 6-digit code.
// On a desktop with the keyboard and on a 360px phone by touch, each on a fresh server (fresh.ts).
import { randomUUID } from 'node:crypto';
import { audit, expect, fits, test } from './fresh';
import { firstRun } from './loam';
import { authenticator, totp } from './totp';

test.describe.configure({ timeout: 150_000 }); // four changes, each on a 6-digit code of its own (a wait lengthens it: totp.ts)

for (const phone of [false, true]) {
  test.describe(phone ? '360px phone' : 'desktop', () => {
    if (phone) test.use({ viewport: { width: 360, height: 740 }, hasTouch: true, isMobile: true });

    test('a secret is saved, replaced and removed, each with a code, and never shown again', async ({ page, fresh }) => {
      const { secret } = await firstRun(page, fresh.token);
      const code = authenticator(secret);
      const first = `first-${randomUUID()}`;
      const second = `second-${randomUUID()}`;
      await page.goto('/#/settings/secrets');
      const panel = page.getByRole('region', { name: 'Secrets' });
      await expect(panel.getByText('No secrets saved in loam yet.')).toBeVisible();
      const name = panel.getByLabel('Name, as the integration names it');
      const value = panel.getByLabel('Value', { exact: true });
      const saveCode = panel.locator('form.save').getByLabel('The 6-digit code your authenticator shows now');
      await expect(value).toHaveAttribute('type', 'password');
      await expect(value).toHaveAttribute('autocomplete', 'new-password');
      if (phone) await fits(page);
      await audit(page);

      const submit = async () => (phone ? panel.getByRole('button', { name: 'Save', exact: true }).tap() : saveCode.press('Enter'));

      // A wrong code: refused in plain words, nothing saved, and the value is gone from the field all the same
      await name.fill('CALENDAR_LINK');
      await value.fill(first);
      await saveCode.fill('000000' === totp(secret) ? '111111' : '000000');
      await submit();
      await expect(panel.getByRole('alert')).toHaveText(/That code doesn’t match/);
      await expect(value).toHaveValue('');
      await audit(page); // with its alert

      // Saved: the list names it, the field is empty, and the page holds the value nowhere
      await value.fill(first);
      await saveCode.fill(await code());
      await submit();
      await expect(panel.getByRole('status')).toHaveText('CALENDAR_LINK saved.');
      const saved = panel.getByRole('list', { name: 'Saved secrets' }).getByRole('listitem');
      await expect(saved).toHaveCount(1);
      await expect(saved.first()).toContainText(/CALENDAR_LINK\s*Saved just now/);
      await expect(value).toHaveValue(''); // the field: page.content() doesn't hold an input's value
      expect(await page.content()).not.toContain(first); // the rest of the page: the list names it, never shows it
      if (phone) await fits(page);
      await audit(page); // the list, and the status

      // Replaced under the same name, with the next code
      await name.fill('CALENDAR_LINK');
      await value.fill(second);
      await saveCode.fill(await code());
      await submit();
      await expect(panel.getByRole('status')).toHaveText('CALENDAR_LINK saved.');
      await expect(saved).toHaveCount(1);
      await expect(value).toHaveValue('');
      expect(await page.content()).not.toContain(second);

      // A calendar that uses it (it names a secret: a code of its own, ADR 0061): the list says so, and Remove warns that it stops working
      await page.evaluate(async (code) => {
        const { csrf_token } = await (await fetch('/ui/api/me')).json();
        const made = await fetch('/ui/api/integrations', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf_token },
          body: JSON.stringify({ code, kind: 'ics', name: 'Work calendar', secret_refs: { url: 'CALENDAR_LINK' } }) });
        if (made.status !== 201) throw new Error(await made.text());
      }, await code());
      await page.reload();
      await expect(saved.first()).toContainText('used by Work calendar');

      // Removed, after saying what stops working, with the next code
      await panel.getByRole('button', { name: 'Remove CALENDAR_LINK' }).click();
      const confirm = panel.locator('form.confirm');
      await expect(confirm.getByText('Remove CALENDAR_LINK? Work calendar uses it, and will stop working until it’s saved again.')).toBeVisible();
      await audit(page);
      await confirm.getByLabel('The 6-digit code your authenticator shows now').fill(await code());
      if (phone) await confirm.getByRole('button', { name: 'Remove', exact: true }).tap();
      else await confirm.getByLabel('The 6-digit code your authenticator shows now').press('Enter');
      await expect(panel.getByRole('status')).toHaveText('CALENDAR_LINK removed.');
      await expect(panel.getByText('No secrets saved in loam yet.')).toBeVisible();
      if (phone) await fits(page);
    });
  });
}
