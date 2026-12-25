import { sectionHref, workspaceHref } from './workspaceArchitecture';

export type ReviewCategory = 'enquiry' | 'application' | 'knowledge' | 'chat';
export type ReviewTone = 'attention' | 'danger';

export type FlaggedReviewItem = {
  id: string;
  category: ReviewCategory;
  tone: ReviewTone;
  badge: string;
  title: string;
  detail: string;
  meta: string;
  href: string;
  action: string;
  reload?: boolean;
  sortRank: number;
  createdMs: number;
};

export type OperationRow = {
  id: string;
  channel: string;
  state: string;
  source_address?: string;
  error_code?: string;
  created?: number;
  payload?: { subject?: string; text?: string };
};

export type ApplicationRow = {
  tenant?: string;
  business_name?: string;
  website?: string;
  status?: string;
  created?: number;
  updated?: number;
  details?: { business_name?: string; website?: string };
};

export type KnowledgeIssue = {
  code?: string;
  message?: string;
  section?: string;
  severity?: string;
};

export type TakeoverOverview = {
  all?: { scope?: string; mine?: boolean; name?: string; seconds_left?: number } | null;
  chats?: Record<string, { scope?: string; mine?: boolean; name?: string; seconds_left?: number } | null>;
};

const OPERATION_REASONS: Record<string, string> = {
  email_receipt_sent: 'V7 acknowledged this email. Review the enquiry and send a full reply.',
  email_human_followup: 'A person needs to take over this conversation before replying.',
  email_thread_limit: 'This thread reached the automatic reply limit and needs a team check.',
  reply_review_required: 'Check the drafted reply and business details before approving.',
  call_followup_required: 'The assistant could not complete this request. Follow up with the caller.',
  call_reply_timed_out: 'The call ended before a verified reply was ready. Follow up with the caller.',
  channel_processing_failed: 'The enquiry could not be processed safely. Reply manually.',
  call_transcript_unclear: 'The caller was unclear twice. Confirm the transcript before acting.',
  call_message_received: 'A caller left a message for your team.',
  call_handed_over: 'The caller asked for a person and was routed to your hand-over number.',
  channel_disabled: 'Channel handling was paused when this arrived. Review manually.',
  channel_route_changed: 'The provider route changed. Check the channel before replying.',
  channel_sender_changed: 'The verified sender changed. Check your email connection.',
  channel_invalid_answer: 'The drafted reply did not pass validation. Write a checked reply.',
  channel_unapproved_link: 'An unapproved link was blocked. Use only verified business links.',
  send_window_expired: 'The safe sending window expired. Check the provider before replying.'
};

const OPERATION_STATES: Record<string, { badge: string; tone: ReviewTone; rank: number }> = {
  failed: { badge: 'Failed', tone: 'danger', rank: 0 },
  uncertain: { badge: 'Check outcome', tone: 'danger', rank: 1 },
  needs_review: { badge: 'Needs review', tone: 'attention', rank: 2 }
};

const KNOWLEDGE_SECTIONS: Record<string, { label: string; action: string }> = {
  profile: { label: 'Business profile', action: 'Fix in profile' },
  agent: { label: 'Agent playbook', action: 'Open playbook' },
  catalog: { label: 'Catalogue', action: 'Check catalogue' },
  faqs: { label: 'Questions & answers', action: 'Fix in FAQs' },
  website: { label: 'Website chat', action: 'Check website' }
};

function formatShortDate(epochSeconds?: number): string {
  if (!epochSeconds || !Number.isFinite(epochSeconds)) return '';
  const ms = epochSeconds > 1e12 ? epochSeconds : epochSeconds * 1000;
  try {
    return new Date(ms).toLocaleDateString(undefined, { day: 'numeric', month: 'short' });
  } catch {
    return '';
  }
}

export type ReviewSource = { kind: 'operations' | 'applications' | 'knowledge' | 'takeovers'; path: string };

