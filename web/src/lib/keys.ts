// The one keymap. KEYMAP is the single source for dispatch, and with LISTED (rows `?` shows for keys a KEYMAP row
// already dispatches) for the `?` overlay, so the help can't go stale. Components attach handlers by id with bind();
// the most recently bound layer wins, and an exclusive layer (a modal) blocks everything below it. Later phases add
// their rows to KEYMAP.

export type KeyId =
  | 'colPrev' | 'colNext' | 'selPrev' | 'selNext' | 'extendPrev' | 'extendNext' | 'periodPrev' | 'periodNext' | 'today'
  | 'focus' | 'escape' | 'search'
  | 'new' | 'newSub' | 'rename' | 'done' | 'open' | 'menu' | 'color' | 'tag' | 'recur' | 'delete' | 'undo'
  | 'indent' | 'outdent' | 'reorderUp' | 'reorderDown' | 'pushNext' | 'pushPrev' | 'movePicker' | 'block' | 'private'
  | 'filterAll' | 'filterChip' | 'filterFocus' | 'place' | 'decide' | 'decideNote' | 'review' | 'newSpark' | 'help';

/** The groups `?` shows, in its order (HELP). The pages' groups side by side (the review's keys and the lists' differ),
 *  the short Chat and Filter last: in the dialog's three columns that's two full rows and their short one, so it fits a
 *  laptop's screen. */
const GROUPS = ['Navigate', 'Capture & edit', 'Move', 'Inbox', 'Daily review', 'Highlights', 'Chat', 'Filter'] as const;

/** A row `?` lists. */
type Listed = { keys: string[]; label: string; group: (typeof GROUPS)[number]; chord?: string };
/** global: also while typing in a field (a modifier combo can't be text). listed: false, a row only dispatch has, with
 *  keys that mean something different each: `?` lists them as LISTED rows in its group, a row and a label per key. */
type Def = Omit<Listed, 'label'> & { id: KeyId; match: (e: KeyboardEvent) => boolean; global?: boolean }
  & ({ label: string; listed?: never } | { listed: false; label?: never });

