// Optimistic goal store. Every mutation applies locally first, then sends. Requests are serialised per
// goal (and per series), the last server reply replaces the local copy, and a failure reverts to the last
// confirmed server state and offers Retry. Every user action pushes its inverse onto a 20-step undo stack.
//
// The writes that may wait for a connection (ADR 0057) go through the outbox: a tick or untick, a capture, and
// any change to a goal whose capture the server hasn't confirmed (but making it repeat). They're kept on the device
// before anything is sent, so offline they wait, and a reload shows them (resume). Offline, every other write is
// refused with "Needs a connection" (editable says which), as the board shows it.

import { api, HttpError } from './api';
import { board } from './board.svelte';
import { connection } from './connection.svelte';
import { offline, unreachable, within } from './offline';
import { ELSEWHERE, outbox, Unsynced, type Method } from './outbox.svelte';
import { periodEnd, today as todayIn, type Horizon } from './periods';
import { parseTags, retag, tagKey } from './tags';
import { toast } from './toasts.svelte';
import { ulid } from './ulid';

export type Freq = 'daily' | 'weekdays' | 'weekly' | 'monthly' | 'yearly';
/** A day of the week, as a weekly rule names its days (loam.recurrence.DAYS). */
export type Day = 'mon' | 'tue' | 'wed' | 'thu' | 'fri' | 'sat' | 'sun';
/** `days`: a weekly rule's chosen days, null for any other (weekly on its own day). */
export type Recur = { freq: Freq; until: string | null; anchor?: string; days?: Day[] | null };
export type Apply = 'this' | 'following';
export type Progress = { done: number; total: number };

export type Goal = {
  id: string;
  title: string;
  notes_md: string;
  horizon: Horizon | null; // null: a checklist subgoal, shown only under its parent
  period_start: string | null;
  period_end: string | null;
  start_time: string | null;
  end_time: string | null;
  color: string | null;
  done_date: string | null;
  /** Done because its last open child was ticked: it reopens on its own when a child reopens. */
  done_auto: boolean;
  /** The goal it was planned again from (a ritual's earlier copy), if any. */
  copied_from: string | null;
  tags: string[];
  parent_id: string | null;
  parent: { id: string; title: string; horizon: Horizon | null; period_start: string | null; period_end: string | null } | null;
  progress: Progress;
  recurring: boolean;
  series_id: string | null;
  occurrence_date: string | null;
  recur: Recur | null;
  skipped: boolean;
  in_parent: Progress | null; // a recurring child's share of its parent's progress
  comment_count: number;
  attachment_count: number;
  /** The agent it's assigned to, by its name today ("<name> (deleted)" for a deleted one); null: yours. */
  assignee: string | null;
  assignee_id: number | null;
  /** #private: yours to mark (p, markPrivate) and unmark; marking marks every subgoal too, unmarking only the goal.
   *  Hidden from every agent below private. */
  private: boolean;
  /** A task's ceiling: its runs read up to it; null, its agent's clearance. Raising it takes the code. */
  ceiling: 'standard' | 'restricted' | 'private' | null;
  sort_period: number;
  sort_parent: number;
  created_at: string;
  modified_at: string;
  created_by: string;
  modified_by: string;
};

export type Editable = Partial<Pick<Goal, 'title' | 'notes_md' | 'color' | 'start_time' | 'end_time' | 'done_date' | 'tags' | 'assignee_id' | 'assignee' | 'private'>>;
export type Anchor = { after_id?: string; before_id?: string };
export type MoveBody = { horizon: Horizon | null; date: string | null; parent_id?: string | null; apply?: Apply; new_id?: string } & Anchor;
/** Where a move puts a goal besides its slot: under a parent (undefined keeps it), for an occurrence how far. */
export type MoveOpts = { parentId?: string | null; apply?: Apply };
export type PlanAgainBody = { horizon: Horizon; date: string | null; id: string };

/** A write through the outbox: the transport's own call (op, id, body), and what "Couldn't sync" and a reload
 *  show of it. `slot`: a subgoal capture's parent's, for "Add as a top-level goal". */
export type Queued = {
  op: 'create' | 'patch' | 'move' | 'remove' | 'restore'; id: string; body?: Record<string, unknown>;
  label: string; title: string; local: Goal | null; slot?: { horizon: Horizon; date: string | null };
};

export interface Transport {
  list(h: Horizon, from: string | null, to: string | null): Promise<Goal[]>;
  create(body: Record<string, unknown>): Promise<Goal>;
  patch(id: string, body: Record<string, unknown>): Promise<Goal>;
  move(id: string, body: MoveBody): Promise<Goal>;
  remove(id: string, apply?: Apply): Promise<void>;
  restore(id: string): Promise<Goal>;
  planAgain(id: string, body: PlanAgainBody): Promise<Goal>;
  /** The range as last kept for offline, if anything covers it. */
  kept?(h: Horizon, from: string | null, to: string | null): Promise<Goal[] | undefined>;
  /** Keep the write, then send it in order, after `after` too: the server's answer, ELSEWHERE, or Unsynced.
   *  Without it, the store sends each write itself, as before. */
  queue?(w: Queued, after?: Promise<unknown>): Promise<unknown>;
  /** Whether the goal's capture is still waiting to reach the server. */
  unsynced?(id: string): boolean;
}

const ROUTES: Record<Queued['op'], (id: string) => [Method, string]> = {
  create: () => ['POST', '/goals'],
  patch: (id) => ['PATCH', `/goals/${id}`],
  move: (id) => ['POST', `/goals/${id}/move`],
  remove: (id) => ['DELETE', `/goals/${id}`],
  restore: (id) => ['POST', `/goals/${id}/restore`],
};

/** A horizon's goals in [from, to) (life: null, null), each with its subtree, as the server lists them. */
export async function fetchGoals(h: Horizon, from: string | null, to: string | null): Promise<Goal[]> {
  const q = new URLSearchParams({ horizon: h, include: 'subtree', skipped: 'true', ...(from && to ? { from, to } : {}) });
  return (await api.get<{ goals: Goal[] }>(`/goals?${q}`)).goals;
}

