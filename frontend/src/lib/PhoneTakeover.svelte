<script lang="ts">
  import {onMount} from 'svelte';
  import ChannelIcon from './ChannelIcon.svelte';
  import {phoneCallState,type ActiveCalls} from './phoneTakeover';
  export let tenant:string;
  export let apiPrefix='';
  export let messagesHref:string;
  export let phoneHref='';
  let data:ActiveCalls|undefined, failed=false, busy=false, asked=false;
  let timer:ReturnType<typeof setTimeout>;
  const lifetime=new AbortController();
  $: view=phoneCallState(data,failed);
  $: call=data?.calls.find(item=>item.ref);

  async function load(){
    if(busy)return;
    clearTimeout(timer);
    if(!document.hidden){
      busy=true;
      try{
        const response=await fetch(`${apiPrefix}/admin/api/phone-calls/active?tenant=${encodeURIComponent(tenant)}`,
          {credentials:'same-origin',cache:'no-store',signal:AbortSignal.any([lifetime.signal,AbortSignal.timeout(20000)])});
        if(!response.ok)throw Error();
        data=await response.json();failed=false;
      }catch{if(!lifetime.signal.aborted){failed=true;data=undefined;}}
      finally{busy=false;}
    }
    if(!lifetime.signal.aborted)timer=setTimeout(load,20000);
  }
  onMount(()=>{
    const wake=()=>{if(!document.hidden)void load();};
    document.addEventListener('visibilitychange',wake);void load();
    return ()=>{lifetime.abort();clearTimeout(timer);document.removeEventListener('visibilitychange',wake);};
  });
</script>

<section class="phone-calls" class:live={view.live} aria-labelledby="phone-calls-title">
  <span class="mark"><ChannelIcon channel="phone"/></span>
  <div class="copy">
    <h3 id="phone-calls-title">{view.title}</h3>
    <p id="phone-calls-detail">{view.detail}</p>
    <p class="asked" role="status">{asked?view.refusal:''}</p>
  </div>
  <div class="actions">
    {#if failed}<button type="button" class="plain" disabled={busy} on:click={load}>{busy?'Checking…':'Check again'}</button>
    {:else if call}<a class="plain" href={messagesHref+'#thread-'+call.ref}>Open the call</a>
    {:else if data?.phone==='off'&&phoneHref}<a class="plain" href={phoneHref}>Phone settings</a>{/if}
    <!-- No phone route can move a live call here yet, so this stays off and says why instead of pretending. -->
    <button type="button" class="take" aria-disabled="true" aria-describedby="phone-calls-detail" on:click={()=>{asked=true;}}>Take over phone call</button>
  </div>
</section>

<style>
  .phone-calls{display:grid;grid-template-columns:auto minmax(0,1fr) auto;align-items:center;gap:12px 16px;margin-block-end:24px;padding-block:16px;padding-inline:24px;border:1px solid var(--v7-line);border-radius:var(--v7-radius-panel);background:var(--v7-surface)}
  .mark{display:grid;place-items:center;width:36px;height:36px;border:1px solid var(--v7-line);border-radius:var(--v7-radius-control);background:var(--v7-canvas);color:var(--v7-muted)}
  .live{border-color:var(--v7-mint-line)}
  .live .mark{border-color:var(--v7-mint-line);background:var(--v7-mint);color:var(--v7-brand-deep)}
  .copy{display:grid;gap:4px;min-width:0}
  h3,p{margin:0}
  h3{font-family:var(--v7-font-body);font-size:var(--v7-text-sm);font-weight:650;letter-spacing:0;color:var(--v7-ink)}
  p{max-width:68ch;font-size:var(--v7-text-xs);line-height:1.55;color:var(--v7-muted)}
  .asked{color:var(--v7-ink);font-weight:600}.asked:empty{display:none}
  .actions{display:flex;flex-wrap:wrap;gap:8px;justify-content:flex-end}
  button,a{display:inline-flex;align-items:center;justify-content:center;min-height:44px;padding-block:8px;padding-inline:14px;border:1px solid var(--v7-control-line);border-radius:var(--v7-radius-control);background:var(--v7-surface);color:var(--v7-ink);font:inherit;font-size:var(--v7-text-sm);font-weight:600;text-decoration:none;cursor:pointer}
  .plain:hover:not(:disabled){background:var(--v7-soft);border-color:var(--v7-accent)}
  .take{border-color:var(--v7-line);background:var(--v7-canvas);color:var(--v7-muted);cursor:not-allowed}
  button:disabled{opacity:.6}
  :is(a,button):focus-visible{outline:3px solid var(--v7-focus);outline-offset:2px}
  @media(max-width:720px){.phone-calls{grid-template-columns:auto minmax(0,1fr);padding-inline:18px}.actions{grid-column:1/-1}.actions>*{flex:1 1 150px}}
</style>
