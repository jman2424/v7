<script lang="ts">
 import {onMount,onDestroy} from 'svelte';
 import type {HomeChannelActivity} from './statisticsTypes';
 import {t} from './i18n';
 import {base} from './consoleBase';
 import {sectionHref,workspaceHref} from './workspaceArchitecture';
 import BillingOverview from './BillingOverview.svelte';
 import {
   buildFlaggedApplications,
   buildFlaggedKnowledge,
   buildFlaggedOperations,
   buildFlaggedTakeovers,
   combineFlaggedItems,
   type FlaggedReviewItem,
   type ReviewCategory
 } from './homeReview';
 export let tenant:string;
 export let name:string;
 export let activation:{active:boolean;status:string}|null;
 export let configured:boolean|null=null;
 export let canDraft=false;
 export let activityReady=false,activityLoading=false;
 export let permissions:string[]=[];
 export let isPlatform=false;
 export let isOwner=false;
 export let apiPrefix='';
 export let refreshActivity:()=>void;
 export let insights:{channelActivity:HomeChannelActivity[];kpis:{inbound:number;sessions:number;leads:number};sales_funnel:{active:number;won:number;handoffs:number};leads:{lead_id:string;name?:string|null;phone?:string|null;status:string;updated_utc:string}[]};
 const may=(permission:string)=>permissions.includes(permission);
 $: analytics=permissions.includes('analytics.read');
 $: active=activation?.active===true;

 type StepState = 'done' | 'ready' | 'attention';
 type SetupStep = {
   id: string;
   title: string;
   detail: string;
   href: string;
   action: string;
   state: StepState;
   reload?: boolean;
 };

 let profileDone: boolean | null = null;
 let knowledgeDone: boolean | null = null;
 let widgetStyleDone: boolean | null = null;
 let originsDone: boolean | null = null;
 let checklistLoaded = false;
 const setupController = new AbortController();

 let reviewItems: FlaggedReviewItem[] = [];
 let reviewLoading = false;
 let reviewLoaded = false;
 let reviewPartialError = false;
 let reviewFilter: 'all' | ReviewCategory = 'all';
 let reviewExpanded = false;
 let reviewGeneration = 0;
 let reviewController: AbortController | null = null;

 $: canSeeOperations = isOwner || isPlatform;
 $: canSeeApplications = isPlatform;
 $: canSeeKnowledge = may('offerings.read');
 $: canSeeTakeovers = may('conversations.read');
 $: canSeeReviewQueue = canSeeOperations || canSeeApplications || canSeeKnowledge || canSeeTakeovers;

 async function readJson(url: string, signal: AbortSignal) {
   const response = await fetch(url, {
     credentials: 'same-origin',
     cache: 'no-store',
     signal
   });
   if (!response.ok) return { ok: false as const, status: response.status, data: null };
   const data = await response.json().catch(() => null);
   return { ok: true as const, status: response.status, data };
 }

 async function loadReviewQueue() {
   if (!canSeeReviewQueue) {
     reviewItems = [];
     reviewLoaded = true;
     reviewLoading = false;
     return;
   }
   const current = ++reviewGeneration;
   reviewController?.abort();
   const controller = new AbortController();
   reviewController = controller;
   reviewLoading = true;
   reviewPartialError = false;
   const q = encodeURIComponent(tenant);
   try {
     const [opsRes, appsRes, kbRes, takeoverRes] = await Promise.all([
       canSeeOperations
         ? readJson(`${apiPrefix}/admin/api/business-operations?tenant=${q}`, controller.signal).catch(() => ({ ok: false as const, status: 0, data: null }))
         : Promise.resolve(null),
       canSeeApplications
         ? readJson(`${apiPrefix}/business-applications/queue?page=1`, controller.signal).catch(() => ({ ok: false as const, status: 0, data: null }))
         : Promise.resolve(null),
       canSeeKnowledge
         ? readJson(`${apiPrefix}/admin/api/knowledge-review?tenant=${q}`, controller.signal).catch(() => ({ ok: false as const, status: 0, data: null }))
         : Promise.resolve(null),
       canSeeTakeovers
         ? readJson(`${apiPrefix}/admin/api/takeover?tenant=${q}`, controller.signal).catch(() => ({ ok: false as const, status: 0, data: null }))
         : Promise.resolve(null)
     ]);
     if (controller.signal.aborted || current !== reviewGeneration) return;
     const groups: FlaggedReviewItem[][] = [];
     let hadError = false;
     if (opsRes) {
       if (opsRes.ok && opsRes.data && Array.isArray(opsRes.data.operations)) {
         groups.push(buildFlaggedOperations(opsRes.data.operations, base, tenant));
       } else if (opsRes.status !== 403 && opsRes.status !== 503) {
         hadError = true;
       }
     }
     if (appsRes) {
       if (appsRes.ok && appsRes.data && Array.isArray(appsRes.data.applications)) {
         groups.push(buildFlaggedApplications(appsRes.data.applications, base, tenant));
       } else if (appsRes.status !== 403) {
         hadError = true;
       }
     }
     if (kbRes) {
       if (kbRes.ok && kbRes.data && Array.isArray(kbRes.data.issues)) {
         groups.push(buildFlaggedKnowledge(kbRes.data.issues, base, tenant));
       } else if (kbRes.status !== 403 && kbRes.status !== 503) {
         hadError = true;
       }
     }
     if (takeoverRes) {
       if (takeoverRes.ok && takeoverRes.data && typeof takeoverRes.data === 'object') {
         groups.push(buildFlaggedTakeovers(takeoverRes.data, base, tenant));
       }
     }
     reviewItems = combineFlaggedItems(groups);
     reviewPartialError = hadError;
     if (reviewFilter !== 'all' && !reviewItems.some(item => item.category === reviewFilter)) {
       reviewFilter = 'all';
     }
   } finally {
     if (!controller.signal.aborted && current === reviewGeneration) {
       reviewLoading = false;
       reviewLoaded = true;
     }
   }
 }

 $: reviewCategoryCounts = {
   enquiry: reviewItems.filter(item => item.category === 'enquiry').length,
   application: reviewItems.filter(item => item.category === 'application').length,
   knowledge: reviewItems.filter(item => item.category === 'knowledge').length,
   chat: reviewItems.filter(item => item.category === 'chat').length
 };
 $: activeReviewCategories = ([
   { id: 'enquiry' as const, label: 'Enquiries', count: reviewCategoryCounts.enquiry },
   { id: 'application' as const, label: 'Applications', count: reviewCategoryCounts.application },
   { id: 'knowledge' as const, label: 'Knowledge', count: reviewCategoryCounts.knowledge },
   { id: 'chat' as const, label: 'Live chats', count: reviewCategoryCounts.chat }
 ]).filter(cat => cat.count > 0);
 $: filteredReviewItems = reviewFilter === 'all' ? reviewItems : reviewItems.filter(item => item.category === reviewFilter);
 $: visibleReviewItems = reviewExpanded ? filteredReviewItems : filteredReviewItems.slice(0, 6);

 async function readSetup(path: string) {
   const response = await fetch(`${apiPrefix}/admin/api/${path}?tenant=${encodeURIComponent(tenant)}`, {
     credentials: 'same-origin',
     cache: 'no-store',
     signal: setupController.signal
   });
   if (!response.ok) return null;
   return response.json();
 }

 onMount(async () => {
   void loadReviewQueue();
   if (!may('business_settings.read') && !may('offerings.read')) {
     checklistLoaded = true;
     return;
   }
   try {
     const [profileRes, faqRes, catalogRes, widgetRes] = await Promise.all([
       may('business_settings.read') ? readSetup('profile').catch(() => null) : Promise.resolve(null),
       may('business_settings.read') ? readSetup('faq').catch(() => null) : Promise.resolve(null),
       may('offerings.read') ? readSetup('catalog').catch(() => null) : Promise.resolve(null),
       may('business_settings.read') ? readSetup('widget').catch(() => null) : Promise.resolve(null)
     ]);
     if (setupController.signal.aborted) return;
     if (profileRes && typeof profileRes === 'object') {
       const hasName = Boolean(String(profileRes.name || '').trim());
       const hasContext = Boolean(String(profileRes.about || profileRes.email || profileRes.phone || profileRes.website || '').trim());
       profileDone = hasName && hasContext;
     }
     const faqCount = Array.isArray(faqRes) ? faqRes.filter(item => item && String(item.q || '').trim() && String(item.a || '').trim()).length : null;
     const catalogCount = catalogRes && Array.isArray(catalogRes.categories)
       ? catalogRes.categories.reduce((sum: number, cat: {items?: unknown[]}) => sum + (Array.isArray(cat?.items) ? cat.items.length : 0), 0)
       : null;
     if (faqCount !== null || catalogCount !== null) {
       knowledgeDone = (faqCount ?? 0) > 0 || (catalogCount ?? 0) > 0;
     }
     if (widgetRes && typeof widgetRes === 'object' && widgetRes.widget && typeof widgetRes.widget === 'object') {
       const w = widgetRes.widget as Record<string, unknown>;
       widgetStyleDone = Boolean(String(w.chat_title || '').trim() || String(w.greeting || '').trim() || String(w.assistant_name || '').trim());
       originsDone = Array.isArray(w.allowed_origins) && w.allowed_origins.length > 0;
     }
   } finally {
     if (!setupController.signal.aborted) checklistLoaded = true;
   }
 });

 onDestroy(() => setupController.abort());
 onDestroy(() => reviewController?.abort());

 $: testedDone = activityReady ? (insights.kpis.inbound > 0 || insights.kpis.sessions > 0) : false;
 $: showSetupChecklist = may('business_settings.read');
 $: setupSteps = ((): SetupStep[] => {
   if (!showSetupChecklist) return [];
   const steps: SetupStep[] = [
     {
       id: 'details',
       title: 'Business details',
       detail: 'Add your business name, summary and customer contact details.',
       href: sectionHref(base, 'profile', tenant),
       action: profileDone ? 'Edit details' : 'Add details',
       state: profileDone === true ? 'done' : profileDone === false ? 'attention' : 'ready'
     },
     {
       id: 'knowledge',
       title: 'Knowledge & FAQs',
       detail: 'Save the products, prices and answers your assistant should rely on.',
       href: sectionHref(base, 'faqs', tenant),
       action: knowledgeDone ? 'Manage FAQs' : 'Add answers',
       state: knowledgeDone === true ? 'done' : knowledgeDone === false ? 'attention' : 'ready'
     },
     {
       id: 'style',
       title: 'Widget style',
       detail: 'Choose colours, welcome message and branding for your website chat.',
       href: workspaceHref(base, 'channels', 'website', tenant),
       action: widgetStyleDone ? 'Customise' : 'Choose style',
       state: (widgetStyleDone === true || configured === true) ? 'done' : 'ready',
       reload: true
     },
     {
       id: 'test',
       title: 'Test reply',
       detail: 'Try real customer questions privately before visitors see the chat.',
       href: workspaceHref(base, 'channels', 'website', tenant, 'test'),
       action: 'Test assistant',
       state: testedDone ? 'done' : 'ready',
       reload: true
     },
     {
       id: 'install',
       title: 'Website install',
       detail: 'Approve your website address and copy the chat snippet onto your site.',
       href: !active && activation
         ? sectionHref(base, activation.status === 'awaiting_business_approval' ? 'application' : 'subscription', tenant)
         : workspaceHref(base, 'channels', 'website', tenant, 'install'),
       action: !active && activation ? 'Finish activation' : originsDone ? 'View snippet' : 'Install on site',
       state: !active && activation ? 'attention' : originsDone === true ? 'done' : originsDone === false ? 'attention' : 'ready',
       reload: active || !activation
     }
   ];
   return steps;
 })();
 $: completedSteps = setupSteps.filter(step => step.state === 'done').length;
 $: nextStepId = setupSteps.find(step => step.state !== 'done')?.id || '';
 $: allStepsDone = checklistLoaded && setupSteps.length > 0 && completedSteps === setupSteps.length;

 $: tasks=[
   ...(activation&&!active?[{label:activation.status==='awaiting_business_approval'?'Review your business application':'Review activation requirements',section:activation.status==='awaiting_business_approval'?'application':'subscription',hint:'Confirm your plan and activation status to go live.'}]:[]),
 ];
 $: primaryHref = !active
   ? sectionHref(base, activation?.status==='awaiting_business_approval' ? 'application' : 'subscription', tenant)
   : workspaceHref(base, 'channels', 'website', tenant, 'test');
 $: primaryLabel = !active ? 'Finish activation' : 'Test your assistant';