export const http: Transport = {
  list: (h, from, to) => offline.read({ kind: 'goals', horizon: h, from, to }, () => fetchGoals(h, from, to)), // kept on the way
  create: (body) => api.post('/goals', body),
  patch: (id, body) => api.patch(`/goals/${id}`, body),
  move: (id, body) => api.post(`/goals/${id}/move`, body),
  remove: (id, apply) => api.del(`/goals/${id}${apply === 'following' ? '?apply=following' : ''}`),
  restore: (id) => api.post(`/goals/${id}/restore`),
  planAgain: (id, body) => api.post(`/goals/${id}/plan-again`, body),
  kept: async (h, from, to) => {
    const range = { kind: 'goals', horizon: h, from, to } as const;
    const goals = await offline.kept<Goal[]>(range);
    return goals && within(goals, range);
  },
  queue: ({ op, id, body, label, title, local, slot }, after) => {
    const [method, path] = ROUTES[op](id);
    return outbox.add({ goal: id, label, title, method, path, body: body ?? (op === 'restore' ? {} : undefined), local, slot }, after);
  },
  unsynced: (id) => outbox.unsynced(id),
};

/** The six goal colors, in shortcut order (c then 1–6). Stored and sent byte-exact. */
export const PALETTE = ['#ecce32', '#df496d', '#92ce14', '#278dea', '#955be0', '#f2713a'];
/** Subgoals go at most this many levels below a top-level goal. */
export const MAX_DEPTH = 3;

/** A failure, with its Retry; null for a refusal there's nothing to retry ("Needs a connection"). */
type Notify = (message: string, retry: (() => void) | null) => void;
export type UndoEntry = { label: string; run: () => void };
const STEP = 1024;
const UNDO_LIMIT = 20;
/** What a patch sends: an assignment goes as the agent's id only. Its name is just for showing it until the
 *  server answers, and could be stale after a rename. */
const wire = ({ assignee: _, ...rest }: Editable) => rest;
const bySort = (a: Goal, b: Goal) => a.sort_period - b.sort_period || (a.id < b.id ? -1 : 1);
const byParentSort = (a: Goal, b: Goal) => a.sort_parent - b.sort_parent || (a.id < b.id ? -1 : 1);

export class GoalStore {
  goals = $state<Record<string, Goal>>({});
  /** Range keys whose first load has finished; the board shows skeletons only before that. */
  loaded = $state<Record<string, boolean>>({});
  /** Range keys whose load found no connection and nothing kept for them offline, until one lands. */
  unavailable = $state<Record<string, boolean>>({});
  undoDepth = $state(0);
  /** Skipped occurrences are loaded but hidden unless this is on (the drawer's "Show skipped"). */
  showSkipped = $state(false);

  private confirmed = new Map<string, Goal | null>(); // last server state; null = deleted on the server
  private chains = new Map<string, Promise<unknown>>();
  private pending = new Map<string, number>();
  // Every local change and every confirmation bumps seq; a list reply older than a goal's last touch
  // must not overwrite or delete it (the list may have been computed before that change landed).
  private seq = 0;
  private touched = new Map<string, number>();
  private undoStack: UndoEntry[] = [];
  private tracked = new Map<string, { h: Horizon; from: string | null; to: string | null; refs: number }>();
  /** Goals whose children are all in the store (they came with their subtree), so progress can be local. */
  private complete = new Set<string>();
  /** Goals created in a slot whose create hasn't landed, and not moved since: the server will put each last in its
   *  slot, so until then they stay after everything else the store knows there, as typed (see keepLast).
   *  staff-engineer: known limit: a goal dragged among unsaved captures leaves this set, while they keep being placed
   *  last around it, so it can sit in the wrong place until its move's reply lands. */
  private appended = new Set<string>();

  constructor(private t: Transport = http, private notify: Notify = defaultNotify) {}

  // --- reading ---------------------------------------------------------------------------------

  shows(g: Goal) {
    return !g.skipped || this.showSkipped;
  }

  inSlot(h: Horizon, start: string | null): Goal[] {
    return Object.values(this.goals).filter((g) => g.horizon === h && g.period_start === start && this.shows(g)).sort(bySort);
  }

  /** A column's top level: goals of the slot that aren't already shown under an ancestor in the same column. */
  topLevel(h: Horizon, start: string | null): Goal[] {
    return this.inSlot(h, start).filter((g) => !this.ancestors(g).some((a) => a.horizon === h && a.period_start === start));
  }

  /** Children in order. A recurring child is one row: its occurrence for now (or the next, or the last). */
  childrenOf(id: string, today: string): Goal[] {
    const kids = Object.values(this.goals).filter((g) => g.parent_id === id && this.shows(g));
    const series = new Map<string, Goal[]>();
    const out: Goal[] = [];
    for (const k of kids) {
      if (k.series_id) series.set(k.series_id, [...(series.get(k.series_id) ?? []), k]);
      else out.push(k);
    }
    for (const occs of series.values()) {
      occs.sort((a, b) => (a.period_start! < b.period_start! ? -1 : 1));
      out.push(occs.find((o) => o.period_end! >= today) ?? occs.at(-1)!);
    }
    return out.sort(byParentSort);
  }

  /** Parent first, up to the top-level goal, as far as the store knows them. */
  ancestors(g: Goal): Goal[] {
    const out: Goal[] = [];
    for (let p = g.parent_id && this.goals[g.parent_id]; p && out.length <= MAX_DEPTH; p = p.parent_id && this.goals[p.parent_id]) out.push(p);
    return out;
  }

  /** Levels of children below a goal: 0 without any. */
  height(id: string, today: string): number {
    const kids = this.childrenOf(id, today);
    return kids.length ? 1 + Math.max(...kids.map((k) => this.height(k.id, today))) : 0;
  }

  /** Whether `id` (with its subtree) may go under `parentId`: no cycles, no repeating parent, at most 3 deep. */
  canNest(id: string, parentId: string, today: string): boolean {
    const parent = this.goals[parentId];
    if (!parent || parent.recurring || this.goals[id]?.recurring || id === parentId) return false;
    if (this.ancestors(parent).some((a) => a.id === id)) return false;
    return this.ancestors(parent).length + 1 + this.height(id, today) <= MAX_DEPTH;
  }

