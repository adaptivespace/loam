import { addDays, parse, periodEnd, periodStart, type Horizon } from './periods';

const d = (iso: string, opts: Intl.DateTimeFormatOptions) =>
  new Intl.DateTimeFormat('en-GB', { timeZone: 'UTC', ...opts }).format(parse(iso));

export function isoWeek(iso: string): number {
  const t = new Date(parse(iso));
  t.setUTCDate(t.getUTCDate() + 3 - ((t.getUTCDay() + 6) % 7)); // Thursday decides the year
  const jan4 = Date.UTC(t.getUTCFullYear(), 0, 4);
  return 1 + Math.round(((t.getTime() - jan4) / 86_400_000 - 3 + ((new Date(jan4).getUTCDay() + 6) % 7)) / 7);
}

/** A file size as people read it: "512 B", "1.5 KB", "24 MB". */
export function fileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  let n = bytes / 1024;
  let unit = 'KB';
  for (const next of ['MB', 'GB']) {
    if (n < 1024) break;
    n /= 1024;
    unit = next;
  }
  return `${n < 10 ? n.toFixed(1) : Math.round(n)} ${unit}`;
}

/** Short, human period label: "Tue 20 Oct", "W43 · 19–25 Oct", "Oct 2026", "Q4 2026", "2026". */
export function periodLabel(h: Horizon, start: string | null): string {
  if (h === 'life' || !start) return 'Life';
  switch (h) {
    case 'day': return `${d(start, { weekday: 'short' })} ${d(start, { day: 'numeric', month: 'short' })}`;
    case 'week': {
      const end = periodEnd('week', start);
      const sameMonth = start.slice(5, 7) === end.slice(5, 7);
      const from = d(start, sameMonth ? { day: 'numeric' } : { day: 'numeric', month: 'short' });
      return `W${isoWeek(start)} · ${from}–${d(end, { day: 'numeric', month: 'short' })}`;
    }
    case 'month': return d(start, { month: 'short', year: 'numeric' });
    case 'quarter': return `Q${Math.floor(Number(start.slice(5, 7)) / 3) + 1} ${start.slice(0, 4)}`;
    case 'year': return start.slice(0, 4);
  }
}

/** The smallest label that places a period, for pills under a parent: "20 Oct", "W43", "Oct", "Q4", "2026". */
export function shortPeriod(h: Horizon, start: string | null): string {
  if (h === 'life' || !start) return 'Life';
  switch (h) {
    case 'day': return d(start, { day: 'numeric', month: 'short' });
    case 'week': return `W${isoWeek(start)}`;
    case 'month': return d(start, { month: 'short' });
    case 'quarter': return `Q${Math.floor(Number(start.slice(5, 7)) / 3) + 1}`;
    case 'year': return start.slice(0, 4);
  }
}

/** Column header: a title and the muted line under it (the same two lines in every column).
 *  Day: Today · 20 October (relative words only for yesterday, today, tomorrow). Week: Week 43 · 19–25 Oct,
 *  26 Oct–1 Nov across a month, 4–10 Jan 2027 in another year. Month: October · 2027 (the year only when it
 *  isn't this one), Quarter: Q4 · 2027, Year: 2026 · (empty), Life: Life · Someday. FocusHeader uses it too. */
export function columnTitle(h: Horizon, start: string | null, today: string): { title: string; sub: string } {
  if (h === 'life' || !start) return { title: 'Life', sub: 'Someday' };
  const year = start.slice(0, 4) === today.slice(0, 4) ? '' : start.slice(0, 4);
  switch (h) {
    case 'day': {
      const days = Math.round((parse(start) - parse(today)) / 86_400_000);
      const rel = ({ [-1]: 'Yesterday', 0: 'Today', 1: 'Tomorrow' } as Record<number, string>)[days];
      return { title: rel ?? d(start, { weekday: 'long' }), sub: d(start, { day: 'numeric', month: 'long', ...(year ? { year: 'numeric' } : {}) }) };
    }
    case 'week': return { title: `Week ${isoWeek(start)}`, sub: sevenDays(start, today) };
    case 'month': return { title: d(start, { month: 'long' }), sub: year };
    case 'quarter': return { title: `Q${Math.floor(Number(start.slice(5, 7)) / 3) + 1}`, sub: year };
    case 'year': return { title: start.slice(0, 4), sub: '' };
  }
}