/** Requests for the queues this person may open. Scoped requests put waiting items first,
 * so a busy channel's newer completed work cannot hide an older unanswered enquiry. */
export function reviewSources(
  tenant: string,
  may: { operations: boolean; applications: boolean; knowledge: boolean; takeovers: boolean }
): ReviewSource[] {
  const q = `tenant=${encodeURIComponent(tenant)}`;
  const sources: ReviewSource[] = [];
  if (may.operations) for (const channel of ['email', 'phone'])
    sources.push({ kind: 'operations', path: `/admin/api/business-operations?${q}&review=${channel}` });
  if (may.applications) for (const status of ['PENDING_REVIEW', 'NEEDS_INFORMATION'])
    sources.push({ kind: 'applications', path: `/business-applications/queue?page=1&status=${status}` });
  if (may.knowledge) sources.push({ kind: 'knowledge', path: `/admin/api/knowledge-review?${q}` });
  if (may.takeovers) sources.push({ kind: 'takeovers', path: `/admin/api/takeover?${q}` });
  return sources;
}

/** Never report "All clear" when part of the check failed. */
export function reviewSummary(count: number, incomplete: boolean): string {
  if (count > 0) return `${count}${incomplete ? '+' : ''} to review`;
  return incomplete ? 'Check incomplete' : 'All clear';
}

export function buildFlaggedOperations(
  rows: OperationRow[] | null | undefined,
  base: string,
  tenant: string
): FlaggedReviewItem[] {
  if (!Array.isArray(rows)) return [];
  const items: FlaggedReviewItem[] = [];
  for (const row of rows) {
    if (!row || typeof row !== 'object') continue;
    const stateMeta = OPERATION_STATES[row.state];
    if (!stateMeta) continue;
    const channel = row.channel === 'phone' ? 'phone' : 'email';
    const channelLabel = channel === 'phone' ? 'Phone' : 'Email';
    const subject = String(row.payload?.subject || '').trim();
    const snippet = String(row.payload?.text || '').trim().replace(/\s+/g, ' ').slice(0, 110);
    const title = subject || (channel === 'phone' ? 'Phone enquiry' : 'Email enquiry');
    const reason = (row.error_code && OPERATION_REASONS[row.error_code]) || snippet || 'Review this customer enquiry before sending or closing.';
    const sender = String(row.source_address || '').trim();
    const when = formatShortDate(row.created);
    const meta = [channelLabel, sender && sender !== 'anonymous' ? sender : '', when].filter(Boolean).join(' · ');
    items.push({
      id: `op:${row.id}`,
      category: 'enquiry',
      tone: stateMeta.tone,
      badge: stateMeta.badge,
      title,
      detail: reason,
      meta,
      href: workspaceHref(base, 'channels', channel, tenant, 'review'),
      action: channel === 'phone' ? 'Review call' : 'Review email',
      sortRank: stateMeta.rank,
      createdMs: (row.created || 0) * 1000
    });
  }
  return items;
}

export function buildFlaggedApplications(
  rows: ApplicationRow[] | null | undefined,
  base: string,
  tenant: string
): FlaggedReviewItem[] {
  if (!Array.isArray(rows)) return [];
  const items: FlaggedReviewItem[] = [];
  for (const row of rows) {
    if (!row || typeof row !== 'object') continue;
    if (row.status !== 'PENDING_REVIEW' && row.status !== 'NEEDS_INFORMATION') continue;
    const businessName = String(row.business_name || row.details?.business_name || row.tenant || 'Business application').trim();
    const website = String(row.website || row.details?.website || '').trim();
    const isPending = row.status === 'PENDING_REVIEW';
    const when = formatShortDate(row.updated || row.created);
    const meta = ['Business application', website, when].filter(Boolean).join(' · ');
    items.push({
      id: `app:${row.tenant || businessName}`,
      category: 'application',
      tone: 'attention',
      badge: isPending ? 'Pending review' : 'More info requested',
      title: businessName,
      detail: isPending
        ? 'Flagged for personal operator review before activation and billing.'
        : 'Waiting on additional details or reconsideration from the applicant.',
      meta,
      href: workspaceHref(base, 'platform', 'applications', tenant),
      action: 'Review application',
      sortRank: isPending ? 1 : 3,
      createdMs: (row.updated || row.created || 0) * 1000
    });
  }
  return items;
}

