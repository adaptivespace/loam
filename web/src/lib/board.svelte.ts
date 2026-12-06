// UI state for the board: which period each column shows, focus, selection and open panels.

import { addDays, HORIZONS, periodStart, shift, today as todayIn, type Horizon } from './periods';
import type { Apply } from './store.svelte';

const STORAGE = 'loam.board';

/** Focus mode: one horizon at full width, or off. */
export type Focus = 'day' | 'week' | null;

/** Focus mode has a hash, like every page: `#/calendar` is Day focus, `#/calendar/week` Week focus, anything
 *  else is off. The hash is the truth; App sets `board.focus` from it, and that is what the components read. */
export function focusOf(hash: string): Focus {
  if (hash === '#/calendar/week') return 'week';
  return hash === '#/calendar' || hash.startsWith('#/calendar/') ? 'day' : null;
}

export const focusHash = (f: Focus): string => (f === 'week' ? '#/calendar/week' : f ? '#/calendar' : '#/');

/** Go to a focus mode (or leave it) through the hash. Day ↔ Week replaces the history entry, so Back leaves focus
 *  mode instead of undoing the flip. `board.focus` follows at once, so a key pressed next already sees it. */
export function showFocus(f: Focus) {
  const to = focusHash(f);
  if (f && focusOf(location.hash)) location.replace(to);
  else location.hash = to;
  board.setFocus(f);
}

/** A pending "This one / This and following" question about a recurring goal, answered by ScopePrompt. */
export type ScopeAsk = { kind: 'edit' | 'delete'; x: number; y: number; answer: (choice: Apply | null) => void };

type Saved = {
  collapsed?: Partial<Record<Horizon, boolean>>; expanded?: Partial<Record<Horizon, boolean>>;
  tipsDismissed?: boolean; open?: Record<string, boolean>;
};

function saved(): Saved {
  try {
    return JSON.parse(localStorage.getItem(STORAGE) ?? '{}');
  } catch {
    return {};
  }
}

/** Which columns are rails. Life starts collapsed; before every column could collapse only `expanded.life` was saved. */
function savedCollapsed(s: Saved): Partial<Record<Horizon, boolean>> {
  return s.collapsed ?? { life: !s.expanded?.life };
}

class Board {
  tz = $state('UTC'); // until the session says the server's (LOAM_TIMEZONE)
  /** Ticks every minute so "today" (pills, underlines, the now-line) moves on at midnight. */
  now = $state(Date.now());
  periods = $state({} as Record<Horizon, string | null>);
  /** The active column: highlighted, and where `n`, arrows and the other column shortcuts act. Set by the
   *  pointer moving over a column, by clicks and by ← →; use setCol() so the selection follows the rule. */
  col = $state<Horizon>('day');
  selected = $state<string | null>(null);
  /** Extra goals selected with Shift+↑/↓ or Ctrl/Cmd+click; bulk actions apply to these plus `selected`. */
  multi = $state<string[]>([]);
  editing = $state<string | null>(null);
  capture = $state<Horizon | null>(null);
  /** Shift+N: the goal whose new subgoal is being typed. */
  subCapture = $state<string | null>(null);
  details = $state<string | null>(null);
  /** Opens the details at a section (r: the repeat control). */
  detailsFocus = $state<'repeat' | null>(null);
  /** Goals the tag picker works on. */
  tagging = $state<string[] | null>(null);
  searching = $state(false);
  filterOpen = $state(false);
  scope = $state<ScopeAsk | null>(null);
  /** Briefly highlighted after Ctrl+K jumps to it. */
  flash = $state<string | null>(null);
  /** Expanded subgoal trees, per goal. */
  open = $state<Record<string, boolean>>(saved().open ?? {});
  /** The open actions menu: which goal, and where (viewport px). From a button its right edge lines up
   *  with the button's; from a right-click it opens at the pointer. */
  menu = $state<{ id: string; x: number; y: number; align: 'start' | 'end' } | null>(null);

