<script lang="ts">
  import {onMount,onDestroy} from 'svelte';
  import {hubStatus,whatsappStatus,websiteStatus,type ChannelKey,type ChannelStatus} from './channelStatus';
  import type {TestChannel} from './testScenarios';
  export let tenant:string;
  export let csrf:string;
  export let ownerSetup=false;
  let offerPair=false,showPair=false,checked=false;
  let phoneNeeded=false,whatsappNeeded=false,phoneCanStart=false;
  $: offerPair=ownerSetup&&phoneNeeded&&whatsappNeeded;
  export let apiPrefix='';
  /** Channels this person may open. */
  export let available:ChannelKey[]=[];
  export let testChannels:TestChannel[]=[];
  export let link:(channel:ChannelKey,pane?:string)=>string;
  export let billingHref='';
  export let answersHref='';
  const names:Record<ChannelKey,string>={website:'Website chat',whatsapp:'WhatsApp',phone:'Phone',email:'Email'};
  const about:Record<ChannelKey,string>={website:'Chat on your own site',whatsapp:'Replies on your business number',phone:'Answers calls and takes messages',email:'Replies from your support address'};
  let rows:Partial<Record<ChannelKey,ChannelStatus>>={};
  let loading=true;
  const controller=new AbortController();
  async function read(path:string) {
    const response=await fetch(`${apiPrefix}/admin/api/${path}?tenant=${encodeURIComponent(tenant)}`,{credentials:'same-origin',cache:'no-store',signal:controller.signal});
    if(!response.ok)throw new Error('unavailable');
    return response.json();
  }
  const unknown=():ChannelStatus=>({state:'unknown',title:'Status unavailable',next:'Open the channel to check it',pane:null,steps:[]});
  async function load() {
    loading=true;
    let phoneMissing=false,whatsappMissing=false,readyToStart=false;
    const hub=available.some(key=>key==='phone'||key==='email')?read('business-channels').catch(()=>null):null;
    await Promise.all(available.map(async channel=>{
      let status=unknown();
      try {
        if(channel==='website'){
          const [data,shared]=await Promise.all([read('widget'),hub]);status=websiteStatus(data.widget.allowed_origins||[],shared?.delivery.web);
        } else if(channel==='whatsapp'){
          const [data,shared]=await Promise.all([read('integrations'),hub]);
          if(data.tenant===tenant){
            status=whatsappStatus(data.whatsapp,shared?shared.delivery.whatsapp==='enabled':true);
            whatsappMissing=status.pane==='setup' && !status.steps[1].done;
          }
        } else {
          const data=await hub;
          if(data){
            status=hubStatus(channel,data.settings[channel],data.channels[channel],data.grants[channel],data.worker_enabled,data.delivery[channel]==='enabled');
            if(channel==='phone'){
              phoneMissing=status.pane==='setup'&&data.channels.phone.recipients?.length===0;
              readyToStart=status.pane==='settings'&&!data.settings.phone.enabled&&data.delivery.phone==='enabled'&&Boolean(data.revision);
            }
          }
        }
      } catch {/* Shown as unavailable; the other channels still load. */}
      if(!controller.signal.aborted)rows={...rows,[channel]:status};
    }));
    if(!controller.signal.aborted){
      phoneNeeded=phoneMissing;whatsappNeeded=whatsappMissing;phoneCanStart=readyToStart;
      loading=false;checked=true;
      if(!phoneMissing||!whatsappMissing)showPair=false;
    }
  }
  function action(channel:ChannelKey,status:ChannelStatus,canStart:boolean) {
    if(channel==='phone'&&canStart&&status.pane==='settings')return {label:'Review and start',href:link(channel,'setup')};
    if(status.pane==='billing')return {label:'See plans',href:billingHref};
    if(channel==='website'&&status.state!=='paused')return {label:status.state==='live'?'Copy install code':'Install widget',href:link(channel,'install')};
    if(status.state==='setup'){
      const label=status.pane==='settings'?'Open settings':channel==='email'?'Set up email':channel==='phone'?'Set up calls':'Set up WhatsApp';
      return {label,href:link(channel,status.pane||'')};
    }
    return {label:'Manage',href:link(channel)};
  }
  const progress=(status:ChannelStatus)=>status.steps.filter(step=>step.done).length;
  onMount(load);
  onDestroy(()=>controller.abort());
