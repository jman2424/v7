<script lang="ts">
  import {onMount} from 'svelte';
  export let tenant:string;
  export let apiPrefix='';
  type Report = {
    calls:number; answered:number; transfers:number; messages:number; callbacks:number; won:number|null;
    deferred:number; endings:Record<string,number>; unknown:number; completed:number; provider_failed:number;
    provider_only:number; receipts:number; answers:number; fallbacks:number; median_ms:number|null; p90_ms:number|null; fast:number;
  };
  type Sample = {checked:number; prices:{count:number;currency:string;average:string}[];
    insights:boolean; disconnected:{caller?:number;callee?:number}};
  const labels:Record<string,string> = {
    goodbye:'Caller said goodbye or pressed 9', silence:'No speech after retries', turn_limit:'Question limit',
    saved:'Message taken', followup:'Sent for review', limit:'Usage limit', unavailable:'Unavailable',
    transfer_completed:'Transfer connected', end:'Conversation ended'
  };
  let report:Report|undefined, sample:Sample|undefined;
  let busy=false, checking=false, error='', issue='';
  const controller=new AbortController();
  function seconds(ms:number|null) {
    return ms === null ? '—' : (ms/1000).toFixed(2)+' s';
  }
  async function read(view:string) {
    const query=new URLSearchParams({tenant,view});
    const res=await fetch(apiPrefix+'/admin/api/business-operations?'+query,
      {credentials:'same-origin',signal:controller.signal,cache:'no-store'});
    if(!res.ok) throw Error();
    return res.json();
  }
  async function refresh(){
    busy=true; error='';
    try{report=await read('phone_quality');}
    catch{error='Call outcomes could not be loaded. Try again.';}
    finally{busy=false;}
  }
  async function inspect(){
    checking=true; issue=''; sample=undefined;
    try{sample=await read('phone_provider');}
    catch{issue='Provider records are unavailable. Try again later.';}
    finally{checking=false;}
  }
  onMount(()=>{void refresh();return ()=>controller.abort();});
</script>

