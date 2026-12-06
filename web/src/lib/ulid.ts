const CROCKFORD = '0123456789ABCDEFGHJKMNPQRSTVWXYZ';

/** 48-bit ms timestamp + 80 random bits, Crockford base32 (same shape the server generates). */
export function ulid(now = Date.now()): string {
  const rand = crypto.getRandomValues(new Uint8Array(10));
  let value = BigInt(now) << 80n;
  rand.forEach((b, i) => (value |= BigInt(b) << BigInt(8 * (9 - i))));
  let out = '';
  for (let shift = 125n; shift >= 0n; shift -= 5n) out += CROCKFORD[Number((value >> shift) & 31n)];
  return out;
}
