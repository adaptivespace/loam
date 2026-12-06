<script lang="ts" module>
  import type { IconName } from './Icon.svelte';

  /** A round button of the overlay. `label` is its accessible name; `tip` the words shown beside it on hover or focus
   *  (its label when left out, with its keys if it has any); `on` fills it with the accent (a tool that's switched on),
   *  `pill` puts words beside it while it is (Filter's "#work · 3 hidden"), `expanded` says a popover it opens is open.
   *  `toggle` marks the button, and its pill, as what opens that popover, so a click on them isn't one outside it. */
  export type Tool = { label: string; icon: IconName; onclick: () => void; tip?: string; on?: boolean; pill?: string; expanded?: boolean; toggle?: boolean };
  /** One of the short choices a + may offer (rule 16, the Reader's Save a page, Follow a feed, Get a newsletter): a link;
   *  `replace` follows it in place of the address, not as a step for Back (a form opened on the page you're on). */
  export type Choice = { label: string; icon: IconName; href: string; replace?: boolean };
  /** The page's one obvious kind of thing to create (docs/UI.md rule 16): the filled +. `onclick` gets the click, so a page
   *  can tell a mouse's from the keyboard's or a finger's; with `choices` instead, the + opens a menu of them. */
  /** `off`: why it can't be used now ("Needs a connection"), shown on the disabled button. */
  export type Create = { label: string; onclick: (e: MouseEvent) => void; off?: string } | { label: string; choices: Choice[] };
</script>

<script lang="ts">
  // The one action overlay (docs/UI.md rules 15–17): round 34 px buttons stacked at the bottom right, each labelled on
  // hover and focus; the filled + on top when the page has one obvious thing to create, its tools below. Above the tab
  // bar on a phone. `above` is whatever opens out of it (a popover), drawn over the stack. A group, not a toolbar: its
  // buttons are each a tab stop, with no arrow-key movement between them.
  // A + with choices is a menu button (the WAI-ARIA APG pattern): Enter, Space or ↓ opens its menu on the first item, ↑
  // on the last; ↑ ↓ Home End move, Esc closes it back onto the +, Tab or a click elsewhere closes it, and a pick follows
  // its link.
  import { tick, type Snippet } from 'svelte';
  import Icon from './Icon.svelte';

  // `lift`: px to sit higher than its corner, over something the page keeps at the window's foot (Chat's composer).
  let { create, tools = [], label, above, lift = 0 }: { create?: Create; tools?: Tool[]; label: string; above?: Snippet; lift?: number } = $props();

  const menuId = $props.id();
  let menuOpen = $state(false);
  let plus = $state<HTMLButtonElement>();
  let menu = $state<HTMLElement>();
  const items = () => [...(menu?.querySelectorAll<HTMLElement>('[role="menuitem"]') ?? [])];

  async function openMenu(at: 'first' | 'last' | null) {
    menuOpen = true;
    await tick();
    const all = items();
    (at === 'last' ? all.at(-1) : all[0])?.focus();
  }
  function closeMenu(back = false) {
    menuOpen = false;
    if (back) plus?.focus();
  }
  // The +'s keys while it has a menu are its own too: ↑ ↓ open it (not the page's ↑ ↓), Esc closes one a click opened.
  function onPlusKey(e: KeyboardEvent) {
    if (e.key === 'Escape' && menuOpen) {
      e.preventDefault();
      e.stopPropagation();
      return closeMenu();
    }
    if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
    e.preventDefault();
    e.stopPropagation();
    void openMenu(e.key === 'ArrowUp' ? 'last' : 'first');
  }
  function pick(e: MouseEvent, c: Choice) {
    if (c.replace && !(e.metaKey || e.ctrlKey || e.shiftKey)) {
      e.preventDefault();
      location.replace(c.href);
    }
    closeMenu(true); // focus on the +, until where it leads takes it (a form's field)
  }
  /** Focus gone from the menu and the + both (Tab, a click elsewhere): the menu closes. */
  function left(e: FocusEvent) {
    const to = e.relatedTarget as Node | null;
    if (menuOpen && to && !menu?.contains(to) && !plus?.contains(to)) closeMenu();
  }
  function onMenuKey(e: KeyboardEvent) {
    e.stopPropagation(); // the menu's keys are its own, not the page's (the Reader's j, k, Esc)
    const all = items();
    const at = all.indexOf(document.activeElement as HTMLElement);
    // From the menu itself (a click on its padding focused it), ↓ is the first item and ↑ the last.
    const to = { ArrowDown: (at + 1) % all.length, ArrowUp: at <= 0 ? all.length - 1 : at - 1, Home: 0, End: all.length - 1 }[e.key];
    if (to !== undefined) {
      e.preventDefault();
      all[to]?.focus();
    } else if (e.key === 'Escape') {
      e.preventDefault();
      closeMenu(true);
    } else if (e.key === 'Tab') closeMenu(true); // onto the +, from where Tab goes on as it would
  }
  function outside(e: PointerEvent) {
    if (menuOpen && !menu?.contains(e.target as Node) && !plus?.contains(e.target as Node)) closeMenu();
  }
