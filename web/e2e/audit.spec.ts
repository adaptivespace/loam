// fresh.ts's audit() isn't blind, the positive control of the screens' clean audits. A field without a name fails
// it; so does text that fails contrast in the dark theme alone, and the page's own theme is put back. No server needed.
import { expect, test } from '@playwright/test';
import { audit } from './fresh';

test('the audit fails a screen with a finding, in either theme', async ({ page }) => {
  await page.setContent('<html lang="en"><head><title>Audit</title></head><body><main><input type="text"></main></body></html>');
  await expect(audit(page)).rejects.toThrow(/light: label at input/);

  await page.setContent(`<html lang="en" data-theme="light"><head><title>Audit</title>
    <style>p { color: #000; background: #fff } :root[data-theme='dark'] p { color: #222; background: #000 }</style></head>
    <body><main><p>Readable in light only</p></main></body></html>`);
  const error = await audit(page).then(() => '', (e: Error) => e.message);
  expect(error).toContain('dark: color-contrast at p');
  expect(error).not.toContain('light: color-contrast');
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
});