  /** Follows the hash (showFocus, App): see focusOf. */
  focus = $state<Focus>(null);
  /** Calendar's list opened over its detail below 860 px (ListPane's peek): one state for Day and Week, so a flip
   *  between them keeps it open; leaving Calendar folds it. */
  calendarOpen = $state(false);
  help = $state(false);
  /** The calendar event whose details are open, and the one being linked to a goal. */
  eventDetails = $state<number | null>(null);
  /** A new calendar event being written (P6): its day and, from the Day grid, its start. */
  newEvent = $state<{ day: string; start?: string } | null>(null);
  linking = $state<number | null>(null);
  moving = $state<string | null>(null);
  /** The goal being planned again (the period picker is open for it). */
  planning = $state<string | null>(null);
  /** A goal is being dragged: the column nav stays visible (its arrows page the column) and the active
   *  column doesn't follow the pointer. */
  dragging = $state(false);
  /** Columns collapsed to a rail, remembered. A rail opens while it's the active column (reached with ← →). */
  collapsed = $state<Partial<Record<Horizon, boolean>>>(savedCollapsed(saved()));
  tipsDismissed = $state(saved().tipsDismissed ?? false);

  openMenu(id: string, anchor: Element | { x: number; y: number }) {
    if (anchor instanceof Element) {
      const r = anchor.getBoundingClientRect();
      this.menu = { id, x: r.right, y: r.bottom + 4, align: 'end' };
    } else this.menu = { id, ...anchor, align: 'start' };
  }

  constructor() {
    this.toNow();
    if (typeof window !== 'undefined') setInterval(() => (this.now = Date.now()), 60_000);
  }

  today() {
    return todayIn(this.tz, new Date(this.now));
  }

  current(h: Horizon) {
    return periodStart(h, this.today());
  }

  toNow() {
    this.goTo('day', this.today());
  }

  /** Week focus's seven days: from the Day column's day, which is today on the way in (setFocus). */
  get focusWeek(): string[] {
    return Array.from({ length: 7 }, (_, i) => addDays(this.periods.day!, i));
  }

  /** ‹ › and , . in focus mode: Day focus moves by a day, Week focus by seven, into the past as well (docs/UI.md, Calendar). */
  pageFocus(n: number) {
    this.goTo('day', addDays(this.periods.day!, this.focus === 'week' ? 7 * n : n));
  }

  /** Switch focus mode. Day → Week starts today, whichever day was showing (the owner's call); from the board,
   *  Week focus starts today on the current week, and otherwise where the Day column is (a paged Week column's Monday,
   *  or the window a Back returns to), unless that is past: Week opens on today and the next 6 days, and ‹ goes back from there.
   *  Week → Day shows today if it's among the seven, else their first day. */
  setFocus(next: Focus) {
    if (!next) this.calendarOpen = false;
    if (next === 'week' && (this.focus === 'day' || (!this.focus && this.periods.week === this.current('week')) || (this.focus !== 'week' && this.periods.day! < this.today()))) this.toNow();
    if (this.focus === 'week' && next === 'day' && this.focusWeek.includes(this.today())) this.goTo('day', this.today());
    this.focus = next;
  }

  /** Page one column; the others move with it (see goTo). Today (the button, `t`) is toNow(): every column to now. */
  page(h: Horizon, n: number) {
    const start = this.periods[h];
    if (start) this.goTo(h, shift(h, start, n));
  }

  /** Show the period containing `d` in column h, and move every other column to the period, in its own
   *  horizon, that contains the first day of that one: Day back to Sun 18 Oct takes Week to week 42; Week to
   *  week 45 takes Day to Mon 2 Nov, Month to November, Quarter to Q4. The columns always tell one story.
   *  A move lets go of the selection, the selected goal and the multi-selection alike: they're in the periods you
   *  left, still on screen dimmed while the new ones load and then gone, and a goal shortcut (x, Del, #, a colour)
   *  must not act on them. Unlike leaving a column (setCol), which keeps a multi-selection that may span
   *  columns: here every column moves at once, so nothing of it is left in sight. */
  goTo(h: Horizon, d: string | null) {
    if (h === 'life' || !d) return;
    const first = periodStart(h, d)!;
    for (const x of HORIZONS) {
      const to = periodStart(x, first);
      if (this.periods[x] === to) continue;
      this.periods[x] = to;
      this.selected = null;
      this.multi = [];
    }
  }

