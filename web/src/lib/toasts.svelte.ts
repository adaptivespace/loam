export type Toast = { id: number; message: string; tone: 'info' | 'error'; action?: { label: string; run: () => void }; ms?: number; onclose?: () => void };

let next = 1;
export const toasts = $state<Toast[]>([]);
const timers = new Map<number, ReturnType<typeof setTimeout>>();
type Hold = 'pointer' | 'focus';
const holds = new Map<number, Set<Hold>>();

const lasts = (t: Toast) => t.ms ?? (t.tone === 'error' ? 9000 : 5000);

/** Shows a toast; its id, to dismiss it sooner. `ms`: how long it stays, when it's not the usual (a delete's 10 s Undo); `onclose`: run once it's gone, however (its time up,
 *  dismissed, its action taken, pushed out by a newer one). */
export function toast(message: string, opts: { tone?: Toast['tone']; action?: Toast['action']; ms?: number; onclose?: () => void } = {}): number {
  const t: Toast = { id: next++, message, tone: opts.tone ?? 'info', action: opts.action, ms: opts.ms, onclose: opts.onclose };
  toasts.push(t);
  if (toasts.length > 3) dismiss(toasts[0].id);
  run(t.id);
  return t.id;
}

export function dismiss(id: number) {
  clearTimeout(timers.get(id));
  timers.delete(id);
  holds.delete(id);
  const i = toasts.findIndex((t) => t.id === id);
  if (i < 0) return;
  const [gone] = toasts.splice(i, 1);
  gone.onclose?.();
}

function run(id: number) {
  const t = toasts.find((x) => x.id === id);
  if (t && !timers.has(id)) timers.set(id, setTimeout(() => dismiss(id), lasts(t)));
}

/** A toast holds while a mouse or a pen is over it, or it has the focus (WCAG 2.2.1), so Undo can be reached; let go,
 *  it runs its whole time again. A finger doesn't hold it: a phone's :hover sticks to what was last tapped, and the
 *  toast would stay. */
function hold(id: number, by: Hold, on: boolean) {
  if (!toasts.some((t) => t.id === id)) return; // gone already: nothing to hold
  const h = holds.get(id) ?? new Set<Hold>();
  if (on) h.add(by);
  else h.delete(by);
  holds.set(id, h);
  if (!h.size) return run(id);
  clearTimeout(timers.get(id));
  timers.delete(id);
}

export function hover(id: number, pointerType: string, on: boolean) {
  if (pointerType === 'mouse' || pointerType === 'pen') hold(id, 'pointer', on);
}

export function focus(id: number, on: boolean) {
  hold(id, 'focus', on);
}
