import { describe, expect, it } from 'vitest';
import { type Briefing, type BriefingConfig, type BriefingTask, type ConfigAnswer, type ConfigSection, type Delivery, type TemplateSummary, type Trial, type Writer, addStarter,
  addTag, changedSince, clash, dayShort, daysProblem, daysSaved, freeDays, isFirst, sectionName, trialBody, dayTitle, delivery, insertName, lacking, mentions, move, newKey, problems, reading, reads, removeName, statusWord, unsent, archive, addOlder, addNewest, sourceCount, strong, taskChange, usedBy, withAddress } from './briefings';

const TZ = 'Europe/Berlin';
const b = (more: Partial<Briefing>): Briefing => ({
  id: 1, date: '2026-10-21', created_at: '2026-10-21T05:02:00.000Z', agent_id: 3, agent: 'Assistant', run_id: 9,
  status: 'sent', at: '2026-10-21T05:02:00.000Z', reason: null, config_version: 2, template_id: 1, template: 'Daily briefing', ...more,
});

describe('briefings', () => {
  it('names the day', () => {
    expect(dayTitle(b({}))).toBe('Wednesday, 21 October 2026');
    expect(dayShort(b({}), '2026-11-24')).toBe('Wed 21 Oct');
    expect(dayShort(b({}), '2027-01-04')).toBe('21 Oct 2026');
  });

  it('says what became of it in the title row in a word, unless it went out or you discarded it', () => {
    expect(statusWord(b({}), TZ)).toBe('Sent 07:02');
    expect(statusWord(b({ status: 'discarded' }), TZ)).toBe('Discarded in your Inbox 07:02');
    expect(statusWord(b({ status: 'held' }), TZ)).toBe('Held');
    expect(statusWord(b({ status: 'failed', reason: 'x' }), TZ)).toBe('Not sent');
    const all: Delivery[] = ['sending', 'sent', 'held', 'discarded', 'failed', 'unknown'];
    expect(all.filter((status) => unsent(b({ status })))).toEqual(['sending', 'held', 'failed', 'unknown']); // each with a notice
  });

  it('finds a briefing’s place in the archive, newest first, loading older ones a step early', () => {
    const list = [b({ id: 30 }), b({ id: 20 }), b({ id: 10 })];
    expect(archive(list, true, 30)).toEqual({ at: 1, older: list[1], newer: null, more: false });
    expect(archive(list, true, 20)).toEqual({ at: 2, older: list[2], newer: list[0], more: false });
    expect(archive(list, true, 10)).toEqual({ at: 3, older: null, newer: list[1], more: false }); // the oldest: no ‹
    expect(archive(list, false, 10)).toMatchObject({ at: 3, older: null, more: true }); // older ones not loaded yet
    expect(archive(list, false, 20)).toMatchObject({ at: 2, more: true }); // a step early: ‹ stays under the focus
    expect(archive(list, false, 30)).toMatchObject({ more: false });
    expect(archive(list, true, 99)).toEqual({ at: null, older: null, newer: null, more: false });
  });

  it('adds pages by the rows received: a page that adds nothing ends the archive', () => {
    const list = [b({ id: 30 }), b({ id: 20 })];
    const again = addOlder(list, [b({ id: 20 })], 2); // one kept meanwhile shifted the page: nothing new, and short
    expect(again).toEqual({ list, end: true });
    expect(archive(again.list, again.end, 20).more).toBe(false); // no endless requests
    expect(addOlder(list, [b({ id: 10 }), b({ id: 5 })], 2)).toMatchObject({ end: false });
    expect(addOlder(list, [], 2)).toEqual({ list, end: true });
  });

  it('takes the newest page in the server’s order: a re-run for an earlier day goes among the others', () => {
    const list = [b({ id: 30, date: '2026-10-22' }), b({ id: 20, date: '2026-10-21' }), b({ id: 10, date: '2026-10-20' })];
    const rerun = b({ id: 31, date: '2026-10-21' }); // kept after 30, for the day before: before 20 (date DESC, id DESC)
    const got = addNewest(list, [list[0], rerun, list[1]]);
    expect(got.added).toBe(1);
    expect(got.list.map((x) => x.id)).toEqual([30, 31, 20, 10]);
  });

  it('puts briefings kept since in front, and refreshes the rest', () => {
    const list = [b({ id: 30, status: 'held' }), b({ id: 20 })];
    const got = addNewest(list, [b({ id: 40 }), b({ id: 30, status: 'sent' })]);
    expect(got.added).toBe(1);
    expect(got.list.map((x) => [x.id, x.status])).toEqual([[40, 'sent'], [30, 'sent'], [20, 'sent']]);
  });

  it('says what became of it, in loam’s timezone', () => {
    expect(delivery(b({}), TZ)).toBe('Sent 07:02');
    expect(delivery(b({ at: '2026-10-22T06:30:00.000Z' }), TZ)).toBe('Sent Thu 22 Oct, 08:30'); // approved the next morning
    expect(delivery(b({ status: 'held', reason: 'limit' }), TZ)).toBe('Waiting in your Inbox');
    expect(delivery(b({ status: 'discarded' }), TZ)).toBe('Discarded in your Inbox 07:02');
    expect(delivery(b({ status: 'failed', reason: 'gateway_stopped: All outgoing agent messages are stopped' }), TZ))
      .toBe('Not sent: All outgoing agent messages are stopped');
    expect(delivery(b({ status: 'failed', reason: 'None of your own email addresses is set: see Settings' }), TZ))
      .toBe('Not sent: None of your own email addresses is set: see Settings');
    expect(delivery(b({ status: 'sending' }), TZ)).toMatch(/^Sending/);
    expect(delivery(b({ status: 'unknown' }), TZ)).toBe('Held for approval; loam no longer knows what became of it');
  });
});