const plain = (e: KeyboardEvent) => !e.ctrlKey && !e.metaKey && !e.altKey;
// Characters may need Shift ('?', '#', 'N'); named keys (arrows, Tab) only match without it.
const key = (...ks: string[]) => (e: KeyboardEvent) => plain(e) && ks.includes(e.key);
const named = (...ks: string[]) => (e: KeyboardEvent) => plain(e) && !e.shiftKey && ks.includes(e.key);
const shifted = (...ks: string[]) => (e: KeyboardEvent) => plain(e) && e.shiftKey && ks.includes(e.key);
// Alt combos match the physical key: Alt+. types '≥' on a Mac and differs per layout.
const alt = (...codes: string[]) => (e: KeyboardEvent) => e.altKey && !e.ctrlKey && !e.metaKey && codes.includes(e.code);
const mod = (k: string) => (e: KeyboardEvent) => (e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase() === k;

export const KEYMAP: Def[] = [
  { id: 'colPrev', keys: ['←', 'h'], label: 'Previous column', group: 'Navigate', match: (e) => named('ArrowLeft')(e) || key('h')(e) },
  { id: 'colNext', keys: ['→', 'l'], label: 'Next column', group: 'Navigate', match: (e) => named('ArrowRight')(e) || key('l')(e) },
  { id: 'selPrev', keys: ['↑', 'k'], label: 'Select previous goal', group: 'Navigate', match: (e) => named('ArrowUp')(e) || key('k')(e) },
  { id: 'selNext', keys: ['↓', 'j'], label: 'Select next goal', group: 'Navigate', match: (e) => named('ArrowDown')(e) || key('j')(e) },
  { id: 'extendPrev', keys: ['Shift ↑'], label: 'Add the goal above to the selection', group: 'Navigate', match: shifted('ArrowUp') },
  { id: 'extendNext', keys: ['Shift ↓'], label: 'Add the goal below to the selection', group: 'Navigate', match: shifted('ArrowDown') },
  { id: 'periodPrev', keys: [','], label: 'Previous period, briefing or Desk page', group: 'Navigate', match: key(',') },
  { id: 'periodNext', keys: ['.'], label: 'Next period, briefing or Desk page', group: 'Navigate', match: key('.') },
  { id: 'today', keys: ['t'], label: 'All columns back to now', group: 'Navigate', match: key('t') },
  { id: 'focus', keys: ['f'], label: 'Focus Day or Week; again to leave', group: 'Navigate', match: key('f') },
  { id: 'search', keys: ['Ctrl K'], label: 'Search everything', group: 'Navigate', match: mod('k'), global: true },
  { id: 'escape', keys: ['Esc'], label: 'Close / leave focus mode', group: 'Navigate', match: (e) => e.key === 'Escape' },

  { id: 'new', keys: ['n'], label: 'New goal in column', group: 'Capture & edit', match: key('n') },
  { id: 'newSub', keys: ['Shift N'], label: 'New subgoal of the selected goal', group: 'Capture & edit', match: key('N') },
  { id: 'rename', keys: ['Enter', 'F2'], label: 'Rename', group: 'Capture & edit', match: named('Enter', 'F2') },
  { id: 'done', keys: ['Space', 'x'], label: 'Toggle done (x on a focused row)', group: 'Capture & edit', match: key(' ', 'x') },
  { id: 'open', keys: ['o'], label: 'Open details (or click the goal)', group: 'Capture & edit', match: key('o') },
  { id: 'menu', keys: ['Shift F10'], label: 'Actions menu (or …, or right-click)', group: 'Capture & edit',
    match: (e) => e.key === 'ContextMenu' || (e.shiftKey && e.key === 'F10') },
  { id: 'color', keys: ['c', '1–6'], label: 'Color (then 0 to clear)', group: 'Capture & edit', chord: 'c', match: key('0', '1', '2', '3', '4', '5', '6') },
  { id: 'tag', keys: ['#', 'g'], label: 'Tags (g on keyboards where # needs AltGr)', group: 'Capture & edit', match: key('#', 'g') },
  { id: 'recur', keys: ['r'], label: 'Repeat…', group: 'Capture & edit', match: key('r') },
  { id: 'delete', keys: ['Del', 'Backspace'], label: 'Delete (undoable)', group: 'Capture & edit', match: named('Delete', 'Backspace') },
  { id: 'undo', keys: ['z', 'Ctrl Z'], label: 'Undo', group: 'Capture & edit', match: (e) => key('z')(e) || mod('z')(e) },
  { id: 'private', keys: ['p'], label: 'Mark #private, or unmark', group: 'Capture & edit', match: key('p') },

  { id: 'indent', keys: ['Tab'], label: 'Make a subgoal of the goal above (not in the Calendar)', group: 'Move', match: named('Tab') },
  { id: 'outdent', keys: ['Shift Tab'], label: 'Move up a level', group: 'Move', match: shifted('Tab') },
  { id: 'reorderUp', keys: ['Alt ↑'], label: 'Move up', group: 'Move', match: alt('ArrowUp') },
  { id: 'reorderDown', keys: ['Alt ↓'], label: 'Move down', group: 'Move', match: alt('ArrowDown') },
  { id: 'pushNext', keys: ['Alt .'], label: 'Push to next period', group: 'Move', match: alt('Period') },
  { id: 'pushPrev', keys: ['Alt ,'], label: 'Pull to previous period', group: 'Move', match: alt('Comma') },
  { id: 'movePicker', keys: ['m'], label: 'Move to… (then d w m q y)', group: 'Move', match: key('m') },
  { id: 'block', keys: ['b'], label: 'Block a timed goal in your calendar', group: 'Move', match: key('b') },

  // The Desk's new spark (docs/UI.md rule 20): on the Desk only, as the overlay's +.
  { id: 'newSpark', keys: ['s'], label: 'New spark (on the Desk)', group: 'Capture & edit', match: key('s') },

  { id: 'filterAll', keys: ['0'], label: 'Filter: show all', group: 'Filter', match: key('0') },
  { id: 'filterChip', keys: ['1–9'], label: 'Filter: toggle a pinned tag (Untagged last)', group: 'Filter',
    match: key('1', '2', '3', '4', '5', '6', '7', '8', '9') },
  { id: 'filterFocus', keys: ['/'], label: 'Filter box', group: 'Filter', match: key('/') },

  // Your Inbox: one key, one row in dispatch, so t, m and x reach it as `today`, `movePicker` and `done` (rows
  // above that match them first); this row matches only the letters nothing else has. `?` lists each key (LISTED).
  { id: 'place', keys: ['t', 'w', 'm', 'd', 'x'], group: 'Inbox', listed: false, match: key('w', 'd') },
  // Its contact decisions (ADR 0065): a adds a moment to a contact or applies a held change, n (the `new` row)
  // makes a new contact of a moment, o (the `open` row) opens a suggested merge's view, x ignores or dismisses one, as
  // it dismisses work; Shift X does that with a note. On a held message or GitHub write a goes to Send or Allow
  // once, and Enter or a click does it: no key alone sends anything; x discards or refuses it. On the rest o opens where
  // it's settled and x dismisses it. On a hook's call for an agent a goes to Allow once, d (the place row) and n open
  // Allow for 30 days… and Allow from now on…, which take the code, and x dismisses it. These rows match a and X, which
  // nothing else has.
  { id: 'decide', keys: ['a', 'n', 'o'], group: 'Inbox', listed: false, match: key('a') },
  { id: 'decideNote', keys: ['Shift X'], group: 'Inbox', listed: false, match: key('X') },
  // The daily review (on the Highlights page), likewise: Enter, k, m, l, x, o, n and f (its star)
  // reach it as rename, selPrev, movePicker, colNext, done, open, new and focus; this row matches u, which nothing else has.
  { id: 'review', keys: ['Enter', 'k', 'm', 'l', 'x', 'o', 'n', 'f', 'u'], group: 'Daily review', listed: false, match: key('u') },

  { id: 'help', keys: ['?'], label: 'Show shortcuts', group: 'Navigate', match: (e) => e.key === '?' && !e.ctrlKey && !e.metaKey },
];

/** Rows `?` lists that dispatch nothing of their own: every one of these keys is a KEYMAP row's. The Inbox's and the
 *  daily review's, a row per key of their `listed: false` rows (Inbox.svelte, Review.svelte have what each does).
 *  Going through your highlights, in Favorites, Documents and a document's highlights view: these reach the
 *  page as selNext, selPrev, rename, open, focus, new or escape. */
export const LISTED: Listed[] = [
  { keys: ['t'], label: 'Today', group: 'Inbox' },
  { keys: ['w'], label: 'This week', group: 'Inbox' },
  { keys: ['m'], label: 'This month', group: 'Inbox' },
  { keys: ['d'], label: 'Pick a date · Allow for 30 days…', group: 'Inbox' }, // 30 days: a hook's call
  { keys: ['x'], label: 'Dismiss or refuse', group: 'Inbox' },
  { keys: ['a', 'o'], label: 'Add, apply, go to Send…', group: 'Inbox' }, // one row: the sheet mustn't scroll (capture.spec.ts)
  { keys: ['n'], label: 'New contact · Allow from now on…', group: 'Inbox' },
  { keys: ['Shift X'], label: 'The same, with a note…', group: 'Inbox' },

  { keys: ['Enter', 'k'], label: 'Keep', group: 'Daily review' },
  { keys: ['m'], label: 'More often', group: 'Daily review' },
  { keys: ['l'], label: 'Less often', group: 'Daily review' },
  { keys: ['x'], label: 'Not again', group: 'Daily review' },
  { keys: ['o'], label: 'Open in its article, book or episode', group: 'Daily review' },
  { keys: ['n'], label: 'Add or edit the note', group: 'Daily review' },
  { keys: ['f'], label: 'Favorite or unfavorite', group: 'Daily review' },
  { keys: ['u'], label: 'Undo the last answer', group: 'Daily review' },

  { keys: ['↓', 'j'], label: 'Next highlight (a document, in Documents)', group: 'Highlights' },
  { keys: ['↑', 'k'], label: 'Previous highlight', group: 'Highlights' },
  { keys: ['Enter', 'o'], label: 'Open it: show it, a document’s highlights, or its drawer', group: 'Highlights' },
  { keys: ['f'], label: 'Favorite or unfavorite', group: 'Highlights' }, // as the star's own label, and the Favorites page
  { keys: ['n'], label: 'Add or edit its note', group: 'Highlights' },
  { keys: ['Esc'], label: 'Close the drawer, or back to the list on a phone', group: 'Highlights' },

  // The Chat page's list, while the focus is in it: its own keys (ChatList.svelte), heard there, not dispatched.
  // Short labels: the group shares the last row with Filter, and the sheet mustn't scroll on a laptop (capture.spec.ts).
  { keys: ['Space'], label: 'Tick the focused chat’s box', group: 'Chat' },
  { keys: ['Esc'], label: 'Clear the selection', group: 'Chat' },
  { keys: ['Del', 'Backspace'], label: 'Delete the selection, or the focused chat', group: 'Chat' },

  // The Desk's sparks (rule 19): ← and → (not h and l), the colPrev and colNext rows.
  { keys: ['←', '→'], label: 'Desk: previous, next spark', group: 'Navigate' },
];

/** What `?` lists (HelpOverlay.svelte): by group, in GROUPS' order, each group's listed KEYMAP rows in their order, then its
 *  LISTED rows. */
const SHOWN: Listed[] = [...KEYMAP.filter((d): d is Def & Listed => d.listed !== false), ...LISTED];
export const HELP = GROUPS.map((g) => ({ name: g, rows: SHOWN.filter((d) => d.group === g) }));

export type Handler = (e: KeyboardEvent) => unknown; // return exactly false to let lower layers try
type Layer = { handlers: Partial<Record<KeyId, Handler>>; exclusive: boolean; priority: number };

const layers: Layer[] = [];
const CHORD_MS = 1500;
let chord: { key: string; at: number } | null = null;

/** Layers are ordered by priority (board 0, focus modes 1, dialogs 2 by default when exclusive), then by
 *  binding order; Svelte mounts children before parents, so order alone can't express "on top". */
export function bind(handlers: Partial<Record<KeyId, Handler>>, opts: { exclusive?: boolean; priority?: number } = {}): () => void {
  const layer = { handlers, exclusive: !!opts.exclusive, priority: opts.priority ?? (opts.exclusive ? 2 : 0) };
  const at = layers.findLastIndex((l) => l.priority <= layer.priority) + 1;
  layers.splice(at, 0, layer);
  return () => layers.splice(layers.indexOf(layer), 1);
}

export function isTyping(target: EventTarget | null): boolean {
  const el = target as HTMLElement | null;
  return !!el && (el.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(el.tagName));
}

export function dispatch(e: KeyboardEvent): boolean {
  if (e.isComposing) return false;
  if (isTyping(e.target)) {
    const def = KEYMAP.find((d) => d.global && d.match(e));
    return def ? run(def, e) : false;
  }
  if ((e.key === 'Enter' || e.key === ' ') && (e.target as Element | null)?.closest?.('button, a[href], summary, [role=button]')) return false;
  const pending = chord && Date.now() - chord.at < CHORD_MS ? chord.key : null;
  chord = null;
  const def = KEYMAP.find((d) => (d.chord ? d.chord === pending : true) && d.match(e))
    ?? (KEYMAP.some((d) => d.chord && key(d.chord)(e)) ? null : undefined);
  if (def === null) {
    chord = { key: e.key, at: Date.now() }; // first key of a chord: wait for the second
    e.preventDefault();
    return true;
  }
  return def ? run(def, e) : false;
}

function run(def: Def, e: KeyboardEvent): boolean {
  for (let i = layers.length - 1; i >= 0; i--) {
    const handler = layers[i].handlers[def.id];
    if (handler && handler(e) !== false) {
      e.preventDefault();
      return true;
    }
    if (layers[i].exclusive) return false;
  }
  return false;
}

export function install(target: Window = window): () => void {
  const listener = (e: KeyboardEvent) => void dispatch(e);
  target.addEventListener('keydown', listener);
  return () => target.removeEventListener('keydown', listener);
}
