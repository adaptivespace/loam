// Obsidian's alternate checkboxes (`- [>] `, `- [!] `, …), as the Things theme draws them
// (github.com/colineckert/obsidian-things): each character a box of its own, in a note's reading view (lib/knowledge)
// and in the editor's live preview (lib/cm). The boxes are drawn by tasks.css; here, what each one means and its kind.

import './tasks.css';

/** What each character means, as Things names it. Any other character is a box that's checked, as Obsidian reads it. */
export const TASKS: Record<string, string> = {
  ' ': 'To do', x: 'Done', X: 'Done', '/': 'Half done', '-': 'Cancelled', '>': 'Forwarded', '<': 'Scheduling',
  '?': 'Question', '!': 'Important', '*': 'Star', '"': 'Quote', '“': 'Quote', l: 'Location', b: 'Bookmark', i: 'Information',
  S: 'Savings', I: 'Idea', p: 'Pro', c: 'Con', f: 'Fire', k: 'Key', w: 'Win', u: 'Up', d: 'Down',
  D: 'Draft pull request', P: 'Open pull request', M: 'Merged pull request',
};

/** How each is drawn: an empty box, a checked one, half filled, a letter on a coloured square, or an icon in colour. */
const BADGES = new Set(['?', '"', '“', 'i', 'S']);
export type TaskKind = 'open' | 'done' | 'half' | 'badge' | 'icon';
export const kindOf = (c: string): TaskKind =>
  c === ' ' ? 'open' : c === '/' ? 'half' : BADGES.has(c) ? 'badge' : Object.hasOwn(TASKS, c) && c !== 'x' && c !== 'X' ? 'icon' : 'done';

export const taskName = (c: string) => TASKS[c] ?? 'Checked';

/** A list item's box, `[c]` and the spaces after it, where its text starts, or all its text (an empty `- [ ] ` of a
 *  daily template): the character. */
export const TASK = /^\[([^\]\n])\](?:[ \t]+|$)/;

const esc = (s: string) => s.replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]!);

/** The box as HTML, for the reading view: a picture with its meaning as its name. */
export const taskHtml = (c: string) =>
  `<span class="task-box ${kindOf(c)}" data-task="${esc(c)}" role="img" aria-label="${esc(taskName(c))}" title="${esc(taskName(c))}"></span>`;

/** The same box as an element, for the editor's widget. */
export function taskElement(c: string): HTMLElement {
  const box = document.createElement('span');
  box.className = `task-box ${kindOf(c)}`;
  box.dataset.task = c;
  box.setAttribute('role', 'img');
  box.setAttribute('aria-label', taskName(c));
  box.title = taskName(c);
  return box;
}
