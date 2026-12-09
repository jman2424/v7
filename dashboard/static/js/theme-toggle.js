(function () {
  var KEY = 'v7.theme';
  var root = document.documentElement;
  var mq = window.matchMedia ? window.matchMedia('(prefers-color-scheme: dark)') : null;

  function stored() {
    try {
      var val = localStorage.getItem(KEY);
      return val === 'dark' || val === 'light' ? val : null;
    } catch (e) {
      return null;
    }
  }

  function effective() {
    return stored() || (mq && mq.matches ? 'dark' : 'light');
  }

  function syncButtons(mode) {
    var dark = mode === 'dark';
    var buttons = document.querySelectorAll('[data-theme-toggle]');
    for (var i = 0; i < buttons.length; i++) {
      buttons[i].setAttribute('aria-pressed', dark ? 'true' : 'false');
      buttons[i].setAttribute('aria-label', dark ? 'Switch to light mode' : 'Switch to dark mode');
      buttons[i].setAttribute('title', dark ? 'Switch to light mode' : 'Switch to dark mode');
    }
  }

  function apply(explicit) {
    if (explicit === 'dark' || explicit === 'light') {
      root.dataset.theme = explicit;
      try { localStorage.setItem(KEY, explicit); } catch (e) {}
    } else {
      delete root.dataset.theme;
    }
    syncButtons(effective());
  }

  var initial = stored();
  if (initial) root.dataset.theme = initial;

  document.addEventListener('DOMContentLoaded', function () {
    syncButtons(effective());
    document.addEventListener('click', function (event) {
      var btn = event.target && event.target.closest ? event.target.closest('[data-theme-toggle]') : null;
      if (!btn) return;
      apply(effective() === 'dark' ? 'light' : 'dark');
    });
    if (mq && mq.addEventListener) {
      mq.addEventListener('change', function () {
        if (!stored()) syncButtons(effective());
      });
    }
  });
})();
