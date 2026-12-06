import { createHmac } from 'node:crypto';
import { test } from '@playwright/test';

const STEP = 30_000;

function base32(secret: string): Buffer {
  const alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567';
  let bits = '';
  for (const ch of secret.replace(/=+$/, '').toUpperCase()) bits += alphabet.indexOf(ch).toString(2).padStart(5, '0');
  return Buffer.from(bits.match(/.{8}/g)!.map((b) => parseInt(b, 2)));
}

/** RFC 6238 TOTP (SHA-1, 30 s, 6 digits) — what an authenticator app computes. */
export function totp(secret: string, now = Date.now()): string {
  const counter = Buffer.alloc(8);
  counter.writeBigUInt64BE(BigInt(Math.floor(now / STEP)));
  const h = createHmac('sha1', base32(secret)).update(counter).digest();
  const o = h[19] & 0xf;
  return String((h.readUInt32BE(o) & 0x7fffffff) % 1_000_000).padStart(6, '0');
}

/** The codes an authenticator shows, one per change that asks for a fresh one (ADR 0052, ADR 0061): the server takes one
 *  step either side of its own, and each step once, so a code is for the step after the last one this handed out (`used`
 *  at first: setup's), or now's, waiting until the server's clock is at most one step behind it. A wait lengthens the
 *  test's time limit by as much. */
export function authenticator(secret: string, used = Math.floor(Date.now() / STEP)): () => Promise<string> {
  return async () => {
    used = Math.max(used + 1, Math.floor(Date.now() / STEP));
    const wait = (used - 1) * STEP - Date.now();
    if (wait > 0) {
      test.info().setTimeout(test.info().timeout + wait);
      await new Promise((r) => setTimeout(r, wait + 250));
    }
    return totp(secret, used * STEP);
  };
}
