// The specs of a loam's first run: each test gets a server of its own, as the installer leaves it (loam.ts
// freshLoam), with no account yet; the worker's own is set up already. The page's CSP is guarded as in fixtures.ts.
// `freshEnv` (test.use) sets more of its environment, as LOAM_TIMEZONE: '' does for one Settings may change.
import AxeBuilder from '@axe-core/playwright';
import { expect, test as base, type Page } from '@playwright/test';
import { watchCsp } from './helpers';
import { freshLoam } from './loam';

export const test = base.extend<{ fresh: Awaited<ReturnType<typeof freshLoam>>; csp: string[]; freshEnv: Record<string, string> }>({
  freshEnv: [{}, { option: true }],
  fresh: async ({ freshEnv }, use, info) => {
    const fresh = await freshLoam(`first run ${info.workerIndex}`, freshEnv);
    await use(fresh);
    await fresh.stop();
  },
  baseURL: async ({ fresh }, use) => use(fresh.url),
  csp: [async ({ page }, use) => {
    const violations = watchCsp(page);
    await use(violations);
    expect(violations, 'CSP violations').toEqual([]);
  }, { auto: true }],
});

export { expect };

export const OWNER = { username: 'owner', password: 'correct horse battery staple' };

/** Nothing on this screen is wider than the phone: no sideways scrolling. */
export async function fits(page: Page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(page.viewportSize()!.width);
}

/** axe finds no WCAG 2.1 A or AA failure on this screen as it stands: contrast, names, labels, ARIA; and 2.2's
 *  target size (2.5.8, 24px), as these screens are used by touch. In both
 *  themes (the html's data-theme, as /theme.js sets it), then the page's own put back. Called at each first-run and
 *  Setup screen, on a desktop and at 360px (docs/UI.md, Accessibility). `exclude`: a selector axe leaves out, said why
 *  where it's used. */
// staff-engineer: two known limits. (1) The theme flip is followed straight by analyze(): right only while no audited
// element has a colour transition, which would be measured mid-way; then audit with page.emulateMedia({ reducedMotion:
// 'reduce' }), which app.css already zeroes transitions under. (2) axe's `incomplete` results (contrast it couldn't
// decide, as over an image or a gradient) are dropped; the upgrade is to fail on incomplete color-contrast too.
export async function audit(page: Page, exclude?: string) {
  const html = page.locator('html');
  const own = await html.getAttribute('data-theme');
  const found: string[] = [];
  for (const theme of ['light', 'dark']) {
    await html.evaluate((el, theme) => void (el.dataset.theme = theme), theme);
    const axe = new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa']);
    const { violations } = await (exclude ? axe.exclude(exclude) : axe).analyze();
    found.push(...violations.flatMap((v) => v.nodes.map((n) => `${theme}: ${v.id} at ${n.target.join(' ')}: ${n.failureSummary}`)));
  }
  await html.evaluate((el, own) => void (own === null ? el.removeAttribute('data-theme') : (el.dataset.theme = own)), own);
  expect(found, 'accessibility').toEqual([]);
}
