// ADR 0061's gate: making an integration, an account or the Reader's mailbox that uses a secret, or changing where
// one sends it, needs the 6-digit code the authenticator shows now. A page sends the change without one; when the server
// answers code_required (in plain words), it shows the code's field (CodeField.svelte) with those words, and the next
// send carries the code. Only the server knows which changes need one: a name, a switch or a schedule don't.
import { HttpError } from './api';

/** The server's words when `err` asks for the 6-digit code (none came, or a wrong or used one), else null. */
export function codeAsked(err: unknown): string | null {
  return err instanceof HttpError && (err.code === 'code_required' || err.code === 'invalid_code') ? err.message : null;
}

export class FreshCode {
  asked = $state(''); // the server's words, once it asked: the field shows until the change is made
  code = $state('');
  tries = $state(0); // the times it asked: CodeField says the words and focuses the field anew on each, the same words too

  /** The change's body, with the code once one was asked for. */
  with<T extends object>(body: T): T & { code?: string } {
    return this.asked ? { ...body, code: this.code } : body;
  }

  /** An error the change got: true when it asks for the code (the field shows, empty), false for any other. */
  caught(err: unknown): boolean {
    const said = codeAsked(err);
    if (said === null) return false;
    [this.asked, this.code] = [said, ''];
    this.tries++;
    return true;
  }

  /** The change was made: no field, no code kept. */
  done() {
    [this.asked, this.code] = ['', ''];
  }
}