</script>

<svelte:window onpointerdown={outside} />

<div class="overlay" role="group" aria-label={label} style:--overlay-lift="{lift}px">
  {#if above}{@render above()}{/if}
  {#if create && 'choices' in create}
    {#if menuOpen}
      <div class="menu" role="menu" id={menuId} aria-label={create.label} bind:this={menu} tabindex="-1" onkeydown={onMenuKey} onfocusout={left}>
        {#each create.choices as c (c.href)}
          <a role="menuitem" href={c.href} tabindex="-1" onclick={(e) => pick(e, c)}><Icon name={c.icon} size={16} />{c.label}</a>
        {/each}
      </div>
    {/if}
    <div class="line">
      <button class="round plus" aria-label={create.label} aria-haspopup="menu" aria-expanded={menuOpen} aria-controls={menuOpen ? menuId : undefined}
              bind:this={plus} onkeydown={onPlusKey} onfocusout={left} onclick={(e) => (menuOpen ? closeMenu() : void openMenu(e.detail === 0 ? 'first' : null))}>
        <Icon name="plus" size={17} />{#if !menuOpen}<span class="tip" aria-hidden="true">{create.label}</span>{/if}
      </button>
    </div>
  {:else if create}
    <div class="line">
      <button class="round plus" aria-label={create.label} disabled={!!create.off} title={create.off} onclick={create.onclick}>
        <Icon name="plus" size={17} /><span class="tip" aria-hidden="true">{create.off ?? create.label}</span>
      </button>
    </div>
  {/if}
  <!-- Keyed by icon, which stays as a tool's label changes (Filter's says what it hides), so its button, and the focus on
       it, survive the change. -->
  {#each tools as t (t.icon)}
    <div class="line">
      {#if t.pill}<button class="pill" onclick={t.onclick} data-filter-toggle={t.toggle || undefined}>{t.pill}</button>{/if}
      <button class="round" class:on={t.on} aria-label={t.label} aria-expanded={t.expanded} onclick={t.onclick}
              data-filter-toggle={t.toggle || undefined}>
        <Icon name={t.icon} size={17} />{#if !t.pill}<span class="tip" aria-hidden="true">{t.tip ?? t.label}</span>{/if}
      </button>
    </div>
  {/each}
</div>

<style>
  .overlay { position: fixed; right: var(--s4); bottom: calc(var(--s4) + var(--overlay-lift, 0px)); z-index: 35; display: grid; justify-items: end; gap: var(--s2); }
  .line { position: relative; display: flex; align-items: center; gap: var(--s2); }
  .round {
    position: relative; width: 34px; height: 34px; display: grid; place-items: center; border-radius: 50%;
    border: 1px solid var(--line-strong); background: var(--raised); color: var(--ink-2); box-shadow: var(--shadow);
  }
  .round:hover { color: var(--ink); }
  .round.plus, .round.on { background: var(--accent); border-color: var(--accent); color: var(--accent-ink); }
  .tip {
    position: absolute; right: calc(100% + var(--s2)); top: 50%; translate: 0 -50%; white-space: nowrap; pointer-events: none;
    padding: 3px var(--s2); border-radius: 5px; background: var(--ink); color: var(--bg); font-size: var(--fs-sm); opacity: 0;
    transition: opacity 120ms var(--ease);
  }
  .round:focus-visible .tip { opacity: 1; }
  @media (hover: hover) { .round:hover .tip { opacity: 1; } } /* a tap on a phone mustn't leave it showing */
  .pill {
    height: 28px; padding: 0 var(--s3); border: 0; border-radius: 14px; background: var(--accent); color: var(--accent-ink);
    font-size: var(--fs-sm); font-weight: 600; white-space: nowrap; box-shadow: var(--shadow);
  }
  /* The +'s menu, over the stack, its right edge on the buttons'. */
  .menu { display: grid; min-width: 180px; padding: 4px; border: 1px solid var(--line-strong); border-radius: var(--radius); background: var(--raised);
          box-shadow: var(--shadow); }
  .menu:focus { outline: none; }
  .menu a { display: flex; align-items: center; gap: var(--s2); padding: 7px var(--s2); border-radius: 5px; color: var(--ink); text-decoration: none; font-size: var(--fs-sm); }
  .menu a :global(svg) { color: var(--accent); }
  .menu a:hover, .menu a:focus { background: var(--hover); outline: none; }
  .menu a:focus-visible { box-shadow: 0 0 0 2px var(--accent) inset; }
  @media (max-width: 760px) { .overlay { bottom: calc(var(--tabbar-h) + var(--s3) + var(--overlay-lift, 0px)); } }
</style>