  progressOf(g: Goal, today: string): Progress {
    if (!this.complete.has(g.id)) return g.progress;
    let done = 0, total = 0;
    for (const k of this.childrenOf(g.id, today)) {
      const share = k.recurring && k.in_parent ? k.in_parent : { done: k.done_date ? 1 : 0, total: 1 };
      done += share.done;
      total += share.total;
    }
    return { done, total };
  }

  isPending(id: string) {
    return (this.pending.get(id) ?? 0) > 0;
  }

  /** Whether the goal can be changed now beyond a tick: online, or its capture hasn't reached the server. */
  editable(id: string): boolean {
    return connection.online || !!this.t.unsynced?.(id);
  }

  /** A write kept from before a reload: shown as it was made, and pending until the outbox has sent it. */
  resume(id: string, local: Goal | null, sent: Promise<unknown>) {
    if (local) this.complete.add(id);
    this.mutate(id, local, () => arrived(sent, local, this), '', () => {});
  }

  /** Load [from, to) for one horizon (life: from/to null), with every goal's subtree. Goals changed locally
   *  since the request started keep their local copy. Offline, a range not loaded yet comes from what's kept: it
   *  only adds goals the store doesn't hold, and deletes none, as the store's copies are as new or newer. */
  async load(h: Horizon, from: string | null, to: string | null) {
    const started = this.seq;
    const key = `${h}|${from}|${to}`;
    let kept = false;
    const fresh = await this.t.list(h, from, to).catch(async (err: unknown) => {
      const hit = unreachable(err) && !this.loaded[key] ? await this.t.kept?.(h, from, to) : undefined;
      if (!hit) {
        if (unreachable(err) && !this.loaded[key]) this.unavailable[key] = true; // a refresh's: still shown
        throw err;
      }
      kept = true;
      return hit;
    });
    delete this.unavailable[key];
    const stale = (id: string) => this.isPending(id) || (this.touched.get(id) ?? 0) > started;
    const inRange = (g: Goal) => g.horizon === h && (from === null || (g.period_start! >= from && g.period_start! < to!));
    // What this reply speaks for: goals in range, and the non-recurring goals below them.
    const kids = new Map<string, Goal[]>();
    for (const g of Object.values(this.goals)) if (g.parent_id) kids.set(g.parent_id, [...(kids.get(g.parent_id) ?? []), g]);
    const scope = new Set<string>();
    const queue = [...Object.values(this.goals), ...fresh].filter(inRange).map((g) => g.id);
    while (queue.length) {
      const id = queue.pop()!;
      if (scope.has(id)) continue;
      scope.add(id);
      for (const k of kids.get(id) ?? []) if (!k.recurring || inRange(k)) queue.push(k.id);
    }
    const seen = new Set(fresh.map((g) => g.id));
    for (const id of scope) {
      if (!kept && this.goals[id] && !seen.has(id) && !stale(id) && this.confirmed.has(id)) {
        delete this.goals[id];
        this.confirmed.set(id, null);
      }
    }
    for (const g of fresh) {
      this.complete.add(g.id);
      // Kept: never over the store's copy, nor bringing back one it saw deleted (confirmed null)
      if (stale(g.id) || (kept && (this.goals[g.id] || this.confirmed.get(g.id) === null))) continue;
      this.confirmed.set(g.id, g);
      this.goals[g.id] = g;
    }
    for (const id of this.appended) if (this.goals[id] && inRange(this.goals[id])) this.keepLast(h, this.goals[id].period_start);
    this.loaded[key] = true;
  }

  /** Keep a range fresh while something displays it; returns the cleanup. */
  track(h: Horizon, from: string | null, to: string | null): () => void {
    const key = `${h}|${from}|${to}`;
    const entry = this.tracked.get(key) ?? { h, from, to, refs: 0 };
    entry.refs++;
    this.tracked.set(key, entry);
    if (!this.loaded[key]) this.load(h, from, to).catch(() => {});
    return () => {
      if (--entry.refs === 0) this.tracked.delete(key);
    };
  }

  refresh() {
    return Promise.allSettled([...this.tracked.values()].map((r) => this.load(r.h, r.from, r.to)));
  }

  /** Put a goal fetched elsewhere (search) into the store without claiming anything about its range. */
  adopt(g: Goal) {
    if (!this.goals[g.id] && !this.isPending(g.id)) {
      this.confirmed.set(g.id, g);
      this.goals[g.id] = g;
    }
  }

  // --- actions (each records its inverse and returns the undo entry) ---------------------------

  create(input: { horizon: Horizon | null; period_start: string | null; title: string; parent_id?: string | null } & Editable, record = true): Goal {
    const now = new Date().toISOString();
    const siblings = input.horizon ? this.inSlot(input.horizon, input.period_start) : [];
    const kids = input.parent_id ? Object.values(this.goals).filter((g) => g.parent_id === input.parent_id).sort(byParentSort) : [];
    const goal: Goal = {
      id: ulid(), notes_md: '', color: null, start_time: null, end_time: null, done_date: null, done_auto: false, copied_from: null, parent_id: null,
      parent: null, progress: { done: 0, total: 0 }, recurring: false, series_id: null,
      occurrence_date: null, recur: null, skipped: false, in_parent: null, comment_count: 0, attachment_count: 0, assignee: null, assignee_id: null, ceiling: null, ...input,
      private: input.private ?? Boolean(input.parent_id && this.goals[input.parent_id]?.private), // a subgoal of a #private goal is one
      tags: [...new Map([...(input.tags ?? []), ...parseTags(input.title)].map((t) => [tagKey(t), t] as const)).values()],
      period_end: input.period_start && input.horizon ? periodEnd(input.horizon, input.period_start) : null,
      sort_period: input.horizon ? (siblings.at(-1)?.sort_period ?? 0) + STEP : 0,
      sort_parent: input.parent_id ? (kids.at(-1)?.sort_parent ?? 0) + STEP : 0,
      created_at: now, modified_at: now, created_by: 'me', modified_by: 'me',
    };
    this.complete.add(goal.id);
    const { id, title, horizon, period_start, parent_id, notes_md, color, start_time, end_time, assignee_id } = goal;
    // The server puts a new goal last in its slot (and under its parent) when the create lands, so goals typed in a
    // row must land in that order: each waits for the one above it (captured now, as in move), or the server's
    // reply could reorder the column under the selection.
    // staff-engineer: the chain costs one round trip per capture in a row. If long sprees get slow, the upgrade is a
    // server create that takes after_id (falling back to the end), so creates can go out at once again.
    const deps = [siblings.at(-1), kids.at(-1)].map((s) => s && this.chains.get(s.id));
    const body = { id, title, horizon, date: period_start, parent_id, notes_md, color, start_time, end_time, tags: input.tags, assignee_id };
    const attempt = (): unknown => {
      if (horizon) this.appended.add(id);
      // Kept now, before it waits on anything: the outbox sends in the order made. A checklist item keeps where
      // its parent is, for "Add as a top-level goal" if the parent is gone by then.
      const [h, date] = this.effectiveSlot(goal);
      const queued = this.queued({ op: 'create', id, body, label: 'Capture', title, local: goal, ...(parent_id && !horizon ? { slot: { horizon: h, date } } : {}) });
      const send = async () => {
        await Promise.allSettled(deps);
        const saved = await (queued ? queued() : this.t.create(body))
          .catch((err: unknown) => { this.appended.delete(id); throw err; }); // gone locally; a refresh that finds it saved places it
        if (saved) this.landed(id, saved);
        return saved;
      };
      const run = this.mutate(id, goal, send, `Couldn’t save “${goal.title}”`, attempt);
      this.keepLast(horizon, period_start); // a Retry's goal goes last again, not back to its old guess
      return run;
    };
    attempt();
    this.settle(parent_id, todayNow());
    if (record) this.record('Create', () => this.remove(id, false));
    return goal;
  }

