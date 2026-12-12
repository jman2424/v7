import { derived, writable } from 'svelte/store';
import workspaceDictionary from '../../../dashboard/static/i18n/workspaces.json';
import dictionary from '../../../dashboard/static/i18n/ui.json';
import featureDictionary from '../../../dashboard/static/i18n/features.json';
import subscriptionDictionary from '../../../dashboard/static/i18n/subscription.json';
import accountDictionary from '../../../dashboard/static/i18n/accounts.json';
import referralDictionary from '../../../dashboard/static/i18n/referrals.json';

export const languages = [
  {id: 'en', name: 'English', dir: 'ltr'},
  {id: 'es', name: 'Español', dir: 'ltr'},
  {id: 'fr', name: 'Français', dir: 'ltr'},
  {id: 'ar', name: 'العربية', dir: 'rtl'}
] as const;
export type Language = typeof languages[number]['id'];
/*
  The console is English-only until every screen is translated: most component text is
  not in the dictionaries yet, so offering other languages produced half-translated
  screens. Set this to true to bring the picker back. The dictionaries, the `t` store
  and right-to-left support are untouched. The public homepage is English-only and independent.
*/
export const consoleLanguageChoice: boolean = false;
export const language = writable<Language>('en');
type Dictionary = Record<string, Record<string, string>>;

function translator(messages: Dictionary) {
  return derived(language, current => (text: string, values: Record<string, string | number> = {}) =>
    (messages[current]?.[text] || text).replace(/\{([A-Za-z_]+)\}/g, (placeholder, key: string) =>
      Object.hasOwn(values, key) ? String(values[key]) : placeholder));
}

// English source strings are the message keys. Keep the complete locale store
// available for multilingual builds without loading six dictionaries at sign-in.
export function multilingualTranslator() {
  const messages: Record<string, Record<string, string>> = {};
  for (const option of languages) {
    const key = option.id as keyof typeof dictionary;
    messages[key] = {...workspaceDictionary[key],...(dictionary[key] || {}), ...(featureDictionary[key] || {}), ...(subscriptionDictionary[key] || {}), ...(accountDictionary[key] || {}), ...((referralDictionary as Record<string,Record<string,string>>)[key] || {})};
  }
  return translator(messages);
}

export const t = consoleLanguageChoice ? multilingualTranslator() : translator({});

export function cookieValue(name: string): string {
  const value = document.cookie.split('; ').find(item => item.startsWith(name + '='));
  if (!value) return '';
  try { return decodeURIComponent(value.slice(name.length + 1)); }
  catch { return ''; }
}

export function preferenceChoice(): 'all' | 'essential' | '' {
  const value = cookieValue('v7_preferences');
  return value === 'all' || value === 'essential' ? value : '';
}

export function analyticsPreferenceChoice(): 'granted' | 'denied' | '' {
  const value = cookieValue('v7_analytics_consent');
  return value === 'v1:granted' ? 'granted' : value === 'v1:denied' ? 'denied' : '';
}

function preferenceCookie(name: string, value: string, maxAge: number) {
  document.cookie = `${name}=${encodeURIComponent(value)}; Path=/; Max-Age=${maxAge}; SameSite=Lax${location.protocol === 'https:' ? '; Secure' : ''}`;
}

export function clearAnalyticsCookies() {
  const names = document.cookie.split('; ').map(item => item.split('=')[0]).filter(name => /^_ga(?:_[A-Z0-9]{6,20})?$/.test(name));
  for (const name of names) preferenceCookie(name, '', 0);
}

export function setLanguage(value: string) {
  const selected = languages.find(item => item.id === value) || languages[0];
  language.set(selected.id);
  document.documentElement.lang = selected.id;
  document.documentElement.dir = selected.dir;
  if (preferenceChoice() === 'all') preferenceCookie('v7_language', selected.id, 180 * 86400);
}

export function initialiseLanguage() {
  if (!consoleLanguageChoice) {
    // Do not call setLanguage: it would overwrite the existing saved language.
    language.set('en');
    document.documentElement.lang = 'en';
    document.documentElement.dir = 'ltr';
    return;
  }
  const saved = preferenceChoice() === 'all' ? cookieValue('v7_language') : '';
  setLanguage(saved || navigator.language.split('-')[0]);
}

export function choosePreferences(value: 'all' | 'essential', allowAnalytics = false) {
  preferenceCookie('v7_preferences', value, 180 * 86400);
  if (value === 'essential') preferenceCookie('v7_language', '', 0);
  else if (consoleLanguageChoice) setLanguage(document.documentElement.lang);
  const granted = allowAnalytics === true;
  preferenceCookie('v7_analytics_consent', granted ? 'v1:granted' : 'v1:denied', 180 * 86400);
  if (!granted) clearAnalyticsCookies();
  window.dispatchEvent(new CustomEvent('v7-analytics-consent-changed', { detail: { granted } }));
  window.dispatchEvent(new Event('v7-preferences-changed'));
  if (typeof BroadcastChannel === 'function') {
    const channel = new BroadcastChannel('v7-cookie-consent');
    channel.postMessage('changed');
    channel.close();
  }
}