/** Seven days from `start`: 19–25 Oct, 26 Oct–1 Nov, 4–10 Jan 2027 (the year only when it isn't this one). */
function sevenDays(start: string, today: string): string {
  const end = addDays(start, 6);
  const sameMonth = start.slice(5, 7) === end.slice(5, 7);
  const span = `${d(start, sameMonth ? { day: 'numeric' } : { day: 'numeric', month: 'short' })}–${d(end, { day: 'numeric', month: 'short' })}`;
  return start.slice(0, 4) === today.slice(0, 4) ? span : `${span} ${start.slice(0, 4)}`;
}

/** Week focus's heading: its seven days from `start`. From today: Next 7 days · 20–26 Oct; from a Monday,
 *  the ISO week as the Week column says it; otherwise the span, and the weekdays it runs: 22–28 Oct · Thu–Wed. */
export function focusWeekTitle(start: string, today: string): { title: string; sub: string } {
  if (start === today) return { title: 'Next 7 days', sub: sevenDays(start, today) };
  if (periodStart('week', start) === start) return columnTitle('week', start, today);
  return { title: sevenDays(start, today), sub: `${d(start, { weekday: 'short' })}–${d(addDays(start, 6), { weekday: 'short' })}` };
}

/** Calendar's meta line (docs/UI.md, Calendar), under its list's title: the week and the calendars. Day: its ISO week,
 *  "Week 48 · 23–29 Nov"; Week: the window's own title, "Next 7 days · 24–30 Nov" on today's; then "2 calendars" when
 *  any are connected, and how many of the goals shown are done, as the old header said it: "3/5 done", when there are any. */
export function calendarMeta(view: 'day' | 'week', start: string, today: string, calendars: number, done = 0, total = 0): string {
  const week = periodStart('week', start)!;
  const head = view === 'day' ? [`Week ${isoWeek(week)}`, sevenDays(week, today)] : Object.values(focusWeekTitle(start, today));
  return [...head, calendars ? `${calendars} ${calendars === 1 ? 'calendar' : 'calendars'}` : '', total ? `${done}/${total} done` : '']
    .filter(Boolean).join(' · ');
}

export const HORIZON_NAMES: Record<Horizon, string> = {
  day: 'Day', week: 'Week', month: 'Month', quarter: 'Quarter', year: 'Year', life: 'Life',
};

/** Split text into plain parts and http(s) links, so a URL in an event's description can be clicked. A link
 *  stops before whitespace, and trailing punctuation or a closing bracket stays with the text around it. */
export function linkify(text: string): { text: string; href?: string }[] {
  const out: { text: string; href?: string }[] = [];
  const re = /https?:\/\/[^\s<>"']+/g;
  let last = 0;
  for (const m of text.matchAll(re)) {
    let url = m[0];
    const unbalanced = (u: string) => u.split(')').length > u.split('(').length; // a ')' beyond the ones the URL opened
    while (/[.,;:!?\]}>]$/.test(url) || (url.endsWith(')') && unbalanced(url))) url = url.slice(0, -1);
    if (m.index > last) out.push({ text: text.slice(last, m.index) });
    out.push({ text: url, href: url });
    last = m.index + url.length;
  }
  if (last < text.length) out.push({ text: text.slice(last) });
  return out;
}

// The one date format (docs/UI.md rule 25): relative within a day ("5m ago", "in 2h"), "Tue 24 Nov" within the calendar
// year, "24 Nov 2025" outside it; times on loam's 24-hour clock. Never a raw ISO date.

// loam's time zone (LOAM_TIMEZONE), which every day it names is in: set once the session says it (session.svelte.ts),
// UTC until then. Held here, not passed through every ago() call, as it is one per instance and never per page.
let loamZone = 'UTC';
export const setLoamZone = (tz: string) => void (loamZone = tz);

