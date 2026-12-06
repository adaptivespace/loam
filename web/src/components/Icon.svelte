<script lang="ts" module>
  // A small hand-drawn set on a 24px grid, stroked with currentColor. Add an entry when a feature needs one.
  const STAR = 'M12 3.8l2.5 5.2 5.7.8-4.1 4 1 5.6-5.1-2.7-5.1 2.7 1-5.6-4.1-4 5.7-.8z';
  const PATHS = {
    horizons: 'M4 4.5h3.5v15H4zM10.25 4.5h3.5v15h-3.5zM16.5 4.5H20v15h-3.5z',
    settings:
      'M18.88 9.87L21.17 10.43L21.17 13.57L18.88 14.13L18.37 15.36L19.59 17.37L17.37 19.59L15.36 18.37L14.13 18.88L13.57 21.17L10.43 21.17L9.87 18.88L8.64 18.37L6.63 19.59L4.41 17.37L5.63 15.36L5.12 14.13L2.83 13.57L2.83 10.43L5.12 9.87L5.63 8.64L4.41 6.63L6.63 4.41L8.64 5.63L9.87 5.12L10.43 2.83L13.57 2.83L14.13 5.12L15.36 5.63L17.37 4.41L19.59 6.63L18.37 8.64Z M12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6z',
    filter: 'M3.5 5h17l-6.5 7.5V19l-4-2v-4.5z',
    help: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM9.6 9.4a2.5 2.5 0 1 1 3.6 2.2c-.7.4-1.2 1-1.2 1.8v.6M12 16.8h0',
    collapse: 'M4 4.5h16v15H4zM9.5 4.5v15M15.5 9.5L13 12l2.5 2.5',
    expand: 'M4 4.5h16v15H4zM9.5 4.5v15M13 9.5l2.5 2.5L13 14.5',
    close: 'M6 6l12 12M18 6L6 18',
    more: 'M5 12a1 1 0 1 0 2 0a1 1 0 1 0-2 0M11 12a1 1 0 1 0 2 0a1 1 0 1 0-2 0M17 12a1 1 0 1 0 2 0a1 1 0 1 0-2 0',
    notes: 'M5 7h14M5 12h14M5 17h9',
    pen: 'M15 5l4 4L8.5 19.5h-4v-4zM12.5 7.5l4 4',
    clock: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM12 7.5V12l3 2',
    trash: 'M4.5 7h15M9.5 7V4.5h5V7M6.5 7l1 12.5h9l1-12.5',
    archive: 'M3.5 4.5h17v4h-17zM5 8.5v11h14v-11M10 12.5h4', // a chat put away
    unarchive: 'M3.5 4.5h17v4h-17zM5 8.5v11h14v-11M12 17.5v-5M9.5 15l2.5-2.5 2.5 2.5', // and back to the list
    reschedule: 'M4 5.5h16v14H4zM4 9.5h16M8 3v4M16 3v4M10 14.5h6M13.5 12l2.5 2.5-2.5 2.5',
    caret: 'M9.5 6.5L15 12l-5.5 5.5',
    comment: 'M4.5 5.5h15v10h-8l-4 3.5v-3.5h-3z',
    tag: 'M3.5 12.5V4.5h8l9 9-8 8zM8 8.2h0',
    repeat: 'M4.5 11a7 7 0 0 1 12-4.9L19 8.5M19 4v4.5h-4.5M19.5 13a7 7 0 0 1-12 4.9L5 15.5M5 20v-4.5h4.5',
    subgoal: 'M6 4.5v9.5h8M11 11l3 3-3 3',
    search: 'M10.5 4a6.5 6.5 0 1 0 0 13 6.5 6.5 0 0 0 0-13zM15.2 15.2L20 20',
    flag: 'M5.5 21V4M5.5 4.5h11l-2.5 4 2.5 4h-11',
    calendar: 'M4 6.5h16v13H4zM4 10.5h16M8 4v4M16 4v4',
    link: 'M10 14a3.5 3.5 0 0 0 5 0l3-3a3.5 3.5 0 0 0-5-5l-1 1M14 10a3.5 3.5 0 0 0-5 0l-3 3a3.5 3.5 0 0 0 5 5l1-1',
    plus: 'M12 5v14M5 12h14',
    attach: 'M16.5 7v8.5a4.5 4.5 0 0 1-9 0V6.5a3 3 0 0 1 6 0V15a1.5 1.5 0 0 1-3 0V7.5',
    sync: 'M4.5 11a7 7 0 0 1 12-4.9L19 8.5M19 4v4.5h-4.5M19.5 13a7 7 0 0 1-12 4.9L5 15.5M5 20v-4.5h4.5',
    pin: 'M12 3a6 6 0 0 0-6 6c0 4.5 6 12 6 12s6-7.5 6-12a6 6 0 0 0-6-6zM12 7a2 2 0 1 0 0 4 2 2 0 0 0 0-4z',
    reader: 'M12 6.5C10 5 7 4.5 3.5 5v13c3.5-.5 6.5 0 8.5 1.5 2-1.5 5-2 8.5-1.5V5C17 4.5 14 5 12 6.5zM12 6.5v13',
    highlights: 'M14 4.5l5 5-7.5 7.5h-5v-5zM11 7.5l5 5M4 20.5h16',
    contacts: 'M12 4a4 4 0 1 0 0 8 4 4 0 0 0 0-8zM4.5 20.5a7.5 7.5 0 0 1 15 0',
    chat: 'M12 4.5c4.7 0 8.5 3.1 8.5 7s-3.8 7-8.5 7c-1.2 0-2.3-.2-3.3-.6L4 19.5l1.3-3.6c-1.1-1.2-1.8-2.7-1.8-4.4 0-3.9 3.8-7 8.5-7z',
    integrations: 'M9 3.5v4M15 3.5v4M6.5 7.5h11v4a5.5 5.5 0 0 1-11 0zM12 17v3.5',
    inbox: 'M4 13.5L6.5 5h11l2.5 8.5V19H4zM4 13.5h4.5l1 2.5h5l1-2.5H20',
    out: 'M9 6.5h8.5V15M17.5 6.5L7 17', // a link out, to the original
    page: 'M6 3h9l4 4v14H6zM14 3v5h5M9 13h7M9 17h7', // a web page you saved
    feed: 'M5 5a14 14 0 0 1 14 14M5 11a8 8 0 0 1 8 8M5 18a1 1 0 1 0 2 0a1 1 0 1 0-2 0', // a feed you follow
    mail: 'M3.5 5.5h17v13h-17zM3.5 7.5l8.5 6 8.5-6', // a newsletter, by mail
    book: 'M4 5h6a2 2 0 0 1 2 2v12a2 2 0 0 0-2-2H4zM20 5h-6a2 2 0 0 0-2 2v12a2 2 0 0 1 2-2h6z', // a book's highlights: Kindle
    podcast: 'M9 4.5a3 3 0 0 1 6 0v6a3 3 0 0 1-6 0zM6 10.5a6 6 0 0 0 12 0M12 16.5V20M9 20h6', // a podcast's snips: Snipd
    send: 'M4 12l16-8-6 16-3-7z', // send it now: the Daily briefing's Send one now; and the Do theme
    explore: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM15.5 8.5l-2 5-5 2 2-5z', // the Explore theme: a compass
    star: STAR, // a favorite: outlined, not one; `starred`, filled, one
    starred: STAR,
  } as const;
  export type IconName = keyof typeof PATHS;
  const FILLED: ReadonlySet<IconName> = new Set(['starred']); // the same stroke, filled with it too
</script>

<script lang="ts">
  let { name, size = 18 }: { name: IconName; size?: number } = $props();
</script>

<svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true"><path class:filled={FILLED.has(name)} d={PATHS[name]} /></svg>

<style>
  svg { flex: none; display: block; }
  path { fill: none; stroke: currentColor; stroke-width: 1.6; stroke-linecap: round; stroke-linejoin: round; }
  path.filled { fill: currentColor; }
</style>
