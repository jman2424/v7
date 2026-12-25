<script lang="ts">
  import {onMount} from 'svelte';
  import {afterNavigate} from '$app/navigation';
  import type {Pane} from './channelStatus';
  import type {TestChannel} from './testScenarios';
  export let tenant:string;
  export let csrf:string;
  export let apiPrefix='';
  export let channel:'phone'|'email'|'whatsapp';
  export let panel='';
  export let canTest=false;
  export let showControls=false;
  export let canManage=false;
  export let canReadSettings=false;
  export let isPlatform=false;
  export let ownerSetup=false;
  export let answersHref='';
  export let billingHref='';
  const labels:Record<string,string>={setup:'Set up',settings:'Settings',campaigns:'Campaigns',share:'Link & QR code',test:'Test',activity:'Activity',quality:'Voice quality'};
  $: panes=(channel==='whatsapp'?['setup','settings','share','test']:channel==='email'?['setup','settings','campaigns','test','activity']:['setup','settings','test','activity','quality']).filter(item=>(item!=='test'||canTest)&&(item!=='campaigns'||canManage)&&(item!=='settings'||channel!=='whatsapp'||canReadSettings)) as Pane[];
  let pane:Pane='setup';
  let testOpened=false,campaignsOpened=false;
  let whatsappSenders:string[]=[];
  let page:HTMLElement;
  $: if(panel)open(panel==='review'?'activity':panel);
  function open(name:string){
    if(!panes.includes(name as Pane))return;
    pane=name as Pane;
    if(pane==='test')testOpened=true;
    if(pane==='campaigns')campaignsOpened=true;
  }

  // Links and workspace search can point at something inside another tab.
  function reveal() {
    const id=window.location.hash.slice(1).split('~')[0].split('.').pop()||'';
    if(!id)return;
    const show=()=>{
      const node=document.getElementById(id.replace(/^jump-/,''))||page?.querySelector(`[data-workspace-section="${CSS.escape(id)}"]`);
      const name=node?.closest<HTMLElement>('[data-pane]')?.dataset.pane;
      if(!name||!page?.contains(node))return false;
      open(name);return true;
    };
    if(id==='campaigns')campaignsOpened=true;
    if(show())return;
    const observer=new MutationObserver(()=>{if(show())observer.disconnect();});
    observer.observe(page,{childList:true,subtree:true});
    setTimeout(()=>observer.disconnect(),20000);
  }
  onMount(()=>{reveal();window.addEventListener('hashchange',reveal);return ()=>window.removeEventListener('hashchange',reveal);});
  afterNavigate(reveal);
</script>

<div class="channel-page" bind:this={page}>
  <nav class="panes" aria-label="Channel views">{#each panes as item}<button type="button" class:active={pane===item} aria-pressed={pane===item} on:click={()=>open(item)}>{labels[item]}</button>{/each}</nav>

  {#if channel==='whatsapp'}
    <div data-pane="setup" hidden={pane!=='setup'}>{#await import('./WhatsAppConnection.svelte')}<p role="status">Loading…</p>{:then connection}<svelte:component this={connection.default} {ownerSetup} {tenant} {csrf} {apiPrefix} {canTest} {open} bind:whatsappSenders/>{:catch}<p role="alert">This view could not be loaded. Reload the page to try again.</p>{/await}</div>
    <div data-pane="share" hidden={pane!=='share'}>{#await import('./WhatsAppQr.svelte') then share}<svelte:component this={share.default} {tenant} {csrf} {apiPrefix} {whatsappSenders}/>{:catch}<p role="alert">This view could not be loaded. Reload the page to try again.</p>{/await}</div>
    {#if canReadSettings}<div data-pane="settings" hidden={pane!=='settings'}>{#await import('./MessageLimit.svelte') then limit}<svelte:component this={limit.default} {tenant} {csrf} channel="whatsapp" canEdit={canManage} {apiPrefix}/>{:catch}<p role="alert">This view could not be loaded. Reload the page to try again.</p>{/await}</div>{/if}
  {:else}
    {#await import('./BusinessHub.svelte')}<p role="status">Loading…</p>{:then hub}<svelte:component this={hub.default} {channel} {pane} initialReview={panel==='review'} {ownerSetup} {billingHref} showRules={false} {tenant} {csrf} {isPlatform} {canManage} {apiPrefix} on:open={(event)=>open(event.detail)}/>{:catch}<p role="alert">This view could not be loaded. Reload the page to try again.</p>{/await}
    {#if campaignsOpened}<div data-pane="campaigns" hidden={pane!=='campaigns'}>{#await import('./EmailCampaigns.svelte')}<p role="status">Loading…</p>{:then campaigns}<svelte:component this={campaigns.default} {tenant} {csrf} {canManage} {apiPrefix}/>{:catch}<p role="alert">Campaigns could not be loaded. Reload the page to try again.</p>{/await}</div>{/if}
  {/if}

  {#if channel==='phone' && pane==='quality'}
    {#key tenant}
      {#await import('./PhoneQuality.svelte')}<p role="status">Loading call outcomes…</p>
      {:then quality}<svelte:component this={quality.default} {tenant} {apiPrefix}/>
      {:catch}<p role="alert">Voice quality could not be loaded. Reload to try again.</p>{/await}
    {/key}
  {/if}
  {#if showControls}<div data-pane="settings" hidden={pane!=='settings'}>{#await import('./ChannelTools.svelte') then tools}<svelte:component this={tools.default} {tenant} {csrf} {channel} {apiPrefix}/>{/await}</div>{/if}
  {#if testOpened&&canTest}<div data-pane="test" id="channel-test" hidden={pane!=='test'}>{#await import('./ChannelTester.svelte')}<p role="status">Loading…</p>{:then tester}<svelte:component this={tester.default} {tenant} {csrf} {apiPrefix} {answersHref} channels={[channel as TestChannel]}/>{:catch}<p role="alert">The tester could not be loaded. Reload the page to try again.</p>{/await}</div>{/if}
</div>

<style>
  .channel-page{display:grid;gap:20px;min-width:0}
  .channel-page>div{min-width:0}
  .panes{display:flex;gap:6px;overflow-x:auto;padding:5px;border:1px solid var(--v7-line);border-radius:var(--v7-radius-panel);background:var(--v7-surface);width:fit-content;max-width:100%;box-sizing:border-box}
  .panes button{flex:none;min-height:44px;padding-block:8px;padding-inline:16px;border:1px solid transparent;border-radius:var(--v7-radius-control);background:transparent;color:var(--v7-muted);font:inherit;font-size:var(--v7-text-sm);font-weight:600;cursor:pointer;transition:background-color .15s var(--v7-ease-out),color .15s var(--v7-ease-out),border-color .15s var(--v7-ease-out)}
  .panes button:hover{background:var(--v7-soft);color:var(--v7-ink)}
  .panes button.active{background:var(--v7-mint-soft);border-color:var(--v7-mint-line);color:var(--v7-on-mint);font-weight:650}
  .panes button:focus-visible{outline:3px solid var(--v7-focus);outline-offset:2px}
  @media(prefers-reduced-motion:reduce){.panes button{transition:none}}
</style>