/** The zone names to offer where you choose loam's (Settings → Appearance → Timezone, About you): the browser's, UTC first. None on
 *  an old browser: typed. The server decides which it knows. */
export const ZONES = ['UTC', ...(Intl.supportedValuesOf?.('timeZone') ?? []).filter((z) => z !== 'UTC')];

/** Today in loam's time zone ("YYYY-MM-DD"), for a day label said with no board at hand. */
export const loamToday = (now = Date.now(), tz = loamZone) => dateIn(new Date(now).toISOString(), tz);

/** A moment's day in loam's time zone ("YYYY-MM-DD"), not UTC's. */
export const loamDay = (isoTimestamp: string, tz = loamZone) => dateIn(isoTimestamp, tz);

/** A day ("YYYY-MM-DD") as the one format says it: "Tue 24 Nov" in `today`'s year, "24 Nov 2025" in another. */
export function dayLabel(day: string, today: string): string {
  return day.slice(0, 4) === today.slice(0, 4)
    ? `${d(day, { weekday: 'short' })} ${d(day, { day: 'numeric', month: 'short' })}`
    : d(day, { day: 'numeric', month: 'short', year: 'numeric' });
}

/** "just now", "5m ago" or "in 2h" within a day of `now`; past that, its day in loam's zone ("Tue 24 Nov", dayLabel). */
export function ago(isoTimestamp: string, now = Date.now(), tz = loamZone): string {
  const s = (now - Date.parse(isoTimestamp)) / 1000;
  const a = Math.abs(s);
  if (a < 60) return 'just now';
  if (a < 86400) {
    const n = a < 3600 ? `${Math.floor(a / 60)}m` : `${Math.floor(a / 3600)}h`;
    return s > 0 ? `${n} ago` : `in ${n}`;
  }
  return dayLabel(dateIn(isoTimestamp, tz), loamToday(now, tz));
}

/** When something runs next: "next in 2h" (or its day), "due now" once that time has passed and it hasn't run. */
export const nextRun = (isoTimestamp: string, now = Date.now()) => (Date.parse(isoTimestamp) - now >= 60_000 ? `next ${ago(isoTimestamp, now)}` : 'due now');

/** A moment never relative: its day and loam's clock, "Tue 24 Nov, 09:12", for a tooltip beside a relative one. */
export const exact = (isoTimestamp: string, tz = loamZone, now = Date.now()) =>
  `${dayLabel(dateIn(isoTimestamp, tz), loamToday(now, tz))}, ${timeIn(isoTimestamp, tz)}`;

/** A moment with its time: relative within a day, else its day in `tz` and the clock, "Tue 24 Nov, 09:12". */
export function stamp(isoTimestamp: string, tz: string, now = Date.now()): string {
  if (Math.abs(now - Date.parse(isoTimestamp)) < 86_400_000) return ago(isoTimestamp, now);
  return exact(isoTimestamp, tz, now);
}

// A time at the end of a capture title: "9:30", "7am", "7:30pm", "7h", "7h30", "at 7", "@7", then optionally "-10:15" for
// the end. A bare number ("Sprint 12") isn't one. Groups: "at "/"@", hour, ":MM", "h", minutes after h, am/pm, end hour,
// end minutes.
const TRAILING_TIME = /(?:^|\s+)(at\s+|@)?(\d{1,2})(?::(\d{2})|(h)(\d{2})?)?(?:\s*([ap]m))?(?:\s*[-–]\s*(\d{1,2}):(\d{2}))?\s*$/i;

/** "HH:MM" from an hour, minutes and am/pm as typed, or null when that isn't a time on the clock. */
function clock(h: string, mm = '00', half?: string): string | null {
  let hour = Number(h);
  if (half) {
    if (hour < 1 || hour > 12) return null;
    hour = (hour % 12) + (half.toLowerCase() === 'pm' ? 12 : 0);
  }
  return hour < 24 && Number(mm) < 60 ? `${String(hour).padStart(2, '0')}:${mm}` : null;
}

