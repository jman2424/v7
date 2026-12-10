<script lang="ts">
  import { t } from './i18n';
  import { onMount, onDestroy, createEventDispatcher } from 'svelte';
  import { base } from './consoleBase';
  import {workspaceHref} from './workspaceArchitecture';
  export let tenant='';
  export let apiPrefix = '';
  type Company = {tenant:string;name:string;mode:string;status:string;knowledge_files:number;knowledge_files_expected:number;issues:string[];analytics_available:boolean;kpis:{inbound:number;outbound:number;sessions:number;errors:number}|null;errors:{error_code?:string;error_type?:string;count:number}[]};
  type Report = {company_count:number;page:number;page_size:number;has_next:boolean;generated_at:string;companies:Company[]};
  const dispatch = createEventDispatcher<{open:{tenant:string;section:string}}>();
  let report: Report | null = null;
  let page = 1;
  let minutes = 1440;
  let search = '';
  let attentionOnly = false;
  let busy = false;
  let error = '';
  let mounted = false;
  let controller: AbortController | undefined;
  const count = (value:number|null|undefined) => value == null ? 'Unavailable' : value.toLocaleString('en-GB');
  $: if (mounted) load(page, minutes);
  $: companies = report?.companies.filter(company => (company.name + ' ' + company.tenant).toLowerCase().includes(search.toLowerCase()) && (!attentionOnly || company.status === 'needs_attention')) || [];
  $: summary = report?.companies.reduce((total, company) => ({
    inbound: total.inbound + (company.kpis?.inbound || 0),
    sessions: total.sessions + (company.kpis?.sessions || 0),
    attention: total.attention + Number(company.status === 'needs_attention'),
    available: total.available + Number(company.analytics_available)
  }), {inbound:0,sessions:0,attention:0,available:0});
  $: totals = [
    {label:'Businesses',value:report?.company_count,detail:'Across your platform',icon:'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',featured:true},
    {label:'Customer messages',value:summary?.available ? summary.inbound : null,detail:'Recorded activity · this page',icon:'M21 11.5a8.4 8.4 0 0 1-.9 3.8 8.5 8.5 0 0 1-7.6 4.7 8.4 8.4 0 0 1-3.8-.9L3 21l1.9-5.7a8.4 8.4 0 0 1-.9-3.8 8.5 8.5 0 0 1 4.7-7.6 8.4 8.4 0 0 1 3.8-.9H13a8.5 8.5 0 0 1 8 8v.5Z',featured:false},
    {label:'Conversations',value:summary?.available ? summary.sessions : null,detail:'Recorded sessions · this page',icon:'M4 4h16v12H9l-5 4V4Z M8 8h8 M8 12h5',featured:false},
    {label:'Need attention',value:summary?.attention,detail:'Configuration or recorded errors · this page',icon:'M12 8v5 M12 16h.01 M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0Z',featured:false}
  ];
  onMount(() => { mounted = true; });
  onDestroy(() => { controller?.abort(); controller = undefined; });
  async function load(selectedPage:number, period:number) {
    controller?.abort();
    const request = new AbortController();
    controller = request; busy = true; error = '';
    const timer = setTimeout(() => request.abort(), 20000);
    try {
      const response = await fetch(apiPrefix + '/admin/api/platform?' + new URLSearchParams({page:String(selectedPage),minutes:String(period)}), {credentials:'same-origin',signal:request.signal});
      if (!response.ok) throw new Error(response.status === 403 ? 'Platform administrator access is required.' : 'Could not load the company overview. Refresh and try again.');
      const result: Report = await response.json();
      if (controller === request && !request.signal.aborted) report = result;
    } catch (failure) {
      if (controller === request) error = request.signal.aborted ? 'Loading timed out. Try again.' : failure instanceof Error ? failure.message : 'Overview unavailable.';
    } finally { clearTimeout(timer); if (controller === request) busy = false; }
  }
</script>