describe('the configuration’s helpers', () => {
  const sec = (key: string, more: Partial<ConfigSection> = {}): ConfigSection =>
    ({ key, kind: 'prose', heading: key, on: true, prompt: '', lists: [], max: 1500, ...more });
  it('moves a section up or down, never past an end', () => {
    expect(move([sec('a'), sec('b'), sec('c')], 1, -1).map((x) => x.key)).toEqual(['b', 'a', 'c']);
    expect(move([sec('a'), sec('b')], 1, 1).map((x) => x.key)).toEqual(['a', 'b']);
  });
  it('makes a key not taken', () => {
    expect(newKey([sec('section'), sec('section_3')])).toBe('section_2');
    expect(newKey([sec('podcasts')], 'podcasts')).toBe('podcasts_2');
  });
  it('fills the public address: the saved one, else LOAM_PUBLIC_URL, else the page’s own', () => {
    const c = (public_url: string | null) => ({ public_url }) as BriefingConfig;
    const page = 'http://127.0.0.1:8484';
    expect(withAddress(c('https://planner.example.org'), { public_url_default: 'https://loam.example.com' }, page).public_url).toBe('https://planner.example.org');
    expect(withAddress(c(null), { public_url_default: 'https://loam.example.com' }, page).public_url).toBe('https://loam.example.com');
    expect(withAddress(c(null), { public_url_default: null }, page).public_url).toBe(page);
  });

  // --- the Sources step ---
  const config = (sources: Partial<BriefingConfig['sources']> = {}, sections: ConfigSection[] = [sec('x')]) => ({
    schema_version: 3, subject: '', guidance: '', public_url: null, sections,
    sources: { calendars: { on: true, off: [] }, tasks: { on: true, horizons: ['day', 'week'], tags: [] }, reader: { on: true, count: 10 },
               highlights: { on: true, favorites: 3 }, notes: { on: false, vaults: [] }, desk: { on: false }, ...sources },
  }) as BriefingConfig;
  const answer: Pick<ConfigAnswer, 'calendars' | 'now'> = {
    calendars: [{ id: 1, name: 'Work', account: 'Work', health: 'ok', events: 3 }, { id: 2, name: 'Home', account: 'Home', health: 'failing', events: 1 }],
    now: { since: '', reader: 32, highlights: 20, desk: 1, tasks: { day: [['work'], ['Personal'], []], week: [['work']], month: [[]], quarter: [], year: [] },
           vaults: [{ id: 5, name: 'Notes', health: 'ok', notes: 6 }, { id: 6, name: 'Other', health: 'ok', notes: 11 }] },
  };
  it('counts what each source holds as its choices pick it', () => {
    expect(sourceCount(answer, config(), 'calendars')).toBe('4 events today');
    expect(sourceCount(answer, config({ calendars: { on: true, off: [2] } }), 'calendars')).toBe('3 events today');
    expect(sourceCount(answer, config(), 'tasks')).toBe('4 open tasks'); // day and week, every tag
    expect(sourceCount(answer, config({ tasks: { on: true, horizons: ['day', 'week'], tags: ['WORK', 'personal'] } }), 'tasks')).toBe('3 open tasks');
    expect(sourceCount(answer, config({ tasks: { on: true, horizons: ['month'], tags: [] } }), 'tasks')).toBe('1 open task');
    expect(sourceCount(answer, config({ notes: { on: true, vaults: [5] } }), 'notes')).toBe('6 notes changed');
    expect([sourceCount(answer, config(), 'reader'), sourceCount(answer, config(), 'highlights'), sourceCount(answer, config(), 'desk')])
      .toEqual(['32 new', '20 shortlisted', '1 new page']);
  });
  it('adds a typed #tag once, any case, without its #', () => {
    expect(addTag(['work'], '#Deep ')).toEqual(['work', 'Deep']);
    expect(addTag(['work'], '#WORK')).toEqual(['work']);
    expect(addTag(['work'], ' # ')).toEqual(['work']);
  });

  // --- the Sections step ---
  it('reads the sources a prompt names with @, each once, any case; a list its ticks', () => {
    expect(mentions('From @reader and @Tasks, not me@reader.example; @reader again, and @weather.')).toEqual(['reader', 'tasks', 'weather']);
    expect(mentions('é@reader, 9@tasks and _@desk')).toEqual([]); // as Python's \w: a letter of any script before it
    expect(removeName('From @reader and @Reader not @readers or me@reader.x.', 'reader').prompt).toBe('From and not @readers or me@reader.x.');
    expect(removeName('What @reader. Then @reader', 'reader')).toEqual({ prompt: 'What. Then', caret: 10 }); // no space left over
    expect(removeName('a @reader b and more', 'reader', 13)).toEqual({ prompt: 'a b and more', caret: 5 }); // the caret where it was
    expect(removeName('a @reader b', 'reader', 1)).toEqual({ prompt: 'a b', caret: 1 });
    expect(reads(sec('a', { prompt: 'From @reader and @Tasks, and @weather.' }))).toEqual(['reader', 'tasks']);
    expect(reads(sec('a', { kind: 'listed', prompt: '@reader', lists: ['tasks'] }))).toEqual(['tasks']);
  });
  it('says how many sections that are on name a source', () => {
    const sections = [sec('a', { prompt: '@reader and @tasks' }), sec('b', { prompt: '@reader' }), sec('c', { prompt: '@reader', on: false }),
                      sec('d', { kind: 'listed', lists: ['tasks'] })];
    expect([usedBy(config({}, sections), 'reader'), usedBy(config({}, sections), 'tasks'), usedBy(config({}, sections), 'notes')]).toEqual([2, 2, 0]);
  });
  it('says what a prompt names that it won’t read, and the source a kind needs', () => {
    const c = config({ notes: { on: false, vaults: [] } });
    expect(problems(c, sec('a', { prompt: '@reader, @notes and @weather' }))).toEqual([
      'Note updates is off in Sources: this section won’t see it.', 'No source is called @weather: this section won’t see it.']);
    expect(problems(c, sec('t', { kind: 'themes', prompt: 'What the letters say.' }))).toEqual(['A Themes section reads @reader: name it in the prompt.']);
    expect(problems(c, sec('p', { kind: 'pick', prompt: 'One of @highlights.' }))).toEqual([]);
    expect(problems(config({ calendars: { on: false, off: [] } }), sec('l', { kind: 'listed', lists: ['calendars', 'tasks'] })))
      .toEqual(['Calendars is off in Sources: this list won’t show it.']);
  });
  it('puts a name in at the caret, with a space before it when it needs one, once', () => {
    expect(insertName('From and', 4, 'reader')).toEqual({ prompt: 'From @reader  and', caret: 13 });
    expect(insertName('From', 4, 'reader')).toEqual({ prompt: 'From @reader ', caret: 13 });
    expect(insertName('', 0, 'desk')).toEqual({ prompt: '@desk ', caret: 6 });
    expect(insertName('Read @Desk.', 0, 'desk')).toEqual({ prompt: 'Read @Desk.', caret: 0 });
  });
  it('adds a starter before the closing line, the default’s own texts, under a key not taken', () => {
    const defaults = [sec('podcasts', { kind: 'bullets', heading: 'From your podcasts', prompt: 'Snips in @highlights' }), sec('in_your_notes', { prompt: '@notes' })];
    const sections = [sec('podcasts'), sec('closing_thought', { kind: 'closing' })];
    const made = addStarter(sections, 'podcasts', defaults);
    expect(made.map((s) => [s.key, s.kind, s.prompt])).toEqual([['podcasts', 'prose', ''], ['podcasts_2', 'bullets', 'Snips in @highlights'], ['closing_thought', 'closing', '']]);
    expect(addStarter([], 'listed', defaults)).toEqual([{ key: 'section', kind: 'listed', heading: 'New list', on: true, prompt: '', lists: [], max: 1500 }]);
    expect(addStarter([], 'prose', defaults)[0]).toMatchObject({ key: 'section', kind: 'prose', heading: 'New section', prompt: '' });
    expect(defaults[0].key).toBe('podcasts'); // a copy: the default's own stays as it was
  });

  // --- the Delivery step ---
  it('says what the agent lacks for the sources the briefing reads, as loam worked it out, and the rest always', () => {
    const w: Writer = { id: 3, name: 'Ada', lacks: [
      { source: 'notes', vault: 5, why: 'no grant on Notes' }, { source: 'notes', vault: 6, why: 'no grant on Other' },
      { source: 'desk', vault: null, why: 'can’t read the Desk' }, { source: null, vault: null, why: 'no email account' }] };
    const sections = [sec('a', { prompt: '@notes and @reader' }), sec('b', { prompt: '@desk', on: false })];
    const c = config({ notes: { on: true, vaults: [6] }, desk: { on: true } }, sections);
    expect(reading(c)).toEqual(['reader', 'notes']); // on, and named by a section that's on
    expect(lacking(w, c)).toEqual(['no grant on Other', 'no email account']); // Notes isn't ticked, no section that's on reads @desk
    expect(lacking(w, config({ notes: { on: false, vaults: [5, 6] } }, sections))).toEqual(['no email account']); // @notes off
    expect(lacking({ ...w, lacks: [] }, c)).toEqual([]);
  });
  it('sends only the agent, time or days you changed, so a save never writes back the task as it was loaded', () => {
    const t = { id: 'T', agent_id: 3, agent: 'Ada', time: '07:00', repeat: 'weekdays', days: ['mon', 'tue', 'wed', 'thu', 'fri'] } as const;
    const task = { ...t, days: [...t.days] };
    const as = { agent_id: 3, time: '07:00', days: ['fri', 'thu', 'wed', 'tue', 'mon'] } as const;
    const draft = { ...as, days: [...as.days] };
    expect(taskChange(draft, task)).toBeNull(); // as loaded, days in any order: nothing
    expect(taskChange({ ...draft, agent_id: 4 }, task)).toEqual({ agent_id: 4 });
    expect(taskChange({ ...draft, time: '06:30' }, task)).toEqual({ agent_id: 3, time: '06:30' });
    expect(taskChange({ ...draft, days: ['sat', 'sun'] }, task)).toEqual({ agent_id: 3, days: ['sat', 'sun'] });
    expect(taskChange({ ...draft, time: '', days: [] }, task)).toBeNull(); // cleared: the task's are kept
    expect(taskChange({ agent_id: 3, time: '', days: [] }, { ...task, time: null, days: null, repeat: 'monthly' })).toBeNull(); // untimed, monthly
    expect(taskChange({ ...draft, agent_id: null }, task)).toBeNull();
    expect(taskChange({ agent_id: 4, time: '07:00', days: ['mon'] }, null)).toEqual({ agent_id: 4, time: '07:00', days: ['mon'] }); // made
  });
});