  /** Edit fields. On an occurrence, `apply` says whether later ones change too; color, tags and the assignee
   *  always apply to the whole series, and done to this occurrence only. */
  update(id: string, patch: Editable, record = true, apply: Apply = 'this'): UndoEntry | undefined {
    const g = this.goals[id];
    if (!g || (!ticks(patch) && this.needsConnection(id))) return;
    const before = Object.fromEntries(Object.keys(patch).map((k) => [k, g[k as keyof Editable]])) as Editable;
    if ('tags' in patch && !('title' in patch) && !g.recurring) before.title = g.title; // undo puts removed #tokens back
    if (g.recurring) {
      const { color, tags, assignee_id, assignee, done_date, private: marked, ...rest } = patch;
      const wide: Editable = { ...('color' in patch ? { color } : {}), ...('tags' in patch ? { tags } : {}), ...('assignee_id' in patch ? { assignee_id, assignee } : {}),
        ...('private' in patch ? { private: marked } : {}) };
      if (Object.keys(wide).length) this.seriesEdit(g, wide);
      if ('done_date' in patch) this.editOccurrence(g, { done_date }, 'this');
      if (Object.keys(rest).length) this.editOccurrence(g, rest, apply);
    } else {
      const byHand = 'done_date' in patch; // done or reopened by hand: never undone on its own again
      const local = { ...g, ...patch, ...this.retitled(g, patch), ...(byHand ? { done_auto: false } : {}), modified_at: new Date().toISOString() };
      const outboxed = ticks(patch) || this.t.unsynced?.(id);
      const queued = outboxed ? this.queued({ op: 'patch', id, body: wire(patch), label: labelOf(patch), title: g.title, local }) : undefined;
      const send = async () => {
        const server = await (queued ? queued() : this.t.patch(id, wire(patch)));
        if (byHand && g.parent_id) queueMicrotask(() => void this.refresh()); // the server may have completed or reopened the parent
        if ('private' in patch) queueMicrotask(() => void this.refresh()); // a mark: the server marked its subgoals too
        return server;
      };
      this.mutate(id, local, send, 'Couldn’t save the change', () => this.update(id, patch, false));
      if (byHand) this.settle(g.parent_id, patch.done_date ?? todayNow());
    }
    if (record) return this.record('Edit', () => this.update(id, before, false, apply));
  }

  /** Auto-done, mirrored locally so a parent ticks the moment its last open step does (and reopens when a
   *  step reopens), cascading up. The server applies the same rule; its copy lands with the next refresh. */
  private settle(parentId: string | null | undefined, today: string) {
    for (let id = parentId, n = 0; id && n <= MAX_DEPTH; n++) {
      const p = this.goals[id];
      if (!p || p.recurring) return;
      const kids = this.childrenOf(id, today);
      const share = (k: Goal) => (k.recurring && k.in_parent ? k.in_parent : { done: k.done_date ? 1 : 0, total: 1 });
      const done = kids.reduce((s, k) => s + share(k).done, 0);
      const total = kids.reduce((s, k) => s + share(k).total, 0);
      if (total && done === total && !p.done_date) {
        const latest = kids.map((k) => k.done_date).filter((d): d is string => !!d).sort().at(-1) ?? today;
        this.goals[id] = { ...p, done_date: latest, done_auto: true };
      } else if (done < total && p.done_date && p.done_auto) {
        this.goals[id] = { ...p, done_date: null, done_auto: false };
      } else return;
      this.touched.set(id, ++this.seq);
      id = p.parent_id;
    }
  }

  toggleDone(id: string, today: string) {
    const g = this.goals[id];
    if (g) this.update(id, { done_date: g.done_date ? null : today });
  }

  /** Mark goals #private (`on`) or unmark them. The server marks a goal with every subgoal below it, but unmarks
   *  only the goal itself, and refuses a subgoal whose parent is still #private: so unmarking goes parents first, each
   *  sent once the one above it has its answer. Undoing a mark unmarks just what it marked: the goals, and the subgoals
   *  below them that weren't #private before. Undoing an unmark marks the goals again: everything below them was #private.
   *  staff-engineer: "below" is what the store holds, every goal's subtree as the board loads it (include=subtree). */
  markPrivate(ids: string[], on: boolean, record = true): UndoEntry | undefined {
    const goals = ids.map((id) => this.goals[id]).filter((g): g is Goal => !!g && g.private !== on);
    if (!goals.length || goals.some((g) => this.needsConnection(g.id))) return;
    if (!on) {
      void this.unmark(goals);
      return record ? this.record('Edit', () => this.markPrivate(goals.map((g) => g.id), true, false)) : undefined;
    }
    const below = (id: string): Goal[] => Object.values(this.goals).filter((g) => g.parent_id === id).flatMap((g) => [g, ...below(g.id)]);
    const marked = [...new Map([...goals, ...goals.flatMap((g) => below(g.id))].filter((g) => !g.private).map((g) => [g.series_id ?? g.id, g])).values()];
    for (const g of goals) this.update(g.id, { private: true }, false);
    return record ? this.record('Edit', () => void this.unmark(marked)) : undefined;
  }

