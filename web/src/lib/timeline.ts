// Day-grid geometry: minutes ↔ "HH:MM", snapping, and side-by-side lanes for overlapping blocks.

export const SNAP = 15;
export const DEFAULT_MINUTES = 30;

export const toMinutes = (hhmm: string) => Number(hhmm.slice(0, 2)) * 60 + Number(hhmm.slice(3, 5));
export const toHHMM = (m: number) => `${String(Math.floor(m / 60)).padStart(2, '0')}:${String(m % 60).padStart(2, '0')}`;
export const snap = (m: number) => Math.min(24 * 60 - SNAP, Math.max(0, Math.round(m / SNAP) * SNAP));

export type Span = { id: string; start: number; end: number };

/** Assign each span a lane; spans in one overlapping cluster share the cluster's lane count. */
export function layoutLanes(spans: Span[]): Map<string, { lane: number; lanes: number }> {
  const sorted = [...spans].sort((a, b) => a.start - b.start || b.end - a.end);
  const out = new Map<string, { lane: number; lanes: number }>();
  let cluster: Span[] = [];
  let laneEnds: number[] = [];
  let clusterEnd = -1;
  const close = () => cluster.forEach((s) => (out.get(s.id)!.lanes = laneEnds.length));
  for (const s of sorted) {
    if (s.start >= clusterEnd) {
      close();
      cluster = [];
      laneEnds = [];
    }
    let lane = laneEnds.findIndex((end) => end <= s.start);
    if (lane < 0) lane = laneEnds.push(0) - 1;
    laneEnds[lane] = s.end;
    cluster.push(s);
    out.set(s.id, { lane, lanes: 1 });
    clusterEnd = Math.max(clusterEnd, s.end);
  }
  close();
  return out;
}