describe('Try it', () => {
  const tried: ConfigSection = { key: 'day_summary', kind: 'prose', heading: 'Day summary', on: true, prompt: 'The day in @tasks.', lists: [], max: 2000 };
  const trial: Trial = { id: 4, template_id: 1, key: 'day_summary', section: tried, guidance: 'Plain.', agent_id: 3, agent: 'assistant', date: '2026-10-21', status: 'done',
    text: 'Day summary\nPay **rent** first.', run_id: 9, created_at: 'x', expires_at: 'x', ended_at: 'x', lacks: [] };

  it('says when a section has changed since it was tried, by what the agent was told of it', () => {
    expect(changedSince(trial, { ...tried }, 'Plain.')).toBe(false);
    expect(changedSince(trial, { ...tried, on: false }, 'Plain.')).toBe(false); // a trial switches it on: not what it says
    expect(changedSince(trial, { ...tried, prompt: 'The day in @tasks and @calendars.' }, 'Plain.')).toBe(true);
    expect(changedSince(trial, { ...tried, heading: 'Today' }, 'Plain.')).toBe(true);
    expect(changedSince(trial, { ...tried, kind: 'bullets' }, 'Plain.')).toBe(true);
    expect(changedSince(trial, { ...tried, max: 800 }, 'Plain.')).toBe(true);
    expect(changedSince(trial, { ...tried }, 'Warmer.')).toBe(true); // the voice, for every section
  });

  it('names a section as the page does, and shows what it wrote without the heading the card has', () => {
    expect(sectionName(tried)).toBe('Day summary');
    expect(sectionName({ ...tried, heading: '', kind: 'closing' })).toBe('the closing line');
    expect(sectionName({ ...tried, heading: '' })).toBe('day_summary'); // no heading, not a closing line: its key
    expect(trialBody(trial)).toBe('Pay **rent** first.');
    expect(trialBody({ ...trial, text: 'Day summary' })).toBe('');
    expect(trialBody({ ...trial, text: 'Day summary later\nText' })).toBe('Day summary later\nText'); // not the heading's line
    const closing = { ...tried, heading: '', kind: 'closing' as const };
    expect(trialBody({ section: closing, text: '--\nGo gently.\nassistant' })).toBe('--\nGo gently.\nassistant'); // no heading: as written
  });

  it('shows **bold** as the mail does, and everything else as text', () => {
    expect(strong('Pay **rent** first.')).toEqual([{ text: 'Pay ', strong: false }, { text: 'rent', strong: true }, { text: ' first.', strong: false }]);
    expect(strong('**All** of it **and\nmore**')).toEqual([{ text: 'All', strong: true }, { text: ' of it ', strong: false }, { text: 'and\nmore', strong: true }]);
    expect(strong('<b>not markup</b> ** alone')).toEqual([{ text: '<b>not markup</b> ** alone', strong: false }]);
    expect(strong('')).toEqual([]);
  });
});

