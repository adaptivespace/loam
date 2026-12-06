// What a worker's loam and Radicale get from the shell `make e2e` runs in (loam.ts serverEnv): a token or a loam
// setting there must not reach the servers under test. Plain Playwright `test`, no fixture: nothing here needs a
// browser or a loam.
import { expect, test } from '@playwright/test';
import { serverEnv, started } from './loam';

test('a worker’s servers get what uv and Python need from the shell, and no token, .env file or loam setting', () => {
  const shell = {
    PATH: '/usr/bin', HOME: '/home/dev', LANG: 'C.UTF-8', LC_ALL: 'C.UTF-8', XDG_CACHE_HOME: '/home/dev/.cache',
    UV_CACHE_DIR: '/cache/uv', UV_LOCKED: '1', HTTPS_PROXY: 'http://proxy:3128', no_proxy: 'localhost,127.0.0.1',
    // never
    INFISICAL_TOKEN: 'x', INFISICAL_URL: 'https://infisical.example.org', INFISICAL_CLIENT_SECRET: 'x',
    LOAM_SCHEDULER: '1', LOAM_PUBLIC_URL: 'https://loam.example.org', LOAM_TRUSTED_PROXY: 'proxy',
    GITHUB_TOKEN: 'x', AWS_SECRET_ACCESS_KEY: 'x', UV_PUBLISH_TOKEN: 'x', UV_INDEX_PRIVATE_PASSWORD: 'x',
    UV_ENV_FILE: '.env', // `uv run` would load the checkout's .env into the server
    TZ: 'Pacific/Auckland', VIRTUAL_ENV: '/elsewhere/.venv', PYTHONPATH: '/elsewhere', FORCE_COLOR: '1', CI: 'true',
    // on purpose: E2E_LOAM_FOO becomes LOAM_FOO, unless loam.ts sets it
    E2E_LOAM_READING_IMAGES_MB: '5', E2E_LOAM_DB: '/shared/loam.db',
  };
  expect(serverEnv({ TMPDIR: '/tmp/loam-e2e-1', LOAM_DB: '/tmp/loam-e2e-1/loam.db' }, shell)).toEqual({
    PATH: '/usr/bin', HOME: '/home/dev', LANG: 'C.UTF-8', LC_ALL: 'C.UTF-8', XDG_CACHE_HOME: '/home/dev/.cache',
    UV_CACHE_DIR: '/cache/uv', UV_LOCKED: '1', HTTPS_PROXY: 'http://proxy:3128', no_proxy: 'localhost,127.0.0.1',
    TZ: 'UTC', UV_NO_ENV_FILE: '1', LOAM_READING_IMAGES_MB: '5', TMPDIR: '/tmp/loam-e2e-1', LOAM_DB: '/tmp/loam-e2e-1/loam.db',
  });
  // A shell's UV_NO_ENV_FILE=0 doesn't turn it off.
  expect(serverEnv({}, { UV_NO_ENV_FILE: '0' }).UV_NO_ENV_FILE).toBe('1');
});

test('an E2E_LOAM_ setting named like a secret stops the run, rather than being left out unsaid', () => {
  expect(() => serverEnv({}, { E2E_LOAM_TOTP_KEY: 'x' })).toThrow(/^E2E_LOAM_TOTP_KEY: .*named like a secret/);
  expect(() => serverEnv({}, { E2E_LOAM_SMTP_PASSWORD: 'x' })).toThrow(/^E2E_LOAM_SMTP_PASSWORD: /);
});

test('a spawned server’s environment is serverEnv’s, not the shell’s', async () => {
  process.env.LEAK_CHECK_TOKEN = 'leak-check';
  process.env.E2E_LOAM_LEAK_CHECK = 'on purpose';
  try {
    const own = { TMPDIR: '/tmp/loam-e2e-env-check', LOAM_DB: '/tmp/loam-e2e-env-check/loam.db' };
    // The child prints its environment on one line, then waits to be stopped, as a server would.
    const child = await started('the env check', process.execPath,
      ['-e', 'console.log(JSON.stringify(process.env)); setInterval(() => {}, 1e3)'], own, (log) => {
        if (!log.includes('\n')) return undefined;
        try {
          return JSON.parse(log.split('\n')[0]) as Record<string, string>;
        } catch {
          return undefined;
        }
      });
    await child.stop();
    const expected = serverEnv(own);
    // Names first: a failure then lists what leaked by name, never printing the shell's values (a real token)
    expect(Object.keys(child.ready).sort()).toEqual(Object.keys(expected).sort());
    expect(child.ready).toEqual(expected);
    expect(child.ready).not.toHaveProperty('LEAK_CHECK_TOKEN');
    expect(child.ready).toHaveProperty('LOAM_LEAK_CHECK', 'on purpose'); // the parent's shell did reach serverEnv
  } finally {
    delete process.env.LEAK_CHECK_TOKEN;
    delete process.env.E2E_LOAM_LEAK_CHECK;
  }
});