  /** Unmark these goals one at a time, parents first (markPrivate). */
  private async unmark(goals: Goal[]) {
    for (const g of [...goals].sort((a, b) => this.ancestors(a).length - this.ancestors(b).length)) {
      if (!this.goals[g.id]) continue;
      this.update(g.id, { private: false }, false);
      await this.chains.get(g.id);
    }
  }

  setTags(ids: string[], change: (tags: string[]) => string[]): UndoEntry | undefined {
    if (ids.some((id) => this.needsConnection(id))) return;
    const entries = ids.map((id) => this.goals[id] && this.update(id, { tags: change(this.goals[id].tags) }, true)).filter(Boolean);
    this.undoStack.splice(this.undoStack.length - entries.length, entries.length);
    return entries.length ? this.record('Edit', () => entries.forEach((e) => e!.run())) : undefined;
  }

  remove(id: string, record = true, apply: Apply = 'this'): UndoEntry | undefined {
    const g = this.goals[id];
    if (!g || this.needsConnection(id)) return;
    this.appended.delete(id);
    const snapshot = { ...g };
    if (g.recurring && apply === 'following') {
      const later = this.occurrencesOf(g.series_id!).filter((o) => o.occurrence_date! >= g.occurrence_date!);
      this.seriesOp(g.series_id!, later.map((o) => o.id), () => later.forEach((o) => delete this.goals[o.id]),
        () => this.t.remove(id, 'following'), `Couldn’t end “${g.title}”`, () => this.remove(id, false, apply));
      if (record) return this.record('Delete', () => this.seriesOp(g.series_id!, [], () => {}, () => this.t.restore(id), 'Couldn’t restore the series', () => {}));
      return;
    }
    const gone = g.recurring ? { ...g, skipped: true } : null; // a skipped occurrence stays known, hidden
    // Like the server: children lose their parent, and checklist children take its slot so they stay visible.
    const kids = Object.values(this.goals).filter((k) => k.parent_id === id);
    const [horizon, start] = this.effectiveSlot(g);
    for (const k of kids) {
      const slot = k.horizon ? {} : { horizon, period_start: start, period_end: start ? periodEnd(horizon, start) : null, sort_period: sortKeyAt(this.inSlot(horizon, start), {}) };
      this.goals[k.id] = { ...k, parent_id: null, parent: null, ...slot };
      this.touched.set(k.id, ++this.seq);
    }
    const queued = this.t.unsynced?.(id) ? this.queued({ op: 'remove', id, label: 'Delete', title: g.title, local: null }) : undefined;
    const send = async () => {
      await (queued ? queued() : this.t.remove(id));
      if (kids.length) queueMicrotask(() => void this.refresh());
      return gone;
    };
    this.mutate(id, gone, send, `Couldn’t delete “${g.title}”`, () => this.remove(id, false));
    this.settle(g.parent_id, todayNow());
    if (record) return this.record('Delete', () => this.restore(snapshot));
  }

  /** Delete a goal with everything below it (undoing "plan again"): steps first, so nothing is orphaned. */
  removeTree(id: string, today: string) {
    for (const k of this.childrenOf(id, today)) this.removeTree(k.id, today);
    this.remove(id, false);
  }

  restore(snapshot: Goal) {
    if (this.needsConnection(snapshot.id)) return;
    const local = { ...snapshot, skipped: false };
    const queued = this.t.unsynced?.(snapshot.id) ? this.queued({ op: 'restore', id: snapshot.id, label: 'Restore', title: snapshot.title, local }) : undefined;
    const send = async () => {
      const server = await (queued ? queued() : this.t.restore(snapshot.id));
      queueMicrotask(() => void this.refresh()); // it may re-adopt children, or bring a series back
      return server;
    };
    this.mutate(snapshot.id, local, send, `Couldn’t restore “${snapshot.title}”`, () => this.restore(snapshot));
    this.settle(snapshot.parent_id, todayNow());
  }