describe('named templates: two never send on the same day', () => {
  const task = (days: BriefingTask['days'], repeat = 'weekly'): BriefingTask => ({ id: 'g', agent_id: 3, agent: 'Assistant', time: '07:00', repeat, days });
  const all: TemplateSummary[] = [{ id: 1, name: 'Weekday morning', task: task(['mon', 'tue', 'wed', 'thu', 'fri'], 'weekdays') },
    { id: 2, name: 'Weekend', task: null }, { id: 3, name: 'Monday', task: null }];

  it('says which template sends on a day already, in loam’s words, and nothing for its own or free days', () => {
    expect(clash(all, 2, ['sat', 'sun'])).toBe('');
    expect(clash(all, 1, ['mon', 'tue', 'wed', 'thu', 'fri'])).toBe(''); // its own
    expect(clash(all, 2, ['fri', 'sat', 'mon'])).toBe('Weekday morning sends on Monday and Friday already, and two templates never send on the same day:'
      + ' untick them here, or take them off Weekday morning first');
    expect(clash(all, 3, ['mon'])).toBe('Weekday morning sends on Monday already, and two templates never send on the same day: untick it here, or take it off'
      + ' Weekday morning first');
    const monthly = [{ ...all[0], task: task(null, 'monthly') }, all[1]];
    expect(clash(monthly, 2, ['sat'])).toBe('Weekday morning repeats monthly, as set in the planner, which may fall on any day: give it days of the week first,'
      + ' as two templates never send on the same day');
  });

  it('counts the days a save leaves the task with: those sent, else its own, else every day; none when it sends no task', () => {
    expect(daysSaved(null, task(['sat']))).toBeNull();
    expect(daysSaved({ agent_id: 3, days: ['sun'] }, task(['sat']))).toEqual(['sun']);
    expect(daysSaved({ agent_id: 4 }, task(['sat']))).toEqual(['sat']);
    expect(daysSaved({ agent_id: 4 }, null)).toHaveLength(7); // a task it makes goes out every day
    expect(daysSaved({ agent_id: 4 }, task(null, 'monthly'))).toHaveLength(7);
  });

  it('says what’s wrong with the days: a new task with none ticked but the first’s, the days a save leaves, or a standing clash', () => {
    const weekend = task(['sat', 'sun']);
    expect(daysProblem(all, 2, { agent_id: 3 }, null)).toBe('Tick the days it sends on: a template other than the first sends on none until you do');
    expect(daysProblem(all, 1, { agent_id: 3 }, null)).toBe(''); // the first: every day, as before templates
    expect([isFirst(all, 1), isFirst(all, 2), isFirst([], 1)]).toEqual([true, false, false]);
    expect(daysProblem(all, 2, { agent_id: 3, days: ['sat', 'mon'] }, null)).toMatch(/^Weekday morning sends on Monday already/);
    expect(daysProblem(all, 2, { agent_id: 3, time: '08:00' }, weekend)).toBe(''); // its own days, kept
    expect(daysProblem(all, 2, null, null)).toBe(''); // no task, and none being made
    const planner = [all[0], { ...all[1], task: task(['fri', 'sat']) }]; // the planner gave Weekend a Friday
    expect(daysProblem(planner, 2, null, planner[1].task)).toMatch(/^Weekday morning sends on Friday already/); // standing, no save asked
  });

  it('offers a template without a task the days no other has', () => {
    expect(freeDays(all, 2)).toEqual(['sat', 'sun']);
    expect(freeDays(all, 1)).toHaveLength(7);
    expect(freeDays([all[0], { ...all[1], task: task(['sat', 'sun']) }, all[2]], 3)).toEqual([]);
  });
});
