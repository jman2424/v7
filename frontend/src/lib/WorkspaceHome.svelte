<script lang="ts">
 import type {HomeChannelActivity} from './statisticsTypes';
 import {t} from './i18n';
 import {base} from './consoleBase';
 import {sectionHref,workspaceHref} from './workspaceArchitecture';
 import BillingOverview from './BillingOverview.svelte';
 export let tenant:string;
 export let name:string;
 export let activation:{active:boolean;status:string}|null;
 export let configured:boolean|null=null;
 export let canManageChannels=false;
 export let activityReady=false,activityLoading=false;
 export let permissions:string[]=[];
 export let apiPrefix='';
 export let refreshActivity:()=>void;
 export let insights:{channelActivity:HomeChannelActivity[];receipts:{sent:number;read:number;delivered:number;failed:number}|null;billingChecks:number|null;
   kpis:{inbound:number;sessions:number;leads:number;fallbacks:number};
   sales_funnel:{active:number;open:number;qualified:number;lost:number;won:number;handoffs:number};leads:{lead_id:string;name?:string|null;phone?:string|null;status:string;updated_utc:string}[]};
 const may=(permission:string)=>permissions.includes(permission);
 $: analytics=permissions.includes('analytics.read');
 $: active=activation?.active===true;
 $: ready=analytics&&activityReady;
 $: funnel=insights.sales_funnel;
 $: closed=funnel.won+funnel.lost;
 let averageSale:number|undefined;
 const currency=new Intl.NumberFormat('en-GB',{style:'currency',currency:'GBP',maximumFractionDigits:2});
 $: pipelineEstimate=averageSale && averageSale>0 && averageSale<=1000000
   ? currency.format(Math.round(averageSale*100)*funnel.qualified/100) : '';
 $: receipt=insights.receipts;
 $: pending=Object.fromEntries(insights.channelActivity.map(row=>[row.name,row.secondary??0]));
 $: attention=ready?[
   {label:'Review emails',count:pending.Email,section:'email',allowed:canManageChannels&&may('business_settings.write')&&may('customers.read')},
   {label:'Review calls',count:pending.Phone,section:'phone',allowed:canManageChannels&&may('business_settings.write')&&may('customers.read')},
   {label:'Check failed WhatsApp deliveries',count:receipt?.failed??0,section:'whatsapp-qr',allowed:may('integrations.read')},
   {label:'Follow up qualified leads',count:funnel.qualified,section:'pipeline',allowed:may('customers.read')},
   {label:'Review unanswered questions',count:insights.kpis.fallbacks,section:'conversations',allowed:may('conversations.read')},
   {label:'Review AI payment discrepancies or disputes',count:insights.billingChecks??0,section:'budget',allowed:may('view_costs')},
 ].filter(row=>row.allowed&&row.count>0):[];
 $: tasks=[
   ...(configured===false&&may('business_settings.read')?[{label:'Set up your website assistant',section:'website',hint:'Add your embed snippet and check your welcome message.'}]:[]),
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
   {$t(activation?(active?'Workspace active':'Activation pending'):'Checking status')}
  </span>
  <h2 id="home-welcome-title">{$t('Welcome back, {name}',{name})}</h2>
  <p>{$t('Manage your saved knowledge, connect customer channels, and track enquiries from one workspace.')}</p>
 </div>
 <div class="welcome-actions">
  {#if may('business_settings.read') || !active}
   <a class="cta-signal" href={primaryHref}>{$t(primaryLabel)}</a>
  {/if}
  {#if may('offerings.read')}
   <a class="cta-outline" href={sectionHref(base,'catalog',tenant)}>{$t('Update products & prices')}</a>
  {/if}
 </div>
</section>

{#if attention.length}
 <section class="home-panel attention" aria-label="Needs your attention">
  <header><h3>Needs your attention</h3><small>Last 7 days · Leads and billing show current totals</small></header>
  <div class="attention-grid">
   {#each attention as item}
    <a href={item.section==='email'||item.section==='phone'
       ? workspaceHref(base,'channels',item.section,tenant,'review')
       : sectionHref(base,item.section,tenant)}><b>{item.count.toLocaleString()}</b><span>{item.label}</span><span aria-hidden="true">→</span></a>
   {/each}
  </div>
 </section>
{/if}
{#if may('business_settings.read') || may('integrations.read')}
<section class="channels-strip" aria-label={$t('Customer channels')}>
 <header class="strip-head">
  <h3>{$t('Customer channels')}</h3>
  <span class="strip-sub">{$t('Connect each channel with step-by-step interactive guides')}</span>
 </header>
 <div class="channel-grid">
  {#if may('business_settings.read')}
   <a class="channel-row" href={workspaceHref(base,'channels','website',tenant)}>
    <span class="ch-icon" aria-hidden="true"><svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="3" y="4" width="18" height="14" rx="2"/><path d="M8 20h8M12 18v2"/></svg></span>
    <span class="ch-info"><strong>{$t('Website chat')}</strong><small>{$t('Starter, Business & Scale · No phone number needed')}</small></span>
    <span class="ch-go" aria-hidden="true">→</span>
   </a>
   <a class="channel-row" href={workspaceHref(base,'channels','email',tenant)}>
    <span class="ch-icon" aria-hidden="true"><svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="3" y="5" width="18" height="14" rx="2"/><path d="m4 7 8 6 8-6"/></svg></span>
    <span class="ch-info"><strong>{$t('Email assistant')}</strong><small>{$t('Business & Scale · No phone number needed')}</small></span>
    <span class="ch-go" aria-hidden="true">→</span>
   </a>
  {/if}
  {#if may('integrations.read')}
   <a class="channel-row" href={sectionHref(base,'whatsapp-qr',tenant)}>
    <span class="ch-icon" aria-hidden="true"><svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M21 11.5a8.5 8.5 0 0 1-12.6 7.4L3 20l1.2-5.1A8.5 8.5 0 1 1 21 11.5Z"/></svg></span>
    <span class="ch-info"><strong>{$t('WhatsApp · Meta & Twilio')}</strong><small>{$t('Business & Scale · Requires your business number')}</small></span>
    <span class="ch-go" aria-hidden="true">→</span>
   </a>
  {/if}
  {#if may('business_settings.read')}
   <a class="channel-row" href={workspaceHref(base,'channels','phone',tenant)}>
    <span class="ch-icon" aria-hidden="true"><svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M22 16.9v3a2 2 0 0 1-2.2 2 19.8 19.8 0 0 1-8.6-3.1 19.5 19.5 0 0 1-6-6A19.8 19.8 0 0 1 2.1 4.2 2 2 0 0 1 4.1 2h3a2 2 0 0 1 2 1.7c.1 1 .4 2 .7 2.8a2 2 0 0 1-.5 2.1L8 9.9a16 16 0 0 0 6 6l1.3-1.3a2 2 0 0 1 2.1-.5c.9.3 1.8.6 2.8.7a2 2 0 0 1 1.8 2.1Z"/></svg></span>
    <span class="ch-info"><strong class="ch-title-inline">{$t('Phone calling')} <span class="exp-pill">{$t('Experimental')}</span></strong><small>{$t('Scale · Twilio voice number required')}</small></span>
    <span class="ch-go" aria-hidden="true">→</span>
   </a>
  {/if}
 </div>
</section>
{/if}

<div class="home-layout">
 <div class="home-main">
  {#if ready}
   <section class="home-panel outcomes">
    <header><h3>Sales outcomes</h3><small>Current pipeline</small></header>
    <p>{funnel.open} open · {funnel.qualified} qualified · {funnel.won} won · {funnel.lost} lost</p>
    {#if closed}
     <progress max={closed} value={funnel.won} aria-label="Won leads out of decided leads"></progress>
     <strong>{Math.round(100*funnel.won/closed)}% won across {closed} decided leads</strong>
    {:else}<p>Mark a lead won or lost to see your win rate.</p>{/if}
    {#if may('customers.read')}<a href={sectionHref(base,'pipeline',tenant)}>Review sales pipeline →</a>{/if}
    {#if may('view_costs') && may('customers.read') && funnel.qualified}
     <details class="estimate">
      <summary>Estimate qualified pipeline value</summary>
      <label>Average sale (£)<input type="number" min="0.01" max="1000000" step="0.01" inputmode="decimal" bind:value={averageSale}/></label>
      <output aria-live="polite">{pipelineEstimate ? pipelineEstimate+' if all '+funnel.qualified+' qualified leads buy.' : 'Enter a typical sale value to estimate this opportunity.'}</output>
      <small>This is an estimate. Only recorded wins count towards your win rate. Your input stays on this page.</small>
     </details>
    {/if}
   </section>
  {/if}
  {#if analytics&&!activityReady}<section class="home-panel"><h3>{$t(activityLoading?'Loading activity…':'Activity is not available')}</h3><p>{$t('Recorded activity will appear when the report is available. Unavailable totals are not shown as zero.')}</p>{#if !activityLoading}<button type="button" on:click={refreshActivity}>{$t('Refresh')}</button>{/if}</section>{/if}
  {#if analytics && activityReady}<section class="overview-metrics" aria-label={$t('Activity in the last 7 days')}><div><span>{$t('Customer messages')}</span><strong>{insights.kpis.inbound}</strong><small>{$t('Last 7 days')}</small></div><div><span>{$t('Active leads')}</span><strong>{insights.sales_funnel.active}</strong><small>{$t('Current pipeline')}</small></div><div><span>{$t('Won leads')}</span><strong>{insights.sales_funnel.won}</strong><small>{$t('Recorded outcomes')}</small></div></section>{/if}
  {#if analytics && activityReady}
   <section class="home-panel"><header><div><h3>{$t('Channel activity')}</h3><p>{$t('Last 7 days')}</p></div><div class="activity-actions"><button type="button" on:click={refreshActivity}>{$t('Refresh')}</button><a href={sectionHref(base,'statistics',tenant)}>{$t('View statistics')} →</a></div></header>
    {#if receipt && receipt.sent+receipt.delivered+receipt.read+receipt.failed>0}
     <p class="delivery">WhatsApp delivery · Latest status per message<br/>
      {receipt.sent} sent · {receipt.delivered} delivered · {receipt.read} read · {receipt.failed} failed</p>
    {/if}
    <div class="activity-grid">{#each insights.channelActivity as row}<div><strong>{$t(row.name)}</strong><b>{row.value===null?'—':row.value.toLocaleString()}</b><small>{$t(row.value===null?'Unavailable':row.detail)}</small>{#if row.secondary!==null}<small>{$t(row.secondaryLabel)} · {row.secondary.toLocaleString()}</small>{/if}</div>{/each}</div>
   </section>
  {/if}
  {#if tasks.length}<section class="home-panel tasks"><header><h3>{$t('Next steps')}</h3><span>{$t('{count} to review',{count:tasks.length})}</span></header>{#each tasks as task}<a href={sectionHref(base,task.section,tenant)}><div><strong>{$t(task.label)}</strong><small>{$t(task.hint)}</small></div><span aria-hidden="true">→</span></a>{/each}</section>{/if}
  {#if analytics && activityReady}<section class="home-panel"><header><div><h3>{$t('Recent enquiries')}</h3><p>{$t('Your latest recorded leads. Open Sales to manage the next step.')}</p></div><a href={sectionHref(base,'pipeline',tenant)}>{$t('View sales')} →</a></header><div class="enquiries">{#each insights.leads.slice(0,5) as lead}<a href={sectionHref(base,'pipeline',tenant)}><span class="person" aria-hidden="true">{(lead.name||'?').charAt(0).toUpperCase()}</span><div><strong>{lead.name||lead.phone||$t('Customer enquiry')}</strong><small>{new Date(lead.updated_utc).toLocaleDateString()}</small></div><span class="lead-status">{lead.status}</span></a>{:else}<div class="empty"><h4>{$t('Ready for your first enquiry')}</h4><p>{$t('Customer leads will appear here when contact details are shared with your assistant.')}</p></div>{/each}</div></section>{/if}
 </div>
 <aside class="home-side">
  {#if may('view_costs')}{#key tenant}<BillingOverview {tenant} compact canViewCosts {apiPrefix}/>{/key}{/if}
  <section class="home-panel"><header><h3>{$t('Quick actions')}</h3></header><div class="quick-actions">{#if may('conversations.read')}<a href={sectionHref(base,'conversations',tenant)}><span>{$t('View messages')}</span><span aria-hidden="true">→</span></a>{/if}{#if may('offerings.read')}<a href={sectionHref(base,'catalog',tenant)}><span>{$t('Update products & services')}</span><span aria-hidden="true">→</span></a>{/if}{#if may('business_settings.read')}<a href={workspaceHref(base,'channels','website',tenant,'test')}><span>{$t('Test my assistant')}</span><span aria-hidden="true">→</span></a><a href={sectionHref(base,'faqs',tenant)}><span>{$t('Update an answer')}</span><span aria-hidden="true">→</span></a>{/if}{#if may('integrations.read')}<a href={sectionHref(base,'whatsapp-qr',tenant)}><span>{$t('Connect WhatsApp')}</span><span aria-hidden="true">→</span></a>{/if}<a href={sectionHref(base,'account',tenant)}><span>{$t('Manage account security')}</span><span aria-hidden="true">→</span></a></div></section>
  {#if may('business_settings.read')}<section class="home-panel tasks"><header><h3>{$t('Before going live')}</h3></header><p>{$t('Business activation enables service. Review these steps before sending customers to your assistant.')}</p><a href={sectionHref(base,'profile',tenant)}>{$t('Review current prices, policies and contact details')} →</a><a href={workspaceHref(base,'channels','website',tenant,'test')}>{$t('Test answers, follow-up questions and human handoff')} →</a><a href={sectionHref(base,'website',tenant)}>{$t('Install and test your widget on mobile and desktop')} →</a>{#if may('view_costs')}<a href={sectionHref(base,'budget',tenant)}>{$t('Check AI funds, the selected model and spending alerts')} →</a>{/if}<p>{$t('Complete these checks again after changing your knowledge, integrations or plan.')}</p></section>{/if}
  <section class="home-panel knowledge-card">
   <span class="knowledge-icon" aria-hidden="true"><svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M4 19.5v-15A2.5 2.5 0 0 1 6.5 2H20v20H6.5a2.5 2.5 0 0 1 0-5H20"/></svg></span>
   <h3>{$t('Good answers start with your business')}</h3>
   <p>{$t('Keep prices, opening hours and frequently asked questions up to date. Your assistant uses this saved information across connected channels.')}</p>
   {#if may('business_settings.read')}<a href={sectionHref(base,'profile',tenant)}>{$t('Review my business')} →</a>{/if}
  </section>
 </aside>
</div>

<style>
 .estimate{border-top:1px solid var(--v7-line);padding-top:12px}
 .estimate summary{cursor:pointer;font-weight:600}
 .estimate label,.estimate output,.estimate small{display:block;margin-top:10px}
 .estimate input{display:block;width:100%;max-width:16rem;margin-top:6px}
 .attention{margin-bottom:20px}
 .home-side .quick-actions{grid-template-columns:1fr}
 .attention-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,215px),1fr));gap:10px}
 .attention-grid a{display:flex;align-items:center;gap:12px;border:1px solid var(--v7-line);padding:14px;border-radius:12px;color:inherit;text-decoration:none}
 .attention-grid a:is(:hover,:focus-visible){border-color:var(--v7-brand)}
 .attention-grid b{font-size:1.35rem;font-variant-numeric:tabular-nums}
 .attention-grid span:last-child{margin-left:auto}
 .outcomes{display:grid;gap:10px}
 .outcomes progress{width:100%;height:10px;accent-color:var(--v7-brand)}
 .delivery{line-height:1.65}

 .welcome-field{display:flex;justify-content:space-between;align-items:flex-end;gap:24px;flex-wrap:wrap;padding:28px 30px;margin-block:4px 24px;border-radius:var(--v7-radius-field,20px);background:var(--v7-brand);color:var(--v7-on-brand)}
 .welcome-copy{max-width:58ch;display:grid;gap:10px}
 .welcome-copy h2{font-size:var(--v7-text-2xl);letter-spacing:-.035em;margin:0;font-weight:600;color:var(--v7-on-brand);text-wrap:balance}
 .welcome-copy p{font-size:var(--v7-text-sm);line-height:1.65;color:var(--v7-on-brand-muted);margin:0}
 .readiness-pill{display:inline-flex;align-items:center;gap:8px;width:fit-content;padding:5px 11px;border-radius:999px;background:var(--v7-brand-deep);border:1px solid var(--v7-brand-line);font-size:var(--v7-text-xs);font-weight:600;color:var(--v7-on-brand)}
 .readiness-pill .dot{width:7px;height:7px;border-radius:50%;background:var(--v7-signal)}
 .readiness-pill.ready .dot{background:var(--v7-mint)}
 .welcome-actions{display:flex;gap:10px;flex-wrap:wrap;align-items:center}
 .cta-signal,.cta-outline{display:inline-flex;align-items:center;justify-content:center;min-height:44px;padding:10px 18px;border-radius:var(--v7-radius-control);font-size:var(--v7-text-sm);font-weight:650;text-decoration:none;transition:transform .14s ease,background-color .14s ease}
 .cta-signal{background:var(--v7-signal);color:var(--v7-on-signal)}
 .cta-signal:hover{transform:translateY(-1px)}
 .cta-outline{border:1px solid var(--v7-brand-line);color:var(--v7-on-brand);background:transparent}
 .cta-outline:hover{background:var(--v7-brand-deep)}
 .cta-signal:focus-visible,.cta-outline:focus-visible{outline:3px solid var(--v7-signal);outline-offset:3px}

 .channels-strip{margin-bottom:24px;padding:20px 24px;border:1px solid var(--v7-line);border-radius:var(--v7-radius-panel);background:var(--v7-surface)}
 .strip-head{display:flex;justify-content:space-between;align-items:baseline;gap:12px;flex-wrap:wrap;margin-bottom:14px}
 .strip-head h3{margin:0;font-size:var(--v7-text-md);font-weight:600;letter-spacing:-.02em}
 .strip-sub{font-size:var(--v7-text-xs);color:var(--v7-muted)}
 .channel-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}
 .channel-row{display:flex;align-items:center;gap:12px;padding:13px 14px;border:1px solid var(--v7-line);border-radius:var(--v7-radius-control);background:var(--v7-canvas);color:var(--v7-ink);text-decoration:none;min-height:56px;transition:border-color .14s ease,background-color .14s ease}
 .channel-row:hover{border-color:var(--v7-accent);background:var(--v7-tint)}
 .ch-icon{width:36px;height:36px;border-radius:var(--v7-radius-control);display:grid;place-items:center;background:var(--v7-surface);border:1px solid var(--v7-line);color:var(--v7-accent);flex:none}
 .ch-info{display:grid;gap:3px;min-width:0}
 .ch-info strong{font-size:var(--v7-text-sm);font-weight:600}
 .ch-title-inline{display:inline-flex;align-items:center;gap:7px;flex-wrap:wrap}
 .ch-info small{font-size:var(--v7-text-xs);color:var(--v7-muted);line-height:1.4}
 .ch-go{margin-inline-start:auto;color:var(--v7-link);font-weight:600}
 .exp-pill{display:inline-flex;align-items:center;padding:2px 8px;border-radius:999px;background:var(--v7-warning-soft);border:1px solid var(--v7-warning-line);color:var(--v7-warning-ink);font-size:11px;font-weight:700}

 .activity-actions{display:flex;align-items:center;gap:12px;flex-wrap:wrap}
 .home-panel button{background:var(--v7-surface);color:var(--v7-ink);border:1px solid var(--v7-control-line);border-radius:var(--v7-radius-control);padding:8px 12px;cursor:pointer;font-size:var(--v7-text-xs);font-weight:600;min-height:36px}
 .activity-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(110px,1fr));gap:12px}
 .activity-grid>div{border-inline-start:2px solid var(--v7-line);padding-inline-start:12px;display:grid;gap:6px}
 .activity-grid strong,.activity-grid small{font-size:var(--v7-text-xs)}
 .activity-grid b{font-size:var(--v7-text-xl);font-variant-numeric:tabular-nums}
 .activity-grid small{color:var(--v7-muted)}

 .home-layout{display:grid;grid-template-columns:minmax(0,1.9fr) minmax(260px,1fr);gap:24px}
 .home-main,.home-side{display:flex;flex-direction:column;gap:20px;min-width:0}
 .overview-metrics{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px}
 .overview-metrics>div{background:var(--v7-surface);border:1px solid var(--v7-line);border-radius:var(--v7-radius-panel);padding:20px;display:grid;gap:10px}
 .overview-metrics span{font-size:var(--v7-text-xs);color:var(--v7-muted)}
 .overview-metrics strong{font-size:var(--v7-text-figure);letter-spacing:-.04em;font-weight:600;font-variant-numeric:tabular-nums}
 .overview-metrics small{font-size:var(--v7-text-xs);color:var(--v7-muted)}
 .home-panel{border:1px solid var(--v7-line);background:var(--v7-surface);border-radius:var(--v7-radius-panel);padding:22px 24px;min-width:0}
 .home-panel header{display:flex;justify-content:space-between;align-items:center;gap:16px;margin-bottom:14px}
 .home-panel h3{font-size:var(--v7-text-md);font-weight:600;letter-spacing:-.02em;margin:0}
 .home-panel p{color:var(--v7-muted);font-size:var(--v7-text-xs);line-height:1.65;margin:6px 0 0}
 .home-panel a{color:var(--v7-accent);text-decoration:none;font-size:var(--v7-text-xs);font-weight:600;min-height:44px}
 .home-panel header>a{display:flex;align-items:center;white-space:nowrap}
 .tasks header>span{font-size:var(--v7-text-xs);color:var(--v7-muted)}
 .tasks>a{display:flex;justify-content:space-between;align-items:center;gap:12px;border-top:1px solid var(--v7-line);padding-block:12px;color:var(--v7-ink)}
 .tasks>a>div{display:grid;gap:3px}
 .tasks>a small{color:var(--v7-muted);font-weight:400}
 .enquiries>a{display:flex;align-items:center;gap:12px;padding-block:14px;border-top:1px solid var(--v7-line);color:var(--v7-ink)}
 .person{display:grid;place-items:center;background:var(--v7-tint);color:var(--v7-accent);border-radius:var(--v7-radius-control);width:36px;height:36px;font-size:var(--v7-text-sm);font-weight:650;flex:none}
 .enquiries a>div{display:grid;gap:4px}
 .enquiries small{color:var(--v7-muted);font-size:var(--v7-text-xs);font-weight:400}
 .lead-status{margin-inline-start:auto;font-size:var(--v7-text-xs);border-radius:var(--v7-radius-control);padding:4px 9px;background:var(--v7-soft);color:var(--v7-muted)}
 .empty{text-align:center;padding:24px 10px}
 .empty h4{margin:0;font-size:var(--v7-text-sm)}
 .quick-actions{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}
 .quick-actions>a{border:1px solid var(--v7-line);border-radius:var(--v7-radius-control);padding:12px 14px;display:flex;align-items:center;justify-content:space-between;font-size:var(--v7-text-xs)}
 .quick-actions>a:hover{background:var(--v7-soft);border-color:var(--v7-accent)}
 .knowledge-card{background:var(--v7-tint)}
 .knowledge-icon{width:40px;height:40px;border-radius:var(--v7-radius-control);display:grid;place-items:center;background:var(--v7-surface);color:var(--v7-accent);margin-bottom:14px;border:1px solid var(--v7-line)}
 .knowledge-card a{display:inline-flex;align-items:center;margin-top:12px}
 a:focus-visible{outline:3px solid var(--v7-focus);outline-offset:3px}
 @media(prefers-reduced-motion:reduce){.cta-signal,.cta-outline,.channel-row{transition:none}.cta-signal:hover{transform:none}}
 @media(max-width:1100px){.home-layout{grid-template-columns:1fr}.home-side{display:grid;grid-template-columns:repeat(2,minmax(0,1fr))}}
 @media(max-width:750px){.channel-grid{grid-template-columns:1fr}}
 @media(max-width:600px){.welcome-field{padding:22px 20px}.home-layout,.home-main,.home-side{gap:16px}.home-side{grid-template-columns:1fr}.overview-metrics{gap:8px}.overview-metrics>div{padding:14px 12px}.overview-metrics strong{font-size:var(--v7-text-2xl)}.home-panel,.channels-strip{padding:18px}.quick-actions{grid-template-columns:1fr}}
</style>