  /** Move to (horizon, period) placed after/before an anchor, or at the end; with opts.parentId under a
   *  parent (anchors are then its children; horizon null makes a checklist item). An occurrence moved to
   *  another horizon leaves its series as a goal of its own. */
  move(id: string, horizon: Horizon | null, periodStart: string | null, anchor: Anchor = {}, record = true, opts: MoveOpts = {}): UndoEntry | undefined {
    const g = this.goals[id];
    if (!g || this.needsConnection(id)) return;
    if (g.recurring && horizon !== g.horizon) return this.detach(g, horizon, periodStart, anchor, record);
    if (g.recurring && opts.apply === 'following' && periodStart !== g.period_start) return this.moveSeries(g, periodStart!, record);
    this.appended.delete(id); // placed by hand: its move says where
    const back = this.placeOf(g, opts.parentId !== undefined);
    const inParent = opts.parentId !== undefined && opts.parentId !== null;
    const parentId = opts.parentId === undefined ? g.parent_id : opts.parentId;
    const slotSiblings = horizon ? this.inSlot(horizon, periodStart).filter((s) => s.id !== id) : [];
    const kids = inParent ? Object.values(this.goals).filter((s) => s.parent_id === parentId && s.id !== id).sort(byParentSort) : [];
    // Mirror the server: an anchor that isn't among the siblings (moved or deleted since) means "end".
    const pool = inParent ? kids : slotSiblings;
    const ref = [anchor.after_id, anchor.before_id].find((a) => a && pool.some((s) => s.id === a));
    const placement: Anchor = ref ? anchor : {};
    const slotChanged = horizon !== g.horizon || periodStart !== g.period_start;
    const local: Goal = {
      ...g, horizon, period_start: periodStart, parent_id: parentId,
      period_end: periodStart && horizon ? periodEnd(horizon, periodStart) : null,
      sort_period: horizon && (!inParent || slotChanged) ? sortKeyAt(slotSiblings, inParent ? {} : placement) : g.sort_period,
      sort_parent: inParent ? sortKeyAt(kids, placement, 'sort_parent') : g.sort_parent,
      start_time: horizon === 'day' ? g.start_time : null,
      end_time: horizon === 'day' ? g.end_time : null,
    };
    // Captured now, not at send time: waiting on the anchor's queue as it is *later* could deadlock
    // two moves anchored on each other's unconfirmed creates.
    // The new parent's too: a move under a goal whose capture hasn't landed must not reach the server before it.
    const deps = [ref, inParent ? parentId : null].map((d) => d && this.chains.get(d));
    const body: MoveBody = { horizon, date: periodStart, ...placement, ...(opts.parentId !== undefined ? { parent_id: opts.parentId } : {}) };
    const queued = this.t.unsynced?.(id) ? this.queued({ op: 'move', id, body, label: 'Move', title: g.title, local }) : undefined;
    const send = async () => {
      await Promise.allSettled(deps);
      const server = (await (queued ? queued() : this.t.move(id, body)))!;
      if (server.sort_period !== local.sort_period || server.sort_parent !== local.sort_parent) queueMicrotask(() => void this.refresh()); // renormalised
      return server;
    };
    this.mutate(id, local, send, `Couldn’t move “${g.title}”`, () => this.move(id, horizon, periodStart, placement, false, opts));
    if (parentId !== g.parent_id) { // left one parent, joined another: either may complete or reopen
      this.settle(g.parent_id, todayNow());
      this.settle(parentId, todayNow());
    }
    if (!record) return;
    const times = g.start_time && horizon !== 'day' ? { start_time: g.start_time, end_time: g.end_time } : null;
    return this.record('Move', () => {
      this.move(id, back.horizon, back.period_start, back.anchor, false, back.opts);
      if (times) this.update(id, times, false); // leaving the day horizon cleared them
    });
  }

  /** Alt+↑/↓: swap with the neighbour among `siblings` (a column's top level, or a parent's children). */
  reorder(id: string, delta: -1 | 1, siblings: Goal[], parentId: string | null) {
    const g = this.goals[id];
    const i = siblings.findIndex((s) => s.id === id);
    const target = siblings[i + delta];
    if (!g || !target) return;
    const anchor = delta < 0 ? { before_id: target.id } : { after_id: target.id };
    return this.move(id, g.horizon, g.period_start, anchor, true, parentId ? { parentId } : {});
  }

  /** Repeat rule: on a plain goal it becomes a series; on an occurrence the rule applies from it onward
   *  (null ends the series with it). The reply may carry a new id (a goal made recurring): `onNewId` hears
   *  it before the old id goes, so whatever shows the goal can follow. The series' other occurrences
   *  arrive with the refresh that follows. Not undoable. */
  async setRecur(id: string, recur: Recur | null, onNewId?: (id: string) => void): Promise<Goal | undefined> {
    const g = this.goals[id];
    if (!g || this.needsConnection(id, true)) return;
    const key = g.series_id ?? id;
    let result: Goal | undefined;
    await this.seriesOp(key, [id], () => {}, async () => {
      const reply = (result = await this.t.patch(id, { recur }));
      this.confirmed.set(reply.id, reply);
      this.goals[reply.id] = reply;
      this.complete.add(reply.id);
      if (reply.id !== id) {
        onNewId?.(reply.id);
        delete this.goals[id];
        this.confirmed.set(id, null);
      }
    }, 'Couldn’t change how it repeats', () => void this.setRecur(id, recur, onNewId));
    return result;
  }

  /** Plan a goal again: the server makes a fresh copy of it and its steps, all unticked, in the
   *  period. Not optimistic: the copy's subtree gets new ids there. Its column loads it with the next refresh. */
  async planAgain(id: string, horizon: Horizon, periodStart: string | null): Promise<Goal | undefined> {
    const g = this.goals[id];
    if (!g || this.needsConnection(id, true)) return;
    const newId = ulid();
    try {
      const copy = await this.t.planAgain(id, { horizon, date: periodStart, id: newId });
      this.confirmed.set(copy.id, copy);
      this.goals[copy.id] = copy;
      void this.refresh();
      return copy;
    } catch (err) {
      this.fail(`Couldn’t plan “${g.title}” again`, err, () => void this.planAgain(id, horizon, periodStart));
    }
  }

  /** Undo the latest action, or a specific one (a toast's Undo refers to its own action). */
  undo(entry?: UndoEntry): string | undefined {
    const i = entry ? this.undoStack.lastIndexOf(entry) : this.undoStack.length - 1;
    if (i < 0) return;
    const [taken] = this.undoStack.splice(i, 1);
    this.undoDepth = this.undoStack.length;
    taken.run();
    return taken.label;
  }

  /** Wait until nothing is queued for one goal any more: its saves landed, or failed and its stored value is the
   *  server's again. */
  async saved(id: string) {
    while (this.isPending(id) && this.chains.has(id)) await this.chains.get(id);
  }

  /** Wait until every queued request has settled (tests, and before navigation away). */
  async idle() {
    while ([...this.pending.values()].some((n) => n > 0)) await Promise.allSettled([...this.chains.values()]);
  }

  // --- occurrences -----------------------------------------------------------------------------

  occurrencesOf(seriesId: string): Goal[] {
    return Object.values(this.goals).filter((g) => g.series_id === seriesId);
  }

  private editOccurrence(g: Goal, patch: Editable, apply: Apply) {
    const local = (o: Goal) => ({ ...o, ...patch, modified_at: new Date().toISOString() });
    if (apply === 'this') {
      if ('done_date' in patch && g.in_parent && g.parent && g.period_start! >= (g.parent.period_start ?? '') && g.period_start! <= (g.parent.period_end ?? '9999')) {
        const delta = (patch.done_date ? 1 : 0) - (g.done_date ? 1 : 0);
        for (const o of this.occurrencesOf(g.series_id!)) if (o.in_parent) this.goals[o.id] = { ...o, in_parent: { ...o.in_parent, done: o.in_parent.done + delta } };
      }
      const after = local(this.goals[g.id]);
      const queued = ticks(patch) ? this.queued({ op: 'patch', id: g.id, body: { ...patch, apply }, label: labelOf(patch), title: g.title, local: after }) : undefined;
      const send = () => (queued ? queued() : this.t.patch(g.id, { ...patch, apply }));
      return this.mutate(g.id, after, send, 'Couldn’t save the change', () => this.editOccurrence(g, patch, apply));
    }
    const later = this.occurrencesOf(g.series_id!).filter((o) => o.occurrence_date! >= g.occurrence_date!);
    this.seriesOp(g.series_id!, later.map((o) => o.id), () => later.forEach((o) => (this.goals[o.id] = local(o))),
      () => this.t.patch(g.id, { ...patch, apply }), 'Couldn’t save the change', () => this.editOccurrence(g, patch, apply));
  }

