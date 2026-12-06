// loam's one rule for a password (loam.auth.MIN_PASSWORD, which the server checks too): setup's account and
// Settings → Password's new one, each with NewPassword.svelte's field.

export const MIN_PASSWORD = 12;

/** What's wrong with `password` as a new one, in a sentence, or '' when nothing is. */
export const tooShort = (password: string): string => (password.length < MIN_PASSWORD ? `Use at least ${MIN_PASSWORD} characters.` : '');
