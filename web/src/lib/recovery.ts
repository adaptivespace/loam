// Recovery codes (ADR 0052): shown once, at setup and when Settings → Sign-in and devices makes a new set. This
// is the one place they're put into words for keeping: the copied text and the downloaded file are the same.

export const FILE = 'loam-recovery-codes.txt';

/** The codes, with what they're for, as a text to keep in a password manager or on paper. `where`: loam's address. */
export function codesText(codes: string[], where: string, made: Date = new Date()): string {
  return [
    `loam recovery codes for ${where}, made ${made.toISOString().slice(0, 10)}`,
    'Each works once: with your password, in place of the 6-digit code, when you can’t use your authenticator.',
    'Making a new set in Settings → Sign-in and devices ends these.',
    '',
    ...codes,
    '',
  ].join('\n');
}

/** Downloads them as a text file. The link's address is let go after a while, not at once: Firefox may not have
 *  started reading it yet. */
export function saveCodes(codes: string[], where: string) {
  const url = URL.createObjectURL(new Blob([codesText(codes, where)], { type: 'text/plain' }));
  const link = Object.assign(document.createElement('a'), { href: url, download: FILE });
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

/** What comes first when the phone is lost: a new set needs the authenticator, so a new authenticator comes first. */
export const NEW_AUTHENTICATOR = 'Lost your phone? Set up a new authenticator first, on the computer loam runs on: reset-totp.sh in loam’s folder, or scripts/reset-totp.sh in a checkout (OPERATIONS.md §F). Then make a new set here.';

/** What the login says after a code let you in: how many are left, and that a new authenticator comes first. */
export function usedCodeNotice(left: number): string {
  const count = left === 0 ? 'That was your last recovery code.' : `You logged in with a recovery code: ${left} ${left === 1 ? 'is' : 'are'} left.`;
  return `${count} If you lost your phone, set up a new authenticator first: Settings → Sign-in and devices says how.`;
}

/** The toast of that notice, while it shows: Settings → Sign-in and devices, which says the same and more, takes it away so it
 *  covers nothing there (a phone's toast sits over the page's lower half). */
export const usedCode = { toast: 0 };