  private seriesEdit(g: Goal, patch: Editable) {
    const all = this.occurrencesOf(g.series_id!);
    this.seriesOp(g.series_id!, all.map((o) => o.id), () => all.forEach((o) => (this.goals[o.id] = { ...o, ...patch, ...this.retitled(o, patch) })),
      () => this.t.patch(g.id, wire(patch)), 'Couldn’t save the change', () => this.seriesEdit(g, patch));
  }

  private detach(g: Goal, horizon: Horizon | null, periodStart: string | null, anchor: Anchor, record: boolean) {
    const newId = ulid();
    const goal: Goal = {
      ...g, id: newId, horizon, period_start: periodStart, period_end: periodStart && horizon ? periodEnd(horizon, periodStart) : null,
      recurring: false, series_id: null, occurrence_date: null, recur: null, skipped: false, in_parent: null,
      start_time: horizon === 'day' ? g.start_time : null, end_time: horizon === 'day' ? g.end_time : null,
      sort_period: horizon ? sortKeyAt(this.inSlot(horizon, periodStart), anchor) : 0,
    };
    this.complete.add(newId);
    this.goals[g.id] = { ...g, skipped: true };
    this.touched.set(g.id, ++this.seq);
    this.confirmed.set(g.id, { ...g, skipped: true });
    const body: MoveBody = { horizon, date: periodStart, new_id: newId, ...anchor };
    void this.mutate(newId, goal, () => this.t.move(g.id, body), `Couldn’t move “${g.title}”`, () => this.detach(g, horizon, periodStart, anchor, false))
      .then(() => {
        if (this.confirmed.has(newId)) return;
        this.goals[g.id] = g; // it never left the series
        this.confirmed.set(g.id, g);
      });
    toast(`Moved this one out of the series “${g.title}”`);
    if (record) return this.record('Move', () => { this.remove(newId, false); this.restore(g); });
  }

  private moveSeries(g: Goal, periodStart: string, record: boolean) {
    let moved: Goal | undefined;
    this.seriesOp(g.series_id!, [g.id], () => (this.goals[g.id] = { ...g, period_start: periodStart, period_end: periodEnd(g.horizon!, periodStart) }),
      async () => (moved = await this.t.move(g.id, { horizon: g.horizon, date: periodStart, apply: 'following' })),
      `Couldn’t move “${g.title}”`, () => this.moveSeries(g, periodStart, false));
    if (record) return this.record('Move', () => moved && this.moveSeries(moved, g.occurrence_date!, false));
  }

  // --- internals -------------------------------------------------------------------------------

  /** A create landed: the server put the goal last in its slot, among goals the store may not have loaded yet, so its
   *  key can be higher than the guess. The server's place holds from now on, though edits queued behind the create
   *  keep the local copy for a while; the goals typed after it and not saved yet stay after it. Otherwise a column
   *  mixing saved keys and guesses reorders under the selection, and k + Delete removes the wrong goal. */
  private landed(id: string, saved: Goal) {
    if (!this.appended.delete(id)) return; // moved meanwhile: the move places it
    const g = this.goals[id];
    if (g && g.horizon === saved.horizon && g.period_start === saved.period_start) this.goals[id] = { ...g, sort_period: saved.sort_period };
    this.keepLast(saved.horizon, saved.period_start);
  }

  /** Goals whose create hasn't landed go after the slot's other goals, in the order they were typed, as the server
   *  will put them. */
  private keepLast(h: Horizon | null, start: string | null) {
    if (!h) return;
    const slot = Object.values(this.goals).filter((g) => g.horizon === h && g.period_start === start).sort(bySort);
    let key = slot.filter((g) => !this.appended.has(g.id)).at(-1)?.sort_period ?? 0;
    for (const g of slot.filter((x) => this.appended.has(x.id))) {
      key += STEP;
      if (g.sort_period !== key) this.goals[g.id] = { ...g, sort_period: key };
    }
  }

  /** A checklist item has no slot of its own: it lives in its nearest dated ancestor's. */
  effectiveSlot(g: Goal): [Horizon, string | null] {
    const dated = [g, ...this.ancestors(g)].find((a) => a.horizon);
    return dated ? [dated.horizon!, dated.period_start] : ['life', null];
  }

  /** Local title and tags after an edit, mirroring the server: the title is the source of #tags. */
  private retitled(g: Goal, patch: Editable): Partial<Goal> {
    if (patch.tags) {
      const { title } = retag(patch.title ?? g.title, patch.tags);
      const keys = new Set(patch.tags.map(tagKey));
      return { title, tags: [...patch.tags, ...parseTags(title).filter((t) => !keys.has(tagKey(t)))] };
    }
    if (patch.title === undefined) return {};
    const named = new Set(parseTags(g.title).map(tagKey));
    const explicit = g.tags.filter((t) => !named.has(tagKey(t)));
    const fresh = parseTags(patch.title);
    const keys = new Set(fresh.map(tagKey));
    return { tags: [...explicit.filter((t) => !keys.has(tagKey(t))), ...fresh] };
  }

  /** Where a goal is, to move it back: its slot, and its neighbour among its parent's children or in its period. */
  private placeOf(g: Goal, viaParent: boolean): { horizon: Horizon | null; period_start: string | null; anchor: Anchor; opts: MoveOpts } {
    const list = viaParent && g.parent_id
      ? Object.values(this.goals).filter((s) => s.parent_id === g.parent_id).sort(byParentSort)
      : g.horizon ? this.inSlot(g.horizon, g.period_start) : [];
    const i = list.findIndex((s) => s.id === g.id);
    const anchor = i > 0 ? { after_id: list[i - 1].id } : list[i + 1] ? { before_id: list[i + 1].id } : {};
    return { horizon: g.horizon, period_start: g.period_start, anchor, opts: viaParent ? { parentId: g.parent_id } : {} };
  }