</script>

<section class="overview" aria-label="Your channels" aria-busy={loading}>
  <header class="toolbar">
    <div><h2>Connect your channels</h2><p>Check the setup steps here. Use a real call or message to confirm delivery.</p></div>
    <button type="button" class="button" disabled={loading} on:click={load}>{loading?'Checking…':'Check connections'}</button>
  </header>
  <ul>
    {#each available as channel}{@const status=rows[channel]}
      <li>
        <span class="icon" aria-hidden="true"><svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">{#if channel==='website'}<rect x="3" y="4" width="18" height="14" rx="2"/><path d="M8 21h8M12 18v3"/>{:else if channel==='whatsapp'}<path d="M21 11.5a8.5 8.5 0 0 1-12.6 7.4L3 20l1.2-5.1A8.5 8.5 0 1 1 21 11.5Z"/>{:else if channel==='phone'}<path d="M22 16.9v3a2 2 0 0 1-2.2 2 19.8 19.8 0 0 1-8.6-3.1 19.5 19.5 0 0 1-6-6A19.8 19.8 0 0 1 2.1 4.2 2 2 0 0 1 4.1 2h3a2 2 0 0 1 2 1.7c.1 1 .4 2 .7 2.8a2 2 0 0 1-.5 2.1L8 9.9a16 16 0 0 0 6 6l1.3-1.3a2 2 0 0 1 2.1-.5c.9.3 1.8.6 2.8.7a2 2 0 0 1 1.8 2.1Z"/>{:else}<rect x="3" y="5" width="18" height="14" rx="2"/><path d="m4 7 8 6 8-6"/>{/if}</svg></span>
        <div class="name"><h2><a href={link(channel)} data-sveltekit-reload={channel==='website'||undefined}>{names[channel]}</a></h2><p>{about[channel]}</p></div>
        <div class="status" data-state={status?.state||'loading'}>
          {#if status}
            <div class="status-line">
              <span class="status-pill" data-state={status.state}><span class="dot" aria-hidden="true"></span>{status.title}</span>
              {#if status.state==='setup'&&status.steps.length>1}<small>{progress(status)} of {status.steps.length} done</small>{/if}
            </div>
            <p>{status.next}</p>
          {:else}
            <p role="status">Checking…</p>
          {/if}
        </div>
        <div class="actions">
          {#if status}{@const next=action(channel,status,phoneCanStart)}<a class="button" class:go={status.state==='setup'} href={next.href} data-sveltekit-reload={channel==='website'||undefined}>{next.label}<span class="sr">&nbsp;{names[channel]}</span></a>{/if}
        </div>
      </li>
    {/each}
  </ul>
  {#if offerPair}
    <div class="pair">
      <div><h2>Need help connecting both numbers?</h2>
        <p>Connect either channel above to reuse your Twilio account for the other. If you need help with one number for both, send a single request.</p>
      </div>
      <button type="button" class="button" aria-expanded={showPair} on:click={()=>showPair=!showPair}>{showPair?'Close':'Request both together'}</button>
    </div>
    {#if showPair}
      {#await import('./SupportRequests.svelte')}<p role="status">Loading…</p>{:then support}
        <svelte:component this={support.default} {tenant} {csrf} {apiPrefix} canManageBilling={ownerSetup} setupChannel="both" />
      {:catch}<p role="alert">Could not load setup. Open a channel above to try again.</p>{/await}
    {/if}
  {/if}
  {#if checked&&!loading}<span role="status" class="sr">Channel checks finished</span>{/if}
</section>
{#if testChannels.length}
  <section class="try" aria-labelledby="try-title"><h2 id="try-title">Try your assistant</h2><p>Private test. Nothing reaches customers.</p>
    {#await import('./ChannelTester.svelte')}<p role="status">Loading…</p>{:then tester}<svelte:component this={tester.default} {tenant} {csrf} {apiPrefix} channels={testChannels} {answersHref}/>{:catch}<p role="alert">The tester could not be loaded. Reload the page to try again.</p>{/await}
  </section>
{/if}

<style>
  .toolbar,.pair{display:flex;align-items:center;justify-content:space-between;gap:16px;flex-wrap:wrap;margin-bottom:16px}
  .toolbar>div,.pair>div{flex:1 1 305px}
  .pair{margin-top:18px;padding:20px;border-radius:var(--v7-radius-panel);background:var(--v7-mint-soft);border:1px solid var(--v7-mint-line)}
  button.button{cursor:pointer;font-family:inherit}
  button.button:disabled{opacity:.65;cursor:wait}
  ul{list-style:none;margin:0;padding:0;border:1px solid var(--v7-line);border-radius:var(--v7-radius-panel);background:var(--v7-surface);overflow:hidden}
  li{display:grid;grid-template-columns:auto minmax(160px,1fr) minmax(220px,1.4fr) auto;align-items:center;gap:10px 20px;padding-block:18px;padding-inline:22px;transition:background-color .14s var(--v7-ease-out)}
  li+li{border-block-start:1px solid var(--v7-line)}
  li:hover{background:color-mix(in srgb,var(--v7-canvas) 65%,var(--v7-surface))}
  .icon{display:grid;place-items:center;width:44px;height:44px;border-radius:var(--v7-radius-control);background:var(--v7-mint-soft);border:1px solid var(--v7-mint-line);color:var(--v7-on-mint)}
  h2{margin:0;font-size:var(--v7-text-md);font-weight:600;letter-spacing:-.015em;color:var(--v7-ink)}
  h2 a{color:var(--v7-ink);text-decoration:none}
  h2 a:hover{color:var(--v7-link);text-decoration:underline;text-underline-offset:3px}
  p{margin-block:4px 0;font-size:var(--v7-text-sm);line-height:1.5;color:var(--v7-muted)}
  .status-line{display:flex;flex-wrap:wrap;align-items:center;gap:8px}
  .status small{color:var(--v7-muted);font-size:var(--v7-text-xs);font-weight:600;font-variant-numeric:tabular-nums}
  .status-pill{display:inline-flex;align-items:center;gap:7px;padding-block:3px;padding-inline:10px;border-radius:var(--v7-radius-pill);border:1px solid var(--v7-line);background:var(--v7-soft);color:var(--v7-ink-soft);font-size:var(--v7-text-xs);font-weight:650}
  .status-pill[data-state=live]{background:var(--v7-mint-soft);border-color:var(--v7-mint-line);color:var(--v7-on-mint)}
  .status-pill[data-state=setup],.status-pill[data-state=paused],.status-pill[data-state=waiting]{background:var(--v7-warning-soft);border-color:var(--v7-warning-line);color:var(--v7-warning-ink)}
  .dot{width:8px;height:8px;border-radius:50%;background:var(--v7-control-line);flex:none}
  .status-pill[data-state=live] .dot{background:var(--v7-accent)}
  .status-pill[data-state=setup] .dot,.status-pill[data-state=paused] .dot{background:var(--v7-warning)}
  .status-pill[data-state=waiting] .dot{background:transparent;box-shadow:inset 0 0 0 2px var(--v7-warning)}
  .button{display:inline-flex;align-items:center;justify-content:center;min-height:44px;min-width:136px;box-sizing:border-box;padding-block:8px;padding-inline:16px;border:1px solid var(--v7-control-line);border-radius:var(--v7-radius-control);background:var(--v7-surface);color:var(--v7-ink);font-size:var(--v7-text-sm);font-weight:600;text-decoration:none;transition:background-color .15s var(--v7-ease-out),border-color .15s var(--v7-ease-out)}
  .button:hover{background:var(--v7-soft);border-color:var(--v7-accent)}
  .button.go{background:var(--v7-accent);border-color:var(--v7-accent);color:#fff}
  .button.go:hover{background:color-mix(in srgb,var(--v7-accent) 84%,var(--v7-brand-deep));border-color:color-mix(in srgb,var(--v7-accent) 84%,var(--v7-brand-deep))}
  a:focus-visible{outline:3px solid var(--v7-focus);outline-offset:2px;border-radius:var(--v7-radius-control)}
  .try{margin-block-start:32px}
  .try h2{font-size:var(--v7-text-xl)}
  .try>p{margin-block-end:16px}
  .sr{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)}
  @media(prefers-reduced-motion:reduce){li,.button{transition:none}}
  @media(max-width:860px){li{grid-template-columns:auto minmax(0,1fr);padding:18px}.status,.actions{grid-column:1/-1}.button{width:100%}}
</style>