</script>

<section class="welcome-field" aria-labelledby="home-welcome-title">
 <div class="welcome-copy">
  <span class="readiness-pill" class:ready={active}>
   <span class="dot" aria-hidden="true"></span>
   {$t(activation?(active?'Live and ready':'Activation pending'):'Checking status')}
  </span>
  <h2 id="home-welcome-title">{$t('Welcome back, {name}',{name})}</h2>
  <p>{$t(active?'Answers come from your saved business information.':'Finish these steps to start answering customers.')}</p>
 </div>
 <div class="welcome-actions">
  {#if may('business_settings.read') || !active}
   <a class="cta-signal" href={primaryHref} data-sveltekit-reload={active || undefined}>{$t(primaryLabel)}</a>
  {/if}
  {#if active && canDraft && knowledgeDone === false}
   <a class="cta-outline" href={sectionHref(base,'data-sources',tenant)}>{$t('Start with a website and price list')}</a>
  {:else if may('offerings.read')}
   <a class="cta-outline" href={sectionHref(base,'catalog',tenant)}>{$t('Update products & prices')}</a>
  {/if}
 </div>
 </section>

{#if canSeeReviewQueue}
 <section class="review-panel" aria-labelledby="home-review-title" aria-busy={reviewLoading}>
  <header class="review-head">
   <div class="review-head-copy">
    <div class="review-title-row">
     <h3 id="home-review-title">{$t('Flagged for review')}</h3>
     {#if reviewLoaded}
      <span class="review-count-pill" class:has-items={reviewItems.length > 0} aria-live="polite">
       {reviewItems.length > 0 ? `${reviewItems.length} to review` : 'All clear'}
      </span>
     {/if}
    </div>
    <p>{$t(reviewItems.length > 0
      ? 'Customer enquiries, applications, live chats and knowledge checks waiting for your decision.'
      : 'Enquiries, knowledge checks and handoffs that need a person appear here automatically.')}</p>
   </div>
   <button class="review-refresh" type="button" disabled={reviewLoading} on:click={loadReviewQueue}>
    {$t(reviewLoading ? 'Checking…' : 'Refresh')}
   </button>
  </header>

  {#if activeReviewCategories.length > 1}
   <div class="review-filters" role="group" aria-label={$t('Filter flagged items')}>
    <button type="button" class:active={reviewFilter === 'all'} aria-pressed={reviewFilter === 'all'} on:click={() => { reviewFilter = 'all'; reviewExpanded = false; }}>
     {$t('All')} <span>{reviewItems.length}</span>
    </button>
    {#each activeReviewCategories as cat}
     <button type="button" class:active={reviewFilter === cat.id} aria-pressed={reviewFilter === cat.id} on:click={() => { reviewFilter = cat.id; reviewExpanded = false; }}>
      {$t(cat.label)} <span>{cat.count}</span>
     </button>
    {/each}
   </div>
  {/if}

  {#if reviewLoading && !reviewLoaded}
   <div class="review-skeleton" aria-hidden="true">
    <div class="skel-row"><span class="skel-icon"></span><div class="skel-lines"><span class="skel-line wide"></span><span class="skel-line"></span></div><span class="skel-btn"></span></div>
    <div class="skel-row"><span class="skel-icon"></span><div class="skel-lines"><span class="skel-line wide"></span><span class="skel-line"></span></div><span class="skel-btn"></span></div>
   </div>
  {:else if filteredReviewItems.length > 0}
   <ul class="review-list">
    {#each visibleReviewItems as item (item.id)}
     <li class="review-row">
      <span class="review-icon" data-tone={item.tone} aria-hidden="true">
       {#if item.category === 'application'}
        <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><path d="M9 5H7a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V7a2 2 0 0 0-2-2h-2"/><rect x="9" y="3" width="6" height="4" rx="1"/><path d="M9 12h6M9 16h4"/></svg>
       {:else if item.category === 'knowledge'}
        <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M12 8v5M12 16h.01"/></svg>
       {:else if item.category === 'chat'}
        <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><path d="M21 11.5a8.5 8.5 0 0 1-12.6 7.4L3 20l1.2-5.1A8.5 8.5 0 1 1 21 11.5Z"/></svg>
       {:else}
        <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="5" width="18" height="14" rx="2"/><path d="m4 7 8 6 8-6"/></svg>
       {/if}
      </span>
      <div class="review-body">
       <div class="review-row-head">
        <strong>{item.title}</strong>
        <span class="review-badge" data-tone={item.tone}>{item.badge}</span>
       </div>
       <p class="review-detail">{item.detail}</p>
       {#if item.meta}<span class="review-meta">{item.meta}</span>{/if}
      </div>
      <a class="review-action" href={item.href} data-sveltekit-reload={item.reload || undefined}>{$t(item.action)} <span aria-hidden="true">→</span></a>
     </li>
    {/each}
   </ul>
   {#if filteredReviewItems.length > 6}
    <div class="review-foot">
     <button type="button" class="review-toggle" on:click={() => { reviewExpanded = !reviewExpanded; }}>
      {reviewExpanded ? $t('Show fewer') : `Show all ${filteredReviewItems.length} flagged items`}
     </button>
    </div>
   {/if}
  {:else}
   <div class="review-empty">
    <p>{$t(reviewPartialError ? 'Some review queues could not be reached right now. Refresh to check again.' : 'Nothing is flagged for review right now.')}</p>
    <div class="review-empty-links">
     {#if canSeeOperations}
      <a href={workspaceHref(base,'channels','email',tenant,'review')}>{$t('Email queue')}</a>
      <a href={workspaceHref(base,'channels','phone',tenant,'review')}>{$t('Phone queue')}</a>
     {/if}
     {#if canSeeApplications}
      <a href={workspaceHref(base,'platform','applications',tenant)}>{$t('Applications')}</a>
     {/if}
     {#if canSeeTakeovers}
      <a href={sectionHref(base,'conversations',tenant)}>{$t('Conversations')}</a>
     {/if}
    </div>
   </div>
  {/if}
 </section>
{/if}

{#if showSetupChecklist}
 {#if allStepsDone}
  <details class="setup-checklist setup-complete">
   <summary>
    <span class="setup-summary-copy">
     <strong>{$t('Setup checklist')}</strong>
     <span class="status-pill done">{completedSteps} / {setupSteps.length} {$t('Done')}</span>
    </span>
    <span class="setup-summary-hint">{$t('Review setup steps')}</span>
   </summary>
   <ol class="checklist-rows">
    {#each setupSteps as step, idx}
     <li class="checklist-row" data-state={step.state}>
      <span class="step-index done" aria-hidden="true">
       <svg viewBox="0 0 16 16" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M3.2 8.4 6.5 11.7 13 4.8"/></svg>
      </span>
      <div class="step-body">
       <div class="step-title-row">
        <strong>{step.title}</strong>
        <span class="status-pill done">{$t('Done')}</span>
       </div>
       <p>{step.detail}</p>
      </div>
      <a class="step-action" href={step.href} data-sveltekit-reload={step.reload || undefined}>{step.action}</a>
     </li>
    {/each}
   </ol>
  </details>
 {:else}
  <section class="setup-checklist" aria-labelledby="setup-checklist-title">
   <header class="checklist-head">
    <div>
     <h3 id="setup-checklist-title">{$t('Guided setup')}</h3>
     <p>{$t('Follow these five steps in order to configure, test and install your assistant.')}</p>
    </div>
    {#if checklistLoaded}
     <span class="progress-badge" aria-live="polite">{completedSteps} of {setupSteps.length} done</span>
    {/if}
   </header>
   <ol class="checklist-rows">
    {#each setupSteps as step, idx}
     {@const isNext = step.id === nextStepId}
     <li class="checklist-row" class:is-next={isNext} data-state={step.state}>
      <span class="step-index" class:done={step.state === 'done'} class:current={isNext} aria-hidden="true">
       {#if step.state === 'done'}
        <svg viewBox="0 0 16 16" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M3.2 8.4 6.5 11.7 13 4.8"/></svg>
       {:else}
        {idx + 1}
       {/if}
      </span>
      <div class="step-body">
       <div class="step-title-row">
        <strong>{step.title}</strong>
        <span class="status-pill" class:done={step.state === 'done'} class:attention={step.state === 'attention'} class:ready={step.state === 'ready'}>
         {step.state === 'done' ? 'Done' : step.state === 'attention' ? 'Needs attention' : 'Ready'}
        </span>
       </div>
       <p>{step.detail}</p>
      </div>
      <a class="step-action" class:primary-step={isNext} href={step.href} data-sveltekit-reload={step.reload || undefined}>{step.action}</a>
     </li>
    {/each}
   </ol>
  </section>
 {/if}
{/if}

{#if may('business_settings.read') || may('integrations.read')}
<section class="channels-strip" aria-label={$t('Customer channels')}>
 <header class="strip-head">
  <h3>{$t('Customer channels')}</h3>
  <a href={workspaceHref(base,'channels','overview',tenant)}>{$t('Status and testing')} →</a>
 </header>
 <div class="channel-grid">
  {#if may('business_settings.read')}
   <a class="channel-row" href={workspaceHref(base,'channels','website',tenant)} data-sveltekit-reload>
    <span class="ch-icon" aria-hidden="true"><svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="3" y="4" width="18" height="14" rx="2"/><path d="M8 20h8M12 18v2"/></svg></span>
    <span class="ch-info"><strong>{$t('Website chat')}</strong></span>
    <span class="ch-go" aria-hidden="true">→</span>
   </a>
   <a class="channel-row" href={workspaceHref(base,'channels','email',tenant)}>
    <span class="ch-icon" aria-hidden="true"><svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="3" y="5" width="18" height="14" rx="2"/><path d="m4 7 8 6 8-6"/></svg></span>
    <span class="ch-info"><strong>{$t('Email')}</strong></span>
    <span class="ch-go" aria-hidden="true">→</span>
   </a>
  {/if}
  {#if may('integrations.read')}
   <a class="channel-row" href={sectionHref(base,'whatsapp-qr',tenant)}>
    <span class="ch-icon" aria-hidden="true"><svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M21 11.5a8.5 8.5 0 0 1-12.6 7.4L3 20l1.2-5.1A8.5 8.5 0 1 1 21 11.5Z"/></svg></span>
    <span class="ch-info"><strong>{$t('WhatsApp')}</strong></span>
    <span class="ch-go" aria-hidden="true">→</span>
   </a>
  {/if}
  {#if may('business_settings.read')}
   <a class="channel-row" href={workspaceHref(base,'channels','phone',tenant)}>
    <span class="ch-icon" aria-hidden="true"><svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M22 16.9v3a2 2 0 0 1-2.2 2 19.8 19.8 0 0 1-8.6-3.1 19.5 19.5 0 0 1-6-6A19.8 19.8 0 0 1 2.1 4.2 2 2 0 0 1 4.1 2h3a2 2 0 0 1 2 1.7c.1 1 .4 2 .7 2.8a2 2 0 0 1-.5 2.1L8 9.9a16 16 0 0 0 6 6l1.3-1.3a2 2 0 0 1 2.1-.5c.9.3 1.8.6 2.8.7a2 2 0 0 1 1.8 2.1Z"/></svg></span>
    <span class="ch-info"><strong class="ch-title-inline">{$t('Phone')} <span class="exp-pill">{$t('Experimental')}</span></strong></span>
    <span class="ch-go" aria-hidden="true">→</span>
   </a>
  {/if}
 </div>
</section>
{/if}

<div class="home-layout">
 <div class="home-main">
  {#if tasks.length}<section class="home-panel tasks"><header><h3>{$t('Next steps')}</h3><span>{$t('{count} to review',{count:tasks.length})}</span></header>{#each tasks as task}<a href={sectionHref(base,task.section,tenant)}><div><strong>{$t(task.label)}</strong><small>{$t(task.hint)}</small></div><span aria-hidden="true">→</span></a>{/each}</section>{/if}
  {#if analytics&&!activityReady}<section class="home-panel"><h3>{$t(activityLoading?'Loading activity…':'Activity is not available')}</h3><p>{$t('Recorded activity will appear when the report is available. Unavailable totals are not shown as zero.')}</p>{#if !activityLoading}<button type="button" on:click={refreshActivity}>{$t('Refresh')}</button>{/if}</section>{/if}
  {#if analytics && activityReady}<section class="overview-metrics" aria-label={$t('Activity in the last 7 days')}><div><span>{$t('Customer messages')}</span><strong>{insights.kpis.inbound}</strong><small>{$t('Last 7 days')}</small></div><div><span>{$t('Active leads')}</span><strong>{insights.sales_funnel.active}</strong><small>{$t('Current pipeline')}</small></div><div><span>{$t('Won leads')}</span><strong>{insights.sales_funnel.won}</strong><small>{$t('Recorded outcomes')}</small></div></section>{/if}
  {#if analytics && activityReady}
   <section class="home-panel"><header><div><h3>{$t('Channel activity')}</h3><p>{$t('Last 7 days')}</p></div><div class="activity-actions"><button type="button" on:click={refreshActivity}>{$t('Refresh')}</button><a href={sectionHref(base,'statistics',tenant)}>{$t('View statistics')} →</a></div></header>
    <div class="activity-grid">{#each insights.channelActivity as row}<div><strong>{$t(row.name)}</strong><b>{row.value===null?'—':row.value.toLocaleString()}</b><small>{$t(row.value===null?'Unavailable':row.detail)}</small>{#if row.secondary!==null}<small>{$t(row.secondaryLabel)} · {row.secondary.toLocaleString()}</small>{/if}</div>{/each}</div>
   </section>
  {/if}
  {#if analytics && activityReady}<section class="home-panel"><header><div><h3>{$t('Recent enquiries')}</h3></div><a href={sectionHref(base,'pipeline',tenant)}>{$t('View sales')} →</a></header><div class="enquiries">{#each insights.leads.slice(0,5) as lead}<a href={sectionHref(base,'pipeline',tenant)}><span class="person" aria-hidden="true">{(lead.name||'?').charAt(0).toUpperCase()}</span><div><strong>{lead.name||lead.phone||$t('Customer enquiry')}</strong><small>{new Date(lead.updated_utc).toLocaleDateString()}</small></div><span class="lead-status">{lead.status}</span></a>{:else}<div class="empty"><h4>{$t('Ready for your first enquiry')}</h4><p>{$t('Customer leads will appear here when contact details are shared with your assistant.')}</p></div>{/each}</div></section>{/if}
 </div>
 <aside class="home-side">
  {#if may('view_costs')}{#key tenant}<BillingOverview {tenant} compact canViewCosts {apiPrefix}/>{/key}{/if}
  {#if may('business_settings.read') && may('customers.read')}
   <section class="home-panel tasks" aria-label={$t('Review enquiries')}>
    <header><h3>{$t('Review enquiries')}</h3></header>
    <a href={workspaceHref(base,'channels','email',tenant,'review')}><span>{$t('Review email enquiries')}</span><span aria-hidden="true">→</span></a>
    <a href={workspaceHref(base,'channels','phone',tenant,'review')}><span>{$t('Review phone enquiries')}</span><span aria-hidden="true">→</span></a>
   </section>
  {/if}
  {#if may('business_settings.read')}<section class="home-panel tasks"><header><h3>{$t(active?'Keep it accurate':'Before going live')}</h3></header><a href={sectionHref(base,'profile',tenant)}><span>{$t('Check prices, policies and contact details')}</span><span aria-hidden="true">→</span></a><a href={sectionHref(base,'faqs',tenant)}><span>{$t('Update an answer')}</span><span aria-hidden="true">→</span></a><a href={workspaceHref(base,'channels','overview',tenant)}><span>{$t('Test your channels')}</span><span aria-hidden="true">→</span></a></section>{/if}
 </aside>
</div>

<style>
 .welcome-field{display:flex;justify-content:space-between;align-items:flex-end;gap:24px;flex-wrap:wrap;padding-block:28px;padding-inline:30px;margin-block:0 24px;border-radius:var(--v7-radius-field);background:var(--v7-brand);color:var(--v7-on-brand)}
 .welcome-copy{max-width:58ch;display:grid;gap:10px}
 .welcome-copy h2{font-size:var(--v7-text-2xl);letter-spacing:-.03em;margin:0;font-weight:600;color:var(--v7-on-brand);text-wrap:balance}
 .welcome-copy p{font-size:var(--v7-text-sm);line-height:1.65;color:var(--v7-on-brand-muted);margin:0}
 .readiness-pill{display:inline-flex;align-items:center;gap:8px;width:fit-content;padding-block:5px;padding-inline:11px;border-radius:var(--v7-radius-pill);background:var(--v7-brand-deep);border:1px solid var(--v7-brand-line);font-size:var(--v7-text-xs);font-weight:600;color:var(--v7-on-brand)}
 .readiness-pill .dot{width:7px;height:7px;border-radius:50%;background:var(--v7-signal)}
 .readiness-pill.ready .dot{background:var(--v7-mint)}
 .welcome-actions{display:flex;gap:10px;flex-wrap:wrap;align-items:center}
 .cta-signal,.cta-outline{display:inline-flex;align-items:center;justify-content:center;min-height:44px;padding-block:10px;padding-inline:18px;border-radius:var(--v7-radius-control);font-size:var(--v7-text-sm);font-weight:650;text-decoration:none;transition:transform .14s var(--v7-ease-out),background-color .14s var(--v7-ease-out),border-color .14s var(--v7-ease-out)}
 .cta-signal{background:var(--v7-signal);color:var(--v7-on-signal)}
 .cta-signal:hover{background:var(--v7-signal-hover);transform:translateY(-1px)}
 .cta-outline{border:1px solid var(--v7-brand-line);color:var(--v7-on-brand);background:transparent}
 .cta-outline:hover{background:var(--v7-brand-deep);border-color:var(--v7-mint)}
 .cta-signal:focus-visible,.cta-outline:focus-visible{outline:3px solid var(--v7-signal);outline-offset:3px}

 .review-panel{margin-block-end:24px;border:1px solid var(--v7-line);border-radius:var(--v7-radius-panel);background:var(--v7-surface);overflow:hidden}
 .review-head{display:flex;justify-content:space-between;align-items:flex-start;gap:16px;flex-wrap:wrap;padding-block:20px 16px;padding-inline:24px;border-block-end:1px solid var(--v7-line)}
 .review-head-copy{display:grid;gap:4px;min-width:0}
 .review-title-row{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
 .review-head h3{margin:0;font-size:var(--v7-text-lg);font-weight:600;letter-spacing:-.02em;color:var(--v7-ink)}
 .review-head p{margin:0;font-size:var(--v7-text-sm);color:var(--v7-muted);line-height:1.55;max-width:64ch}
 .review-count-pill{display:inline-flex;align-items:center;padding-block:3px;padding-inline:10px;border-radius:var(--v7-radius-pill);font-size:var(--v7-text-xs);font-weight:650;font-variant-numeric:tabular-nums;background:var(--v7-mint-soft);border:1px solid var(--v7-mint-line);color:var(--v7-on-mint)}
 .review-count-pill.has-items{background:var(--v7-warning-soft);border-color:var(--v7-warning-line);color:var(--v7-warning-ink)}
 .review-refresh{display:inline-flex;align-items:center;justify-content:center;min-height:44px;padding-block:8px;padding-inline:14px;border:1px solid var(--v7-control-line);border-radius:var(--v7-radius-control);background:var(--v7-surface);color:var(--v7-ink);font-size:var(--v7-text-xs);font-weight:600;cursor:pointer;transition:background-color .15s var(--v7-ease-out),border-color .15s var(--v7-ease-out)}
 .review-refresh:hover:not(:disabled){background:var(--v7-soft);border-color:var(--v7-accent)}

 .review-filters{display:flex;flex-wrap:wrap;gap:8px;padding-block:12px;padding-inline:24px;border-block-end:1px solid var(--v7-line);background:var(--v7-canvas)}
 .review-filters button{display:inline-flex;align-items:center;gap:6px;min-height:36px;padding-block:6px;padding-inline:12px;border:1px solid var(--v7-line);border-radius:var(--v7-radius-pill);background:var(--v7-surface);color:var(--v7-ink-soft);font-size:var(--v7-text-xs);font-weight:600;cursor:pointer;transition:background-color .14s var(--v7-ease-out),border-color .14s var(--v7-ease-out),color .14s var(--v7-ease-out)}
 .review-filters button span{font-variant-numeric:tabular-nums;opacity:.85}
 .review-filters button:hover{border-color:var(--v7-accent);color:var(--v7-ink)}
 .review-filters button.active{background:var(--v7-mint-soft);border-color:var(--v7-mint-line);color:var(--v7-on-mint)}

 .review-list{list-style:none;margin:0;padding:0}
 .review-row{display:grid;grid-template-columns:auto minmax(0,1fr) auto;align-items:center;gap:12px 16px;padding-block:16px;padding-inline:24px;transition:background-color .14s var(--v7-ease-out)}
 .review-row + .review-row{border-block-start:1px solid var(--v7-line)}
 .review-row:hover{background:color-mix(in srgb,var(--v7-soft) 55%,var(--v7-surface))}
 .review-icon{display:grid;place-items:center;width:36px;height:36px;border-radius:var(--v7-radius-control);border:1px solid var(--v7-warning-line);background:var(--v7-warning-soft);color:var(--v7-warning-ink);flex:none}
 .review-icon[data-tone='danger']{border-color:color-mix(in srgb,var(--v7-danger) 35%,var(--v7-line));background:color-mix(in srgb,var(--v7-danger) 12%,var(--v7-surface));color:var(--v7-danger)}
 .review-body{min-width:0;display:grid;gap:4px}
 .review-row-head{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
 .review-row-head strong{font-size:var(--v7-text-sm);font-weight:650;color:var(--v7-ink);overflow-wrap:anywhere}
 .review-badge{display:inline-flex;align-items:center;padding-block:2px;padding-inline:9px;border-radius:var(--v7-radius-pill);font-size:var(--v7-text-xs);font-weight:600;line-height:1.45;border:1px solid var(--v7-warning-line);background:var(--v7-warning-soft);color:var(--v7-warning-ink)}
 .review-badge[data-tone='danger']{border-color:color-mix(in srgb,var(--v7-danger) 35%,var(--v7-line));background:color-mix(in srgb,var(--v7-danger) 12%,var(--v7-surface));color:var(--v7-danger)}
 .review-detail{margin:0;font-size:var(--v7-text-xs);line-height:1.55;color:var(--v7-ink-soft);max-width:68ch;overflow-wrap:anywhere}
 .review-meta{font-size:var(--v7-text-xs);color:var(--v7-muted);overflow-wrap:anywhere}
 .review-action{display:inline-flex;align-items:center;justify-content:center;gap:6px;min-height:44px;min-width:132px;padding-block:8px;padding-inline:14px;border:1px solid var(--v7-control-line);border-radius:var(--v7-radius-control);background:var(--v7-surface);color:var(--v7-ink);font-size:var(--v7-text-sm);font-weight:600;text-decoration:none;white-space:nowrap;transition:background-color .15s var(--v7-ease-out),border-color .15s var(--v7-ease-out),color .15s var(--v7-ease-out)}
 .review-action:hover{background:var(--v7-tint);border-color:var(--v7-accent);color:var(--v7-link)}

 .review-foot{padding-block:12px;padding-inline:24px;border-block-start:1px solid var(--v7-line);display:flex;justify-content:flex-start}
 .review-toggle{min-height:44px;padding-block:8px;padding-inline:14px;border:1px solid var(--v7-control-line);border-radius:var(--v7-radius-control);background:var(--v7-surface);color:var(--v7-link);font-size:var(--v7-text-xs);font-weight:650;cursor:pointer}
 .review-toggle:hover{background:var(--v7-soft);border-color:var(--v7-accent)}

 .review-empty{display:flex;align-items:center;justify-content:space-between;gap:12px 20px;flex-wrap:wrap;padding-block:16px;padding-inline:24px}
 .review-empty p{margin:0;font-size:var(--v7-text-sm);color:var(--v7-muted)}
 .review-empty-links{display:flex;align-items:center;gap:14px;flex-wrap:wrap}
 .review-empty-links a{display:inline-flex;align-items:center;min-height:44px;font-size:var(--v7-text-xs);font-weight:600;color:var(--v7-link);text-decoration:none}
 .review-empty-links a:hover{text-decoration:underline}

 .review-skeleton{padding-block:8px}
 .skel-row{display:grid;grid-template-columns:36px minmax(0,1fr) 124px;align-items:center;gap:16px;padding-block:14px;padding-inline:24px}
 .skel-row + .skel-row{border-block-start:1px solid var(--v7-line)}
 .skel-icon,.skel-line,.skel-btn{display:block;border-radius:var(--v7-radius-control);background:var(--v7-soft);animation:v7-skel 1.4s ease-in-out infinite}
 .skel-icon{width:36px;height:36px}
 .skel-lines{display:grid;gap:8px}
 .skel-line{height:12px;width:55%}
 .skel-line.wide{height:14px;width:78%}
 .skel-btn{height:38px;width:124px}
 @keyframes v7-skel{0%,100%{opacity:.55}50%{opacity:1}}

 .setup-checklist{margin-block-end:24px;border:1px solid var(--v7-line);border-radius:var(--v7-radius-panel);background:var(--v7-surface);overflow:hidden}
 .checklist-head{display:flex;justify-content:space-between;align-items:flex-start;gap:16px;flex-wrap:wrap;padding-block:20px 16px;padding-inline:24px;border-block-end:1px solid var(--v7-line)}
 .checklist-head h3{margin:0;font-size:var(--v7-text-lg);font-weight:600;letter-spacing:-.02em;color:var(--v7-ink)}
 .checklist-head p{margin-block:4px 0;font-size:var(--v7-text-sm);color:var(--v7-muted);line-height:1.55;max-width:60ch}
 .progress-badge{display:inline-flex;align-items:center;padding-block:5px;padding-inline:12px;border-radius:var(--v7-radius-pill);background:var(--v7-mint-soft);border:1px solid var(--v7-mint-line);color:var(--v7-on-mint);font-size:var(--v7-text-xs);font-weight:650;font-variant-numeric:tabular-nums;white-space:nowrap}
 .setup-complete>summary{display:flex;align-items:center;justify-content:space-between;gap:16px;min-height:56px;padding-block:12px;padding-inline:24px;cursor:pointer;list-style:none}
 .setup-complete>summary::-webkit-details-marker{display:none}
 .setup-summary-copy{display:inline-flex;align-items:center;gap:12px;flex-wrap:wrap}
 .setup-summary-copy strong{font-size:var(--v7-text-md);font-weight:600;color:var(--v7-ink)}
 .setup-summary-hint{font-size:var(--v7-text-xs);font-weight:600;color:var(--v7-link)}
 .setup-complete[open]>summary{border-block-end:1px solid var(--v7-line)}

 .checklist-rows{list-style:none;margin:0;padding:0}
 .checklist-row{display:grid;grid-template-columns:auto minmax(0,1fr) auto;align-items:center;gap:12px 16px;padding-block:16px;padding-inline:24px;transition:background-color .14s var(--v7-ease-out)}
 .checklist-row + .checklist-row{border-block-start:1px solid var(--v7-line)}
 .checklist-row.is-next{background:color-mix(in srgb,var(--v7-mint-soft) 45%,var(--v7-surface))}
 .step-index{display:grid;place-items:center;width:30px;height:30px;border-radius:50%;border:1.5px solid var(--v7-control-line);background:var(--v7-surface);color:var(--v7-ink-soft);font-size:var(--v7-text-xs);font-weight:700;font-variant-numeric:tabular-nums;flex:none}
 .step-index.done{background:var(--v7-accent);border-color:var(--v7-accent);color:#fff}
 .step-index.current{border-color:var(--v7-accent);background:var(--v7-mint-soft);color:var(--v7-on-mint)}
 .step-body{min-width:0;display:grid;gap:4px}
 .step-title-row{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
 .step-title-row strong{font-size:var(--v7-text-sm);font-weight:650;color:var(--v7-ink)}
 .step-body p{margin:0;font-size:var(--v7-text-xs);line-height:1.55;color:var(--v7-muted);max-width:62ch}

 .status-pill{display:inline-flex;align-items:center;padding-block:2px;padding-inline:9px;border-radius:var(--v7-radius-pill);font-size:var(--v7-text-xs);font-weight:600;line-height:1.45;border:1px solid transparent}
 .status-pill.done{background:var(--v7-mint-soft);border-color:var(--v7-mint-line);color:var(--v7-on-mint)}
 .status-pill.ready{background:var(--v7-soft);border-color:var(--v7-line);color:var(--v7-ink-soft)}
 .status-pill.attention{background:var(--v7-warning-soft);border-color:var(--v7-warning-line);color:var(--v7-warning-ink)}

 .step-action{display:inline-flex;align-items:center;justify-content:center;min-height:44px;min-width:132px;padding-block:8px;padding-inline:16px;border:1px solid var(--v7-control-line);border-radius:var(--v7-radius-control);background:var(--v7-surface);color:var(--v7-ink);font-size:var(--v7-text-sm);font-weight:600;text-decoration:none;white-space:nowrap;transition:background-color .15s var(--v7-ease-out),border-color .15s var(--v7-ease-out),color .15s var(--v7-ease-out)}
 .step-action:hover{background:var(--v7-soft);border-color:var(--v7-accent)}
 .step-action.primary-step{background:var(--v7-accent);border-color:var(--v7-accent);color:#fff}
 .step-action.primary-step:hover{background:color-mix(in srgb,var(--v7-accent) 84%,var(--v7-brand-deep));border-color:color-mix(in srgb,var(--v7-accent) 84%,var(--v7-brand-deep))}

 .channels-strip{margin-block-end:24px;padding-block:20px;padding-inline:24px;border:1px solid var(--v7-line);border-radius:var(--v7-radius-panel);background:var(--v7-surface)}
 .strip-head{display:flex;justify-content:space-between;align-items:baseline;gap:12px;flex-wrap:wrap;margin-block-end:14px}
 .strip-head h3{margin:0;font-size:var(--v7-text-md);font-weight:600;letter-spacing:-.02em}
 .strip-head a{display:inline-flex;align-items:center;min-height:36px;color:var(--v7-link);font-size:var(--v7-text-sm);font-weight:600;text-decoration:none}
 .strip-head a:hover{text-decoration:underline}
 .channel-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:10px}
 .channel-row{display:flex;align-items:center;gap:12px;padding-block:13px;padding-inline:14px;border:1px solid var(--v7-line);border-radius:var(--v7-radius-control);background:var(--v7-canvas);color:var(--v7-ink);text-decoration:none;min-height:56px;transition:border-color .14s var(--v7-ease-out),background-color .14s var(--v7-ease-out)}
 .channel-row:hover{border-color:var(--v7-accent);background:var(--v7-tint)}
 .ch-icon{width:36px;height:36px;border-radius:var(--v7-radius-control);display:grid;place-items:center;background:var(--v7-surface);border:1px solid var(--v7-line);color:var(--v7-link);flex:none}
 .ch-info{display:grid;gap:3px;min-width:0}
 .ch-info strong{font-size:var(--v7-text-sm);font-weight:600}
 .ch-title-inline{display:inline-flex;align-items:center;gap:7px;flex-wrap:wrap}
 .ch-go{margin-inline-start:auto;color:var(--v7-link);font-weight:600}
 .exp-pill{display:inline-flex;align-items:center;padding-block:2px;padding-inline:8px;border-radius:var(--v7-radius-pill);background:var(--v7-warning-soft);border:1px solid var(--v7-warning-line);color:var(--v7-warning-ink);font-size:var(--v7-text-xs);font-weight:600}

 .activity-actions{display:flex;align-items:center;gap:12px;flex-wrap:wrap}
 .home-panel button{background:var(--v7-surface);color:var(--v7-ink);border:1px solid var(--v7-control-line);border-radius:var(--v7-radius-control);padding-block:8px;padding-inline:14px;cursor:pointer;font-size:var(--v7-text-xs);font-weight:600;min-height:44px}
 .home-panel button:hover{background:var(--v7-soft);border-color:var(--v7-accent)}
 .activity-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(120px,1fr));gap:16px}
 .activity-grid>div{border-inline-start:1px solid var(--v7-line);padding-inline-start:14px;display:grid;gap:6px}
 .activity-grid strong,.activity-grid small{font-size:var(--v7-text-xs)}
 .activity-grid b{font-size:var(--v7-text-xl);font-variant-numeric:tabular-nums;color:var(--v7-ink)}
 .activity-grid small{color:var(--v7-muted)}

 .home-layout{display:grid;grid-template-columns:minmax(0,1.9fr) minmax(260px,1fr);gap:24px}
 .home-main,.home-side{display:flex;flex-direction:column;gap:20px;min-width:0}
 .overview-metrics{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px}
 .overview-metrics>div{background:var(--v7-surface);border:1px solid var(--v7-line);border-radius:var(--v7-radius-panel);padding:20px;display:grid;gap:8px}
 .overview-metrics span{font-size:var(--v7-text-xs);color:var(--v7-muted);font-weight:500}
 .overview-metrics strong{font-size:var(--v7-text-figure);letter-spacing:-.04em;font-weight:600;font-variant-numeric:tabular-nums;color:var(--v7-ink)}
 .overview-metrics small{font-size:var(--v7-text-xs);color:var(--v7-muted)}
 .home-panel{border:1px solid var(--v7-line);background:var(--v7-surface);border-radius:var(--v7-radius-panel);padding-block:22px;padding-inline:24px;min-width:0}
 .home-panel header{display:flex;justify-content:space-between;align-items:center;gap:16px;margin-block-end:14px}
 .home-panel h3{font-size:var(--v7-text-md);font-weight:600;letter-spacing:-.02em;margin:0}
 .home-panel p{color:var(--v7-muted);font-size:var(--v7-text-xs);line-height:1.65;margin-block:6px 0}
 .home-panel a{color:var(--v7-link);text-decoration:none;font-size:var(--v7-text-xs);font-weight:600;min-height:44px}
 .home-panel a:hover{text-decoration:underline}
 .home-panel header>a{display:flex;align-items:center;white-space:nowrap}
 .tasks header>span{font-size:var(--v7-text-xs);color:var(--v7-muted)}
 .tasks>a{display:flex;justify-content:space-between;align-items:center;gap:12px;border-block-start:1px solid var(--v7-line);padding-block:12px;color:var(--v7-ink);font-size:var(--v7-text-sm);font-weight:500;text-decoration:none}
 .tasks>a:hover{color:var(--v7-link);text-decoration:none}
 .tasks>a>div{display:grid;gap:3px}
 .tasks>a small{color:var(--v7-muted);font-weight:400;font-size:var(--v7-text-xs)}
 .enquiries>a{display:flex;align-items:center;gap:12px;padding-block:14px;border-block-start:1px solid var(--v7-line);color:var(--v7-ink);text-decoration:none}
 .enquiries>a:hover{color:var(--v7-link)}
 .person{display:grid;place-items:center;background:var(--v7-mint-soft);color:var(--v7-on-mint);border-radius:var(--v7-radius-control);width:36px;height:36px;font-size:var(--v7-text-sm);font-weight:650;flex:none}
 .enquiries a>div{display:grid;gap:4px}
 .enquiries small{color:var(--v7-muted);font-size:var(--v7-text-xs);font-weight:400}
 .lead-status{margin-inline-start:auto;font-size:var(--v7-text-xs);font-weight:600;border-radius:var(--v7-radius-pill);padding-block:4px;padding-inline:10px;background:var(--v7-soft);color:var(--v7-ink-soft);border:1px solid var(--v7-line)}
 .empty{text-align:center;padding-block:24px;padding-inline:12px}
 .empty h4{margin:0;font-size:var(--v7-text-sm);color:var(--v7-ink)}
 a:focus-visible,button:focus-visible,summary:focus-visible{outline:3px solid var(--v7-focus);outline-offset:2px}
 @media(prefers-reduced-motion:reduce){.cta-signal,.cta-outline,.channel-row,.step-action,.checklist-row,.review-row,.review-action,.review-refresh,.review-filters button{transition:none}.cta-signal:hover{transform:none}.skel-icon,.skel-line,.skel-btn{animation:none}}
 @media(max-width:1100px){.home-layout{grid-template-columns:1fr}.home-side{display:grid;grid-template-columns:repeat(2,minmax(0,1fr))}}
 @media(max-width:720px){.checklist-row,.review-row{grid-template-columns:auto minmax(0,1fr);padding-inline:18px}.step-action,.review-action{grid-column:1/-1;width:100%}.checklist-head,.setup-complete>summary,.review-head,.review-filters,.review-empty,.review-foot,.skel-row{padding-inline:18px}.skel-row{grid-template-columns:36px minmax(0,1fr)}.skel-btn{display:none}}
 @media(max-width:600px){.welcome-field{padding-block:22px;padding-inline:20px}.home-layout,.home-main,.home-side{gap:16px}.home-side{grid-template-columns:1fr}.overview-metrics{gap:8px}.overview-metrics>div{padding-block:14px;padding-inline:12px}.overview-metrics strong{font-size:var(--v7-text-2xl)}.home-panel,.channels-strip{padding:18px}}
</style>
