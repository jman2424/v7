(() => {
  'use strict';
  const cookie = name => {
    const item = document.cookie.split('; ').find(value => value.startsWith(name + '='));
    if (!item) return '';
    try { return decodeURIComponent(item.slice(name.length + 1)); }
    catch { return ''; }
  };
  const analyticsChoice = () => {
    const value = cookie('v7_analytics_consent');
    return value === 'v1:granted' ? 'granted' : value === 'v1:denied' ? 'denied' : '';
  };
  const writeCookie = (name, value, age) => {
    document.cookie = name + '=' + encodeURIComponent(value) + '; Path=/; Max-Age=' + age + '; SameSite=Lax' + (location.protocol === 'https:' ? '; Secure' : '');
  };
  const clearAnalyticsCookies = () => {
    const names = document.cookie.split('; ').map(item => item.split('=')[0]).filter(name => /^_ga(?:_[A-Z0-9]{6,20})?$/.test(name));
    for (const name of names) writeCookie(name, '', 0);
  };
  const choose = choice => {
    if (choice !== 'all' && choice !== 'essential') return;
    const analyticsInput = banner?.querySelector('[data-consent-analytics]');
    const allowAnalytics = choice === 'all' && analyticsInput?.checked === true;
    writeCookie('v7_analytics_consent', allowAnalytics ? 'v1:granted' : 'v1:denied', 180 * 86400);
    if (!allowAnalytics) clearAnalyticsCookies();
    window.dispatchEvent(new CustomEvent('v7-analytics-consent-changed', {detail:{granted:allowAnalytics}}));
    window.dispatchEvent(new Event('v7-preferences-changed'));
    if (typeof BroadcastChannel === 'function') {
      const channel = new BroadcastChannel('v7-cookie-consent');
      channel.postMessage('changed');
      channel.close();
    }
    closePreferences();
  };
  const banner = document.getElementById('site-cookie-banner');
  const publicWidget = document.getElementById('public-site-widget');
  let preferenceOpener = null;
  const setBannerOpen = open => {
    if (banner) {
      banner.hidden = !open;
      if (publicWidget) publicWidget.hidden = open;
    }
    if (open) {
      const analyticsInput = banner?.querySelector('[data-consent-analytics]');
      if (analyticsInput) analyticsInput.checked = analyticsChoice() === 'granted';
    }
    document.querySelectorAll('[data-open-cookie-preferences]').forEach(button => {
      button.setAttribute('aria-expanded', String(open));
      button.setAttribute('aria-controls', 'site-cookie-banner');
    });
  };
  const closePreferences = () => {
    setBannerOpen(false);
    preferenceOpener?.focus();
    preferenceOpener = null;
  };
  window.V7PublicCookies = {clearAnalyticsCookies};
  document.querySelectorAll('[data-open-cookie-preferences]').forEach(button => button.addEventListener('click', () => {
    preferenceOpener = button;
    setBannerOpen(true);
    banner?.querySelector('[data-close-cookie-preferences]')?.focus();
  }));
  document.querySelectorAll('[data-close-cookie-preferences]').forEach(button => button.addEventListener('click', closePreferences));
  document.querySelectorAll('[data-open-assistant]').forEach(control => control.addEventListener('click', () => {
    // An explicit demo launch dismisses the overlapping panel without making a
    // preference decision. The launcher will open and focus the widget next.
    if (banner && !banner.hidden && publicWidget?.querySelector('button')) {
      preferenceOpener = null;
      setBannerOpen(false);
    }
  }));
  document.addEventListener('keydown', event => { if (event.key === 'Escape' && banner && !banner.hidden) closePreferences(); });
  document.querySelectorAll('[data-preferences]').forEach(button => button.addEventListener('click', () => choose(button.dataset.preferences)));
  setBannerOpen(!analyticsChoice());
})();