<section class="platform" aria-label="Platform management overview" aria-busy={busy}>
  <article class="intro">
    <div class="intro-copy"><p class="eyebrow">Platform management</p><h2>Business overview</h2><p>Review customer activity and company setup, then open a workspace to take action.</p></div>
    <div class="intro-action"><span class="access-label"><span></span>Platform administrator</span><a href={workspaceHref(base,'platform','companies',tenant)}><span>Add a company</span><span aria-hidden="true">↗</span></a></div>
  </article>

  {#if report && !error}
    <div class="totals">{#each totals as metric}<article class="metric" class:featured={metric.featured}><div class="metric-top"><span>{metric.label}</span><svg viewBox="0 0 24 24" aria-hidden="true"><path d={metric.icon}/></svg></div><strong>{count(metric.value)}</strong><p>{metric.detail}</p></article>{/each}</div>
  {:else if !error}
    <div class="totals skeletons" aria-hidden="true">{#each [1,2,3,4] as card}<article class="metric"><span class="skeleton-line"></span><span class="skeleton-value"></span><span class="skeleton-line short"></span></article>{/each}</div>
  {/if}

  <div class="directory-heading"><div><p class="eyebrow">Workspace directory</p><h3>Your companies</h3></div>{#if report}<span class="checked">Checked {new Date(report.generated_at).toLocaleTimeString('en-GB',{hour:'2-digit',minute:'2-digit'})}</span>{/if}</div>
  <div class="controls">
    <label class="search">Find a business<span class="search-field"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 5 5"/></svg><input bind:value={search} placeholder="Search company name or key"/></span></label>
    <label>Activity period<select bind:value={minutes}><option value={1440}>Last 24 hours</option><option value={10080}>Last 7 days</option><option value={43200}>Last 30 days</option></select></label>
    <label class="toggle"><input type="checkbox" bind:checked={attentionOnly}/>Needs attention only</label>
    <button class="refresh" disabled={busy} on:click={() => load(page,minutes)}><span aria-hidden="true">↻</span>{$t("Refresh")}</button>
  </div>
  {#if busy}<p class="loading" role="status"><span class="loading-dot" aria-hidden="true"></span>{report ? 'Updating the overview. Displayed figures are from the previous check.' : 'Loading your businesses and recorded activity…'}</p>{/if}
  {#if error}<p class="error" role="alert">{error}</p>{/if}

  {#if report && !error}
    <div class="results-heading"><p>{companies.length} of {report.companies.length} businesses shown on this page</p>{#if search || attentionOnly}<button type="button" on:click={() => {search = ''; attentionOnly = false;}}>Clear filters</button>{/if}</div>
    {#if summary && summary.available < report.companies.length}<p class="data-note">Activity totals include businesses with available analytics on this page.</p>{/if}
    <div class="companies">{#each companies as company}
      <article class="company">
        <header><div class="company-identity"><span class="company-avatar" aria-hidden="true">{company.name.slice(0,2).toUpperCase()}</span><div><h3>{company.name}</h3><p>{company.tenant} <span aria-hidden="true">·</span> Agent {company.mode.toUpperCase()}</p></div></div><span class="status" class:attention={company.status === 'needs_attention'}><span aria-hidden="true"></span>{company.status === 'needs_attention' ? 'Needs attention' : company.status === 'activity_recorded' ? 'Activity recorded' : 'No recent activity'}</span></header>
        <dl><div><dt>Customer messages</dt><dd>{count(company.kpis?.inbound)}</dd></div><div><dt>Agent replies</dt><dd>{count(company.kpis?.outbound)}</dd></div><div><dt>{$t("Conversations")}</dt><dd>{count(company.kpis?.sessions)}</dd></div><div><dt>Recorded errors</dt><dd>{count(company.kpis?.errors)}</dd></div></dl>
        <div class="knowledge"><div><span>Readable knowledge files</span><strong>{company.knowledge_files}<span> / {company.knowledge_files_expected}</span></strong></div><div class="knowledge-track" aria-hidden="true"><span style:width={(company.knowledge_files_expected ? Math.min(100,company.knowledge_files/company.knowledge_files_expected*100) : 0) + '%'}></span></div></div>
        {#if company.issues.length}<ul class="issues">{#each company.issues as issue}<li>{issue}</li>{/each}</ul>{/if}
        <div class="actions"><button class="open-workspace" on:click={() => dispatch('open',{tenant:company.tenant,section:'pipeline'})}>Open workspace <span aria-hidden="true">↗</span></button><button on:click={() => dispatch('open',{tenant:company.tenant,section:'operations'})}>Channel permissions</button><button on:click={() => dispatch('open',{tenant:company.tenant,section:'team'})}>Owner &amp; staff accounts</button><button on:click={() => dispatch('open',{tenant:company.tenant,section:'statistics'})}>{$t("Statistics")}</button><button on:click={() => dispatch('open',{tenant:company.tenant,section:'errors'})}>{$t("Errors & health")}</button></div>
      </article>
    {:else}<article class="empty"><span class="empty-symbol" aria-hidden="true">⌕</span><h3>{report.company_count ? 'No businesses match these filters' : 'Your first workspace starts here'}</h3><p>{report.company_count ? 'Clear the filters or check another page to find a business.' : 'Add a company to start building its knowledge and reviewing customer activity.'}</p></article>{/each}</div>
    <footer><nav class="pagination" aria-label="Business pages"><button disabled={busy || page === 1} on:click={() => page -= 1}>Previous</button><span>Page {report.page} of {Math.max(1,Math.ceil(report.company_count/report.page_size))}</span><button disabled={busy || !report.has_next} on:click={() => page += 1}>Next</button></nav><p>Recorded activity and configuration checks. Last checked <time datetime={report.generated_at}>{new Date(report.generated_at).toLocaleString()}</time></p></footer>
  {/if}
</section>

<style>
  .platform{display:grid;gap:20px;min-width:0;overflow-wrap:anywhere;color:var(--v7-ink,var(--v7-ink))}
  article{min-width:0;border:1px solid var(--v7-line,var(--v7-line));border-radius:var(--v7-radius-panel);background:var(--v7-surface,#fff);box-shadow:none}
  h2,h3,p{margin:0}p{font-size:var(--v7-text-sm);line-height:1.6;color:var(--v7-muted)}h3{font-size:var(--v7-text-lg);letter-spacing:-.02em}
  .eyebrow{font-size:var(--v7-text-xs);font-weight:650;letter-spacing:.06em;text-transform:uppercase}
  .intro{display:flex;justify-content:space-between;align-items:center;gap:24px;padding:24px}
  .intro-copy{max-width:610px}.intro .eyebrow{color:var(--v7-accent,var(--v7-accent));margin-bottom:10px}.intro h2{font-size:clamp(24px,2.5vw,30px);line-height:1.2;letter-spacing:-.035em;font-weight:650}.intro-copy>p:last-child{max-width:510px;margin-top:10px}
  .intro-action{display:grid;gap:12px;justify-items:end;flex:none}.access-label{display:flex;align-items:center;gap:8px;font-size:var(--v7-text-xs);color:var(--v7-muted,var(--v7-muted))}.access-label>span{height:6px;width:6px;border-radius:50%;background:var(--v7-accent,var(--v7-accent))}
  .intro a{display:flex;align-items:center;gap:18px;min-height:44px;padding:11px 16px;border-radius:var(--v7-radius-control);background:var(--v7-accent,var(--v7-accent));color:#fff;font-size:var(--v7-text-sm);font-weight:650;text-decoration:none}.intro a:hover{background:var(--v7-accent-hover)}.intro a>span:last-child{font-size:var(--v7-text-lg)}
  .totals{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:14px}.metric{padding:18px 20px;overflow:hidden}.metric.featured{background:var(--v7-soft,var(--v7-tint))}.metric-top{display:flex;justify-content:space-between;align-items:center;gap:12px;font-size:var(--v7-text-xs);font-weight:600;color:var(--v7-muted)}.metric-top svg{width:18px;height:18px;fill:none;stroke:var(--v7-accent,var(--v7-accent));stroke-width:1.5;stroke-linejoin:round;stroke-linecap:round;flex:none}.metric strong{display:block;margin:12px 0 7px;font-size:clamp(26px,2.5vw,32px);font-weight:650;letter-spacing:-.035em;font-variant-numeric:tabular-nums;color:var(--v7-ink)}.metric p{font-size:var(--v7-text-xs)}
  .directory-heading{display:flex;justify-content:space-between;align-items:end;gap:15px;margin-top:6px}.directory-heading .eyebrow{margin-bottom:6px;color:var(--v7-accent)}.directory-heading h3{font-size:var(--v7-text-xl)}.checked{font-size:var(--v7-text-xs);color:var(--v7-muted)}
  .controls{display:flex;align-items:end;gap:14px;flex-wrap:wrap;padding:16px;border:1px solid var(--v7-line);border-radius:var(--v7-radius-panel);background:var(--v7-surface,#fff)}label{display:grid;gap:7px;font-size:var(--v7-text-xs);font-weight:600;min-width:0;color:var(--v7-muted)}.search{flex:1 1 220px}.search-field{display:flex;align-items:center;gap:10px;border:1px solid var(--v7-control-line,var(--v7-control-line));border-radius:var(--v7-radius-control);padding-inline:12px;min-height:44px}.search-field svg{width:17px;height:17px;fill:none;stroke:var(--v7-muted);stroke-width:1.5;flex:none}.search-field input{border:0;padding-inline:0;min-height:42px;width:100%;background:transparent}.toggle{display:flex;align-items:center;min-height:44px;align-self:center;font-size:var(--v7-text-xs);gap:8px;margin-top:18px}
  input,select,button,a{font:inherit}input,select{max-width:100%;min-width:0;padding:10px 12px;border:1px solid var(--v7-control-line,var(--v7-control-line));border-radius:var(--v7-radius-control);background:var(--v7-surface,#fff);color:var(--v7-ink);min-height:44px;font-size:var(--v7-text-sm)}input[type="checkbox"]{width:17px;height:17px;min-height:17px;padding:0;accent-color:var(--v7-accent)}
  button{min-height:44px;border:1px solid var(--v7-control-line,var(--v7-control-line));border-radius:var(--v7-radius-control);background:var(--v7-surface,#fff);color:var(--v7-ink,var(--v7-ink));padding:10px 14px;font-size:var(--v7-text-xs);font-weight:600;cursor:pointer;transition:background .15s,border-color .15s}button:hover:not(:disabled){background:var(--v7-soft,var(--v7-tint));border-color:var(--v7-accent,var(--v7-accent))}button:disabled{opacity:.5;cursor:default}.refresh{display:flex;align-items:center;gap:8px}.refresh>span{font-size:var(--v7-text-xl)}
  .loading,.error{display:flex;align-items:center;gap:10px;padding:12px 14px;border-radius:var(--v7-radius-control);font-size:var(--v7-text-sm);margin:0}.loading{color:var(--v7-accent);background:var(--v7-soft,var(--v7-tint))}.loading-dot{width:7px;height:7px;border-radius:50%;background:currentColor;animation:pulse 1.2s ease-in-out infinite;flex:none}.error{color:var(--v7-danger);background:var(--v7-danger-soft)}
  .results-heading{display:flex;justify-content:space-between;align-items:center;gap:12px}.results-heading p,.data-note{font-size:var(--v7-text-xs)}.results-heading button{padding:8px 10px}
  .companies{display:grid;gap:16px;grid-template-columns:repeat(auto-fit,minmax(min(100%,390px),1fr))}.company{padding:20px}.company header{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:14px}.company-identity{display:flex;align-items:center;gap:12px;min-width:0}.company-avatar{display:grid;place-items:center;width:40px;height:40px;border-radius:var(--v7-radius-control);background:var(--v7-soft,var(--v7-tint));color:var(--v7-accent,var(--v7-accent));font-size:var(--v7-text-sm);font-weight:650;flex:none}.company h3{font-size:var(--v7-text-lg)}.company header p{font-size:var(--v7-text-xs);margin-top:4px}.company header p>span{margin-inline:5px}
  .status{display:flex;align-items:center;gap:6px;padding:5px 8px;background:var(--v7-canvas,var(--v7-canvas));color:var(--v7-muted);border-radius:var(--v7-radius-control);font-size:var(--v7-text-xs);font-weight:600}.status>span{width:5px;height:5px;background:var(--v7-muted);border-radius:50%;flex:none}.status.attention{color:var(--v7-warning-ink);background:var(--v7-warning-soft)}.status.attention>span{background:var(--v7-warning)}
  dl{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;padding:16px 0;margin:18px 0;border-top:1px solid var(--v7-line);border-bottom:1px solid var(--v7-line)}dt{font-size:var(--v7-text-xs);line-height:1.5;color:var(--v7-muted)}dd{font-size:var(--v7-text-xl);font-weight:650;letter-spacing:-.025em;margin:8px 0 0;font-variant-numeric:tabular-nums}
  .knowledge{display:grid;gap:10px}.knowledge>div:first-child{display:flex;justify-content:space-between;align-items:center;gap:10px;font-size:var(--v7-text-xs);color:var(--v7-muted)}.knowledge strong{font-weight:650;color:var(--v7-ink);font-variant-numeric:tabular-nums}.knowledge strong>span{font-weight:400;color:var(--v7-muted)}.knowledge-track{height:4px;background:var(--v7-line,var(--v7-line));border-radius:var(--v7-radius-control);overflow:hidden}.knowledge-track>span{display:block;height:100%;background:var(--v7-accent,var(--v7-accent));border-radius:var(--v7-radius-control)}
  .issues{font-size:var(--v7-text-xs);color:var(--v7-warning-ink);background:var(--v7-warning-soft);border:1px solid var(--v7-warning-line);border-radius:var(--v7-radius-panel);margin:16px 0 0;padding:13px 16px 13px 30px;line-height:1.65}
  .actions{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px;margin-top:20px}.actions .open-workspace{display:flex;justify-content:space-between;align-items:center;background:var(--v7-accent,var(--v7-accent));border-color:var(--v7-accent,var(--v7-accent));color:#fff}.actions .open-workspace:hover{background:var(--v7-accent-hover)}.actions .open-workspace>span{font-size:var(--v7-text-lg)}
  .empty{text-align:center;padding:32px 24px;background:var(--v7-surface,#fff)}.empty-symbol{display:block;color:var(--v7-accent);font-size:var(--v7-text-figure);margin-bottom:12px}.empty p{max-width:390px;margin:10px auto 0}
  footer,.pagination{display:flex;flex-wrap:wrap;align-items:center;gap:12px}footer{justify-content:space-between}footer p{font-size:var(--v7-text-xs);max-width:430px}.pagination{font-size:var(--v7-text-xs)}.pagination button{padding:8px 12px}
  .skeleton-line,.skeleton-value{display:block;border-radius:var(--v7-radius-control);background:var(--v7-line);animation:pulse 1.5s ease-in-out infinite}.skeleton-line{height:10px;width:70%;margin:5px 0 20px}.skeleton-line.short{width:85%;margin:15px 0 0}.skeleton-value{height:35px;width:35%}
  :is(button,input,select,a):focus-visible{outline:3px solid var(--v7-accent,var(--v7-accent));outline-offset:3px}
  @keyframes pulse{50%{opacity:.45}}
  @media(max-width:1000px){.totals{grid-template-columns:repeat(2,minmax(0,1fr))}.intro{padding:26px}.intro-action{gap:13px}.toggle{margin-top:0}}
  @media(max-width:600px){.intro{align-items:start;flex-direction:column;padding:20px;gap:20px}.intro-action{width:100%;display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between}.intro a{gap:12px;padding:11px 13px}.totals{gap:10px}.metric{padding:16px}.metric-top{font-size:var(--v7-text-xs)}.metric-top svg{width:17px}.metric strong{font-size:var(--v7-text-2xl)}.controls{padding:14px;gap:13px}.search{flex-basis:100%}.controls>label:not(.toggle){flex:1 1 150px}.toggle{flex:1 1 150px}.company{padding:16px}.company header{align-items:start}.status{margin-inline-start:52px}dl{grid-template-columns:repeat(2,minmax(0,1fr));row-gap:16px}.actions button{font-size:var(--v7-text-xs);padding:10px}.checked{font-size:var(--v7-text-xs)}footer{justify-content:center}.pagination{justify-content:center}footer p{text-align:center}}
  @media(prefers-reduced-motion:reduce){.loading-dot,.skeleton-line,.skeleton-value{animation:none}button{transition:none}}
</style>
