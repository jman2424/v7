const KEY = 'v7.company';
const VALID = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/;

/** A usable company key, or '' for anything else. */
export function companyKey(value: unknown): string {
  return typeof value === 'string' && VALID.test(value) ? value : '';
}

/** The company this browser last worked on. The server still decides who may open it. */
export function lastCompany(): string {
  try { return companyKey(localStorage.getItem(KEY)); } catch { return ''; /* Storage is optional. */ }
}

/** Once the company list has loaded, keep the open company, or forget a saved one that no longer exists. */
export function rememberCompany(current: string, available: string[]): void {
  try {
    if (available.includes(current)) localStorage.setItem(KEY, current);
    else if (available.length && !available.includes(lastCompany())) localStorage.removeItem(KEY);
  } catch { /* Storage is optional. */ }
}

type Identity = {tenant?: string | null; roles?: string[]} | null;

export function isPlatformAdmin(identity: Identity): boolean {
  return Boolean(identity?.roles?.some(role => role === 'platform_admin' || role === 'admin'));
}

/**
 * Which company to open. An administrator's session carries the server's default
 * company, not a choice, so the company in the link and then the last one used win.
 */
export function openingCompany(identity: Identity, requested: string, fallback: string): string {
  return requested || (isPlatformAdmin(identity) ? lastCompany() : '') || identity?.tenant || fallback;
}
