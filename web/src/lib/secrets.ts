// Settings → Secrets (ADR 0061): loam's own secret store. Write-only: the server answers names, never a value,
// and every change needs the 6-digit code the authenticator shows now. What the page says about a name, worked out here.

export type Secret = { name: string; saved_at: string; readable: boolean; overridden: boolean; used_by: { id: number; name: string }[] };

/** Why loam won't take `name` as a secret's name, in the server's words (loam.secrets_api), or null. The name typed is
 *  never repeated back: it may be a value pasted into the wrong field. */
export function nameProblem(name: string): string | null {
  if (!/^[A-Z][A-Z0-9_]{0,63}$/.test(name)) return 'A secret’s name is capital letters, digits and _, starting with a letter, at most 64 characters.';
  if (/^(LOAM_|INFISICAL_)/.test(name)) return `${name} is loam’s own setting, not a secret an integration can use.`;
  if (name === 'CLAUDE_CODE_OAUTH_TOKEN') return 'CLAUDE_CODE_OAUTH_TOKEN, your Claude subscription’s token, isn’t saved here. Settings → Agents → '
    + 'Providers → Claude shows the step on the computer loam runs on: install.sh --agents, from a release, or scripts/claude-token.sh, in a checkout.';
  return null;
}

/** What Remove warns of first: what stops working without it. */
export function removeWarning(secret: Secret): string {
  const users = secret.used_by.map((u) => u.name);
  if (!users.length) return `Remove ${secret.name}? Nothing uses it.`;
  const list = users.length === 1 ? users[0] : `${users.slice(0, -1).join(', ')} and ${users.at(-1)}`;
  return `Remove ${secret.name}? ${list} ${users.length === 1 ? 'uses' : 'use'} it, and will stop working until it’s saved again.`;
}
