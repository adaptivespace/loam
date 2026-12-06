// Applies the saved theme (System, Light or Dark, from Settings) before the first paint: this runs from
// <head>, so the page never flashes the other theme. Settings changes it through window.loamTheme.
(function () {
  // loam was called titan before the rename: every key of this site's under the old name moves to the new one, once, before
  // anything reads it (this script runs first). A key already set under the new name keeps its value.
  try {
    var old = [];
    for (var i = 0; i < localStorage.length; i++) {
      if (localStorage.key(i).indexOf('titan.') === 0) old.push(localStorage.key(i));
    }
    old.forEach(function (k) {
      var n = 'loam.' + k.slice('titan.'.length);
      if (localStorage.getItem(n) === null) localStorage.setItem(n, localStorage.getItem(k));
      localStorage.removeItem(k);
    });
  } catch (e) { /* no storage: nothing to move */ }
  var KEY = 'loam.theme';
  var dark = matchMedia('(prefers-color-scheme: dark)');
  function pref() {
    try {
      var v = localStorage.getItem(KEY);
      return v === 'light' || v === 'dark' ? v : 'system';
    } catch (e) {
      return 'system';
    }
  }
  function apply() {
    var p = pref();
    var theme = p === 'system' ? (dark.matches ? 'dark' : 'light') : p;
    document.documentElement.dataset.theme = theme;
    // The browser's bar and the installed app's title bar take the theme in use, not the system's: both
    // theme-color tags (one per system scheme, in index.html, before this script) get its ground, --bg.
    var bar = theme === 'dark' ? '#141311' : '#f9f7f3';
    document.querySelectorAll('meta[name="theme-color"]').forEach(function (m) { m.setAttribute('content', bar); });
  }
  dark.addEventListener('change', apply);
  apply();
  window.loamTheme = {
    pref: pref,
    set: function (p) {
      try {
        if (p === 'system') localStorage.removeItem(KEY);
        else localStorage.setItem(KEY, p);
      } catch (e) { /* not remembered, but applied */ }
      apply();
    },
  };
})();