<section class="quality" aria-labelledby="quality-title">
  <header><div><h3 id="quality-title">Voice quality</h3><p class="period">Last 14 days</p></div>
    <button type="button" on:click={refresh} disabled={busy}>{busy?'Updating…':'Refresh'}</button>
  </header>
  {#if error}<p role="alert">{error}</p>{/if}
  {#if report}
    <div class="tiles">
      <article><h4>Calls started</h4><strong>{report.calls}</strong><p>{report.answered} with an answer ready for playback</p></article>
      <article><h4>Typical reply time</h4><strong>{seconds(report.median_ms)}</strong><p>90th percentile {seconds(report.p90_ms)}</p></article>
      <article><h4>Callbacks requested</h4><strong>{report.callbacks}</strong>
        <p>{report.won===null?'No linked sales data':report.won+' marked Won · '+Math.round(100*report.won/report.callbacks)+'% of callbacks'}</p></article>
      <article><h4>Transfers connected</h4><strong>{report.transfers}</strong><p>{report.messages} calls with a saved message</p></article>
    </div>
    {#if !report.calls}<p role="status">No calls recorded yet. New calls will appear here after the assistant answers.</p>{/if}
    <div class="panels">
      <article><h4>How calls ended</h4>
        {#each Object.entries(report.endings).sort((a,b)=>b[1]-a[1]) as [reason,count]}
          <div class="row"><span>{labels[reason]||'Other'}</span><b>{count}</b></div>
          <progress value={count} max={report.calls||1} aria-label={labels[reason]||'Other'}></progress>
        {/each}
        <div class="row"><span>Provider receipt only</span><b>{report.provider_only}</b></div>
        <div class="row"><span>In progress or unknown</span><b>{report.unknown}</b></div>
        <p>A missing end event can mean the caller left, the line dropped or the call is still open.</p>
      </article>
      <article><h4>Response and recovery</h4>
        <div class="row"><span>Replies ready in 1.5 seconds</span><b>{report.fast} of {report.answers}</b></div>
        <div class="row"><span>Calls deferred to the team</span><b>{report.deferred}</b></div>
        <div class="row"><span>Draco voice fallbacks</span><b>{report.fallbacks}</b></div>
        <div class="row"><span>Completed by provider</span><b>{report.receipts?report.completed:'—'}</b></div>
        <div class="row"><span>Failed, busy or cancelled</span><b>{report.receipts?report.provider_failed:'—'}</b></div>
        <p>Timing runs from saving a question to preparing playback. The phone network adds time. A completed call does not confirm the caller heard the answer.</p>
        {#if !report.receipts}<p>No final call receipts received yet.</p>{/if}
      </article>
    </div>
    <article>
      <header><h4>Twilio call costs and disconnects</h4>
        <button type="button" disabled={checking||!report.calls} on:click={inspect}>{checking?'Checking…':'Check recent calls'}</button></header>
      <p>Checks up to five recent calls with saved questions. Only inbound call charges are included. Voice generation, AI credit and transfers are separate.</p>
      {#if issue}<p role="alert">{issue}</p>{/if}
      {#if sample}
        <div aria-live="polite">
          {#each sample.prices as price}
            <div class="row"><span>Average charge over {price.count} {price.count===1?'call':'calls'}</span><b>{price.currency} {price.average}</b></div>
          {:else}<p>No confirmed inbound charges available.</p>{/each}
          {#if sample.insights && sample.checked}
            <div class="row"><span>Caller ended</span><b>{sample.disconnected.caller||0}</b></div>
            <div class="row"><span>Receiving side ended</span><b>{sample.disconnected.callee||0}</b></div>
            <div class="row"><span>Unconfirmed</span><b>{sample.checked-(sample.disconnected.caller||0)-(sample.disconnected.callee||0)}</b></div>
          {:else}<p>Disconnect direction is unavailable for this sample.</p>{/if}
        </div>
      {/if}
    </article>
  {/if}
</section>

<style>
  .quality,.tiles,.panels{display:grid;gap:16px;min-width:0;color:var(--v7-ink)}
  header,.row{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}
  h3,h4,p{margin:0}h3{font-size:1.5rem;letter-spacing:-.025em;font-weight:650}h4{font-weight:600}
  .period{margin-top:2px}
  p{color:var(--v7-muted);font-size:.85rem;line-height:1.55;margin-top:10px}
  .tiles{grid-template-columns:repeat(auto-fit,minmax(min(100%,190px),1fr))}
  .panels{grid-template-columns:repeat(auto-fit,minmax(min(100%,310px),1fr))}
  article{min-width:0;padding:20px;border:1px solid var(--v7-line);border-radius:var(--v7-radius-panel);background:var(--v7-surface)}
  .tiles h4,.row{font-size:.875rem;color:var(--v7-ink-soft)}
  strong{font-weight:600;display:block;font-size:2rem;letter-spacing:-.03em;margin-top:8px}
  .row{margin-top:14px}b,strong{font-variant-numeric:tabular-nums}b{font-weight:600;color:var(--v7-ink)}
  progress{appearance:none;width:100%;height:6px;display:block;border:0;margin-top:6px;background:var(--v7-soft);border-radius:8px}
  progress::-webkit-progress-bar{background:var(--v7-soft);border-radius:8px}
  progress::-webkit-progress-value{background:var(--v7-accent);border-radius:8px}
  progress::-moz-progress-bar{background:var(--v7-accent);border-radius:8px}
  button{border:1px solid var(--v7-control-line);background:var(--v7-soft);padding:8px 14px;border-radius:var(--v7-radius-control);font-size:.875rem;font-weight:600;min-height:44px}
  button:disabled{opacity:.6}button:focus-visible{outline:3px solid var(--v7-focus)}
</style>