/** Parse a trailing time from a capture title (day horizon only): "Standup 9:30", "Call @9:30-10:15", "Gym 7am",
 *  "Gym 7h", "Gym at 7". A number on its own stays in the title. */
export function splitTime(title: string): { title: string; start_time: string | null; end_time: string | null } {
  const none = { title, start_time: null, end_time: null };
  const m = title.match(TRAILING_TIME);
  if (!m || !(m[1] || m[3] || m[4] || m[6])) return none; // only a number: "Sprint 12", "Buy 2"
  const start = clock(m[2], m[3] ?? m[5], m[6]);
  const end = m[7] ? clock(m[7], m[8]) : null;
  const rest = title.slice(0, m.index);
  if (!start || (m[7] && (!end || end <= start)) || !rest.trim()) return none;
  return { title: rest, start_time: start, end_time: end };
}

// Formatters are expensive to build and reused thousands of times when events are placed on days.
const formatters = new Map<string, Intl.DateTimeFormat>();
function formatter(tz: string): Intl.DateTimeFormat {
  let f = formatters.get(tz);
  if (!f) {
    f = new Intl.DateTimeFormat('en-US', { timeZone: tz, year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' });
    formatters.set(tz, f);
  }
  return f;
}

/** A row's time: "09:30–11:00", or just its start, or '' untimed (a goal's start_time and end_time, an event's). */
export const timeRange = (start: string | null, end: string | null) => (start ? (end ? `${start}–${end}` : start) : '');

/** Local date and time of a UTC timestamp in `tz`: { day: "YYYY-MM-DD", minutes since midnight }. */
export function localIn(iso: string, tz: string): { day: string; minutes: number } {
  const v: Record<string, string> = {};
  for (const p of formatter(tz).formatToParts(new Date(iso))) v[p.type] = p.value;
  return { day: `${v.year}-${v.month}-${v.day}`, minutes: Number(v.hour) * 60 + Number(v.minute) };
}

/** A wall time on a day in `tz` as a UTC timestamp: the inverse of localIn. A time in a spring-forward gap
 *  lands just after it, as calendar apps do. */
export function zoned(day: string, hhmm: string, tz: string): string {
  const want = Date.parse(`${day}T${hhmm}:00Z`);
  let t = want;
  for (let i = 0; i < 2; i++) {
    const l = localIn(new Date(t).toISOString(), tz);
    t += want - (Date.parse(`${l.day}T00:00:00Z`) + l.minutes * 60_000);
  }
  return new Date(t).toISOString();
}

/** "HH:MM" of a UTC timestamp in `tz`. */
export function timeIn(iso: string, tz: string): string {
  const m = localIn(iso, tz).minutes;
  return `${String(Math.floor(m / 60)).padStart(2, '0')}:${String(m % 60).padStart(2, '0')}`;
}

/** The local date ("YYYY-MM-DD") of a UTC timestamp in `tz`. */
export function dateIn(iso: string, tz: string): string {
  return localIn(iso, tz).day;
}

/** "1h 30m", "45m" or "2 days" for a span. */
export function duration(minutes: number): string {
  if (minutes >= 24 * 60) return `${Math.round(minutes / (24 * 60))} day${minutes >= 48 * 60 ? 's' : ''}`;
  const h = Math.floor(minutes / 60), m = minutes % 60;
  return h ? (m ? `${h}h ${m}m` : `${h}h`) : `${m}m`;
}

// Notes and images, in words, and the verb that goes with them: "1 note is", "2 notes and 1 image are" (Import notes, #96).
const counted = (n: number, one: string) => `${n.toLocaleString('en-GB')} ${one}${n === 1 ? '' : 's'}`;
export function notesAndImages(notes: number, images: number): { what: string; verb: 'is' | 'are' } {
  return { what: [notes && counted(notes, 'note'), images && counted(images, 'image')].filter(Boolean).join(' and '), verb: notes + images === 1 ? 'is' : 'are' };
}