export function buildFlaggedKnowledge(
  issues: KnowledgeIssue[] | null | undefined,
  base: string,
  tenant: string
): FlaggedReviewItem[] {
  if (!Array.isArray(issues)) return [];
  const items: FlaggedReviewItem[] = [];
  issues.forEach((issue, idx) => {
    if (!issue || typeof issue !== 'object') return;
    const message = String(issue.message || '').trim();
    if (!message) return;
    const isError = issue.severity === 'error';
    const secKey = String(issue.section || '');
    const secMeta = KNOWLEDGE_SECTIONS[secKey];
    const href = secKey === 'website'
      ? workspaceHref(base, 'channels', 'website', tenant)
      : secMeta
        ? sectionHref(base, secKey, tenant)
        : sectionHref(base, 'faqs', tenant);
    items.push({
      id: `kb:${issue.code || 'issue'}:${secKey}:${idx}`,
      category: 'knowledge',
      tone: isError ? 'danger' : 'attention',
      badge: isError ? 'Knowledge error' : 'Knowledge check',
      title: secMeta ? secMeta.label : 'Saved knowledge',
      detail: message,
      meta: 'Saved business information',
      href,
      action: secMeta ? secMeta.action : 'Review answers',
      reload: secKey === 'website' || undefined,
      sortRank: isError ? 2 : 4,
      createdMs: 0
    });
  });
  return items;
}

export function buildFlaggedTakeovers(
  overview: TakeoverOverview | null | undefined,
  base: string,
  tenant: string
): FlaggedReviewItem[] {
  if (!overview || typeof overview !== 'object') return [];
  const items: FlaggedReviewItem[] = [];
  if (overview.all) {
    const mins = Math.max(1, Math.ceil((overview.all.seconds_left || 60) / 60));
    items.push({
      id: 'chat:all',
      category: 'chat',
      tone: 'attention',
      badge: 'AI paused for team',
      title: 'All live chats are currently held by your team',
      detail: `${overview.all.mine ? 'You' : (overview.all.name || 'A team member')} paused AI replies across active chats (${mins} min remaining).`,
      meta: 'Website & WhatsApp',
      href: sectionHref(base, 'conversations', tenant),
      action: 'Open chats',
      sortRank: 1,
      createdMs: Date.now()
    });
  }
  const entries = overview.chats && typeof overview.chats === 'object' ? Object.entries(overview.chats) : [];
  for (const [ref, hold] of entries) {
    if (!hold) continue;
    const mins = Math.max(1, Math.ceil((hold.seconds_left || 60) / 60));
    items.push({
      id: `chat:${ref}`,
      category: 'chat',
      tone: 'attention',
      badge: hold.mine ? 'Held by you' : 'Held by team',
      title: 'Live customer chat awaiting reply',
      detail: `${hold.mine ? 'You are' : `${hold.name || 'A colleague'} is`} handling this conversation directly (${mins} min left on hold).`,
      meta: 'Live takeover',
      href: sectionHref(base, 'conversations', tenant),
      action: 'Open chat',
      sortRank: 1,
      createdMs: Date.now()
    });
  }
  return items;
}

export function combineFlaggedItems(groups: FlaggedReviewItem[][]): FlaggedReviewItem[] {
  return groups
    .flat()
    .sort((a, b) => a.sortRank - b.sortRank || b.createdMs - a.createdMs || a.id.localeCompare(b.id));
}
