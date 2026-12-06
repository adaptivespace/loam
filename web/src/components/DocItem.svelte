<script lang="ts">
  // A document in a list beside the paper: the Reader's Inbox and Highlights' Documents list. Its title, bold
  // with a dot while unread, its summary on two lines, and one meta line, byline first, with what's worth
  // a tag: the feed that brought it, Book for a book and Podcast for an episode, and in Highlights'
  // list (`tagKind`) Article for an article, Archive, and where an article
  // queued for the curator stands (Waiting for tonight, Curator working). `on`: the one open
  // beside it. A swipe is the Reader's: it hands the item's pointer and wheel handlers in `rest`, and where it's drawn.
  import type { HTMLAnchorAttributes } from 'svelte/elements';
  import { kindLabel, knowledgeLabel, listMeta, PLACES, summaryOf, type Doc } from '../lib/reading';

  type Props = HTMLAnchorAttributes & { d: Doc; href: string; on?: boolean; feed?: string | null; held?: boolean; offset?: number; tagKind?: boolean };
  let { d, href, on = false, feed = null, held = false, offset = 0, tagKind = false, ...rest }: Props = $props();
</script>

<a class="list-row item" class:on class:held {href} aria-current={on ? 'page' : undefined} style:translate={offset ? `${offset}px` : undefined} {...rest}>
  <span class="t" class:unread={!d.opened}>{#if !d.opened}<span class="dot" aria-hidden="true"></span><span class="sr">{'Unread: '}</span>{/if}{d.title}</span>
  {#if summaryOf(d)}<span class="s">{summaryOf(d)}</span>{/if}
  <span class="m">{listMeta(d)}{#if feed}<span class="sr">{' · feed '}</span><span class="place feed" title="From this feed">{feed}</span>{/if}{#if d.highlights_only || tagKind}<span class="sr">{' · '}</span><span class="place">{kindLabel(d)}</span>{/if}{#if !d.highlights_only && d.location && PLACES[d.location]}<span class="sr">{' · '}</span><span class="place">{PLACES[d.location]}</span>{/if}{#if d.knowledge}<span class="sr">{' · '}</span><span class="place">{knowledgeLabel(d.knowledge)}</span>{/if}</span>
</a>

<style>
  /* A row (app.css's .list-row: its padding, hover and selected fills, its title and meta line), that a swipe moves. */
  .item { position: relative; touch-action: pan-y; touch-action: pan-y pinch-zoom; transition: translate 200ms var(--ease); } /* zoom stays (WCAG 1.4.4); Safari: pan-y */
  /* A swipe: the item follows the finger, held, and slides out or back once let go (at once with reduced motion,
     app.css). */
  .item.held { transition: none; }
  /* Unread: a neutral dot and a bold title. The dot hangs in the list's gutter, left of the item (4 px, inside ListPane's 16 px padding), so the title, the
     summary and the meta line start on one edge, read or not. */
  .t.unread { font-weight: 600; }
  .dot { position: absolute; left: -4px; top: calc(var(--s3) + 7px); width: 5px; height: 5px; border-radius: 50%; background: var(--ink-3); }
  /* Where it is, when that isn't the Inbox: a small tag after the meta line. */
  .place { display: inline-block; margin-left: var(--s2); padding: 0 5px; border: 1px solid var(--line); border-radius: var(--radius); font-size: var(--fs-xs); line-height: 1.5; }
  .place.feed { max-width: 16ch; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; vertical-align: bottom; }
  .s { color: var(--ink-2); font-size: var(--fs-sm); display: -webkit-box; -webkit-line-clamp: 2; line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
  .sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); white-space: nowrap; }
</style>
