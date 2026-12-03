(() => {
  'use strict';
  const allowed = new Set(['en', 'es', 'fr', 'ar']);
  const currentScript = document.currentScript;
  const dictionaryUrls = ['ui.json', 'features.json', 'referrals.json'].map(name => new URL('../i18n/' + name, currentScript.src));
  const cookie = name => {
    const item = document.cookie.split('; ').find(value => value.startsWith(name + '='));
    if (!item) return '';
    try { return decodeURIComponent(item.slice(name.length + 1)); }
    catch { return ''; }
  };
  const preference = () => ['essential', 'all'].includes(cookie('v7_preferences')) ? cookie('v7_preferences') : '';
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
  // The public site is English only. The dictionaries stay so a language can return later.
  let language = 'en';
  let messages = {};
  const translate = source => messages[language]?.[source] || source;
  const apply = () => {
    document.documentElement.lang = language;
    document.documentElement.dir = language === 'ar' ? 'rtl' : 'ltr';
    document.querySelectorAll('[data-language-picker]').forEach(select => { select.value = language; });
    document.querySelectorAll('[data-i18n]').forEach(node => {
      const source = node.dataset.i18nSource || node.textContent.trim();
      node.dataset.i18nSource = source;
      node.textContent = translate(source);
    });
    const banner = document.getElementById('site-cookie-banner');
    if (banner) {
      banner.setAttribute('aria-label', translate('Cookie preferences'));
      banner.querySelector('[data-close-cookie-preferences]')?.setAttribute('aria-label', translate('Close cookie preferences'));
    }
    document.querySelectorAll('[data-language-picker]').forEach(select => select.setAttribute('aria-label', translate('Language')));
    window.dispatchEvent(new CustomEvent('v7-language-changed', {detail:{language}}));
  };
  const setLanguage = value => {
    language = allowed.has(value) ? value : 'en';
    if (preference() === 'all') writeCookie('v7_language', language, 180 * 86400);
    apply();
  };
  const choose = choice => {
    if (choice !== 'all' && choice !== 'essential') return;
    const languageInput = banner?.querySelector('[data-consent-language]');
    const analyticsInput = banner?.querySelector('[data-consent-analytics]');
    const saveLanguage = choice === 'all' && (languageInput ? languageInput.checked === true : true);
    const allowAnalytics = choice === 'all' && analyticsInput?.checked === true;
    writeCookie('v7_preferences', saveLanguage ? 'all' : 'essential', 180 * 86400);
    if (!saveLanguage) writeCookie('v7_language', '', 0);
    else writeCookie('v7_language', language, 180 * 86400);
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
      const languageInput = banner?.querySelector('[data-consent-language]');
      const analyticsInput = banner?.querySelector('[data-consent-analytics]');
      if (languageInput) languageInput.checked = preference() === 'all';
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
  window.V7UI = {t: translate, language: () => language, setLanguage, analyticsChoice, clearAnalyticsCookies};
  document.querySelectorAll('[data-language-picker]').forEach(select => select.addEventListener('change', () => setLanguage(select.value)));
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
  // Legacy "all" only granted language storage, never analytics.
  setBannerOpen(!preference() || !analyticsChoice());
  apply();
  Promise.all(dictionaryUrls.map(url => fetch(url, {credentials:'omit'}).then(response => response.ok ? response.json() : {}).catch(() => ({})))).then(values => {
    for (const value of values) {
      if (!value || typeof value !== 'object') continue;
      for (const [name, entries] of Object.entries(value)) {
        if (allowed.has(name) && entries && typeof entries === 'object') messages[name] = {...messages[name], ...entries};
      }
    }
    apply();
  }).catch(() => {});
})();