  /** Make a column the active one. Leaving a column clears the selected goal, so a goal shortcut can never
   *  act on a goal in a column you're no longer in; a multi-selection is kept (it may span columns). */
  setCol(h: Horizon) {
    if (this.col === h) return;
    this.col = h;
    this.selected = null;
  }

  /** The last pointer position seen anywhere (Board records every move, dialogs included), and whether the
   *  latest move really moved. Chrome fires a move at the old coordinates when the page changes under a resting
   *  pointer (a dialog closing, a row appearing): such a move must not switch columns. Not reactive. */
  private pointer = { x: -1, y: -1 };
  pointerMoved = false;
  notePointer(e: PointerEvent) {
    this.pointerMoved = e.clientX !== this.pointer.x || e.clientY !== this.pointer.y;
    this.pointer = { x: e.clientX, y: e.clientY };
  }

  /** Whether the active column may follow the pointer right now: not during a drag, and not while something
   *  is open that the keyboard is busy with (capture, rename, a menu, a picker, a dialog). */
  get hoverLocked(): boolean {
    return this.dragging || !!(this.capture || this.subCapture || this.editing || this.menu || this.moving || this.planning
      || this.tagging || this.details || this.eventDetails || this.newEvent || this.linking || this.searching || this.filterOpen || this.help || this.scope);
  }

  /** A column shows as a rail when it's collapsed, unless it's the active column: ← → open it in passing. */
  rail(h: Horizon): boolean {
    return !!this.collapsed[h] && this.col !== h;
  }

  setCollapsed(h: Horizon, collapsed: boolean) {
    this.collapsed[h] = collapsed;
    this.persist();
  }

  setOpen(id: string, open: boolean) {
    if (open) this.open[id] = true;
    else delete this.open[id];
    this.persist();
  }

  /** Ctrl/Cmd-click on a goal: into or out of the multi-selection, which starts from the selected goal. */
  pickMore(id: string) {
    const base = this.multi.length || !this.selected || this.selected === id ? this.multi : [this.selected];
    this.multi = base.includes(id) ? base.filter((x) => x !== id) : [...base, id];
    this.selected = id;
  }

  /** The selection bulk actions apply to: the multi-selection, or the selected goal. */
  targets(): string[] {
    return this.multi.length ? [...new Set([...this.multi, ...(this.selected ? [this.selected] : [])])] : this.selected ? [this.selected] : [];
  }

  /** Ask "this one or this and following?" next to a point; resolves null when cancelled. */
  askScope(kind: ScopeAsk['kind'], at: Element | { x: number; y: number } | null): Promise<Apply | null> {
    const r = at instanceof Element ? at.getBoundingClientRect() : null;
    const pos = r ? { x: r.left, y: r.bottom + 6 } : at instanceof Element || !at ? { x: innerWidth / 2 - 130, y: innerHeight / 3 } : at;
    this.scope?.answer(null);
    return new Promise((resolve) => (this.scope = { kind, ...pos, answer: (choice) => { this.scope = null; resolve(choice); } }));
  }

  /** Scroll to and highlight a goal for a moment (after a jump). */
  highlight(id: string) {
    this.flash = id;
    setTimeout(() => this.flash === id && (this.flash = null), 1600);
  }

  dismissTips() {
    this.tipsDismissed = true;
    this.persist();
  }

  private persist() {
    try {
      localStorage.setItem(STORAGE, JSON.stringify({ collapsed: this.collapsed, tipsDismissed: this.tipsDismissed, open: this.open }));
    } catch {
      /* storage unavailable: state just isn't remembered */
    }
  }
}

export const board = new Board();
