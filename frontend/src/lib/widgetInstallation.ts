/** Build the proposed widget origin and compare draft entries with the server's saved list. */
export function websiteOrigin(website:string):string {
  const value = website.trim();
  if (!/^https:\/\/[^/?#]/i.test(value) || /[\s\\\u0000-\u001f\u007f]/.test(value)) return '';
  const authority = value.slice(8).split(/[/?#]/,1)[0];
  if (/[@*%]/.test(authority)) return '';
  try {
    const url = new URL(value);
    if (url.username || url.password || url.port === '0' || url.origin.length > 2048) return '';
    return url.origin;
  } catch { return ''; }
}

export function websiteApproval(website:string, draft:string, saved:string[]) {
  const origin = websiteOrigin(website);
  const entries = draft.split('\n').map(line => line.trim()).filter(Boolean);
  const changed = entries.length !== saved.length || entries.some((entry,index) => entry !== saved[index]);
  const listed = Boolean(origin && entries.some(entry => websiteOrigin(entry) === origin && !/[/?#]/.test(entry.slice(8))));
  const canAdd = Boolean(origin && !listed && entries.length < 30);
  return {
    origin, changed, listed, canAdd,
    proposed: canAdd ? draft + (draft && !draft.endsWith('\n') ? '\n' : '') + origin : draft
  };
}