  private record(label: string, run: () => void): UndoEntry {
    const entry = { label, run };
    this.undoStack.push(entry);
    if (this.undoStack.length > UNDO_LIMIT) this.undoStack.shift();
    this.undoDepth = this.undoStack.length;
    return entry;
  }

  private mutate(id: string, local: Goal | null, send: () => Promise<Goal | null>, failure: string, retry: () => void) {
    if (local) this.goals[id] = local;
    else delete this.goals[id];
    this.touched.set(id, ++this.seq);
    this.pending.set(id, (this.pending.get(id) ?? 0) + 1);
    const series = local?.series_id ?? this.confirmed.get(id)?.series_id;
    const before = Promise.allSettled([this.chains.get(id), series && this.chains.get(series)]);
    const settle = () => {
      this.touched.set(id, ++this.seq);
      const left = (this.pending.get(id) ?? 1) - 1;
      if (left > 0) {
        this.pending.set(id, left);
        return false;
      }
      this.pending.delete(id);
      this.chains.delete(id);
      return true;
    };
    const run = before.then(send).then(
      (server) => {
        this.confirmed.set(id, server);
        if (settle()) this.show(id, server);
      },
      (err: unknown) => {
        settle();
        this.show(id, this.confirmed.get(id) ?? null);
        this.fail(failure, err, retry);
      },
    );
    this.chains.set(id, run);
    return run;
  }

  /** A change to a whole series (or its later part): applied locally to the occurrences in `ids`, sent after
   *  every request queued for the series or those occurrences, then the visible windows are reloaded,
   *  since the server may have added or removed occurrences. A failure reloads too. */
  private seriesOp(key: string, ids: string[], apply: () => void, send: () => Promise<unknown>, failure: string, retry: () => void) {
    apply();
    for (const id of ids) this.touched.set(id, ++this.seq);
    for (const id of [key, ...ids]) this.pending.set(id, (this.pending.get(id) ?? 0) + 1);
    const before = Promise.allSettled([key, ...ids].map((id) => this.chains.get(id)));
    const settle = () => {
      for (const id of [key, ...ids]) {
        this.touched.set(id, ++this.seq);
        const left = (this.pending.get(id) ?? 1) - 1;
        if (left > 0) {
          this.pending.set(id, left);
        } else {
          this.pending.delete(id);
          this.chains.delete(id);
        }
      }
    };
    const run = before.then(send).then(
      async () => { settle(); await this.refresh(); },
      async (err: unknown) => { settle(); this.fail(failure, err, retry); await this.refresh(); },
    );
    for (const id of [key, ...ids]) this.chains.set(id, run);
    return run;
  }

  /** Through the outbox, when the transport has one: kept now, and a send that waits for the server's answer. Sent
   *  after the store's earlier requests for the goal and its series, as mutate orders its own (a restore, then a tick). */
  private queued(w: Queued): (() => Promise<Goal | null>) | undefined {
    if (!this.t.queue) return;
    const series = w.local?.series_id ?? this.confirmed.get(w.id)?.series_id;
    const sent = this.t.queue(w, Promise.allSettled([this.chains.get(w.id), series && this.chains.get(series)]));
    return () => arrived(sent, w.local, this);
  }

  /** Offline, a write that needs the server: refused, saying so. `always`: even on a goal whose capture hasn't
   *  reached the server (making it repeat, planning it again). */
  needsConnection(id: string, always = false): boolean {
    if (connection.online || (!always && this.t.unsynced?.(id))) return false;
    this.notify('Needs a connection', null);
    return true;
  }

  private fail(failure: string, err: unknown, retry: () => void) {
    if (err instanceof Unsynced) return; // "Couldn't sync" lists it, with what the server said
    this.notify(err instanceof HttpError && err.status !== 0 ? `${failure}: ${err.message}` : `${failure} (offline)`, retry);
  }

  private show(id: string, g: Goal | null) {
    if (g) this.goals[id] = g;
    else delete this.goals[id];
  }
}

/** Client-side mirror of the server's placement, so the row lands in its final spot before the reply. */
export function sortKeyAt(siblings: Goal[], anchor: Anchor, key: 'sort_period' | 'sort_parent' = 'sort_period'): number {
  const ids = siblings.map((s) => s.id);
  let i = siblings.length;
  if (anchor.after_id && ids.includes(anchor.after_id)) i = ids.indexOf(anchor.after_id) + 1;
  else if (anchor.before_id && ids.includes(anchor.before_id)) i = ids.indexOf(anchor.before_id);
  const lo = siblings[i - 1]?.[key];
  const hi = siblings[i]?.[key];
  if (lo === undefined && hi === undefined) return STEP;
  if (lo === undefined) return hi! - STEP;
  if (hi === undefined) return lo + STEP;
  return (lo + hi) / 2;
}

/** A tick or an untick: done_date alone, which goes through the outbox on any goal. */
const ticks = (patch: Editable) => Object.keys(patch).length === 1 && 'done_date' in patch;
const labelOf = (patch: Editable) => (ticks(patch) ? (patch.done_date ? 'Tick' : 'Untick') : 'Edit');

/** The server's copy once the outbox has sent the write; `local` when another tab or the service worker sent it, with a
 *  read of the board to bring the server's. */
async function arrived(sent: Promise<unknown>, local: Goal | null, store: GoalStore): Promise<Goal | null> {
  const reply = await sent;
  if (reply !== ELSEWHERE) return (reply as Goal | undefined) ?? local; // a delete's answer is empty
  queueMicrotask(() => void store.refresh());
  return local;
}

/** Today in the server's timezone, read from the clock at each call (not board.now, which ticks once a minute). */
const todayNow = () => todayIn(board.tz);

function defaultNotify(message: string, retry: (() => void) | null) {
  toast(message, { tone: 'error', ...(retry ? { action: { label: 'Retry', run: retry } } : {}) });
}

export const store = new GoalStore();
