<script lang="ts">
  import {createEventDispatcher,onDestroy,onMount} from 'svelte';
  import {duration,sendProblem,takeoverClient,type LiveChat,type LiveMessage,type Overview} from './takeover';
  export let tenant:string;
  export let csrf:string;
  export let apiPrefix='';
  export let reference:string;
  export let channel:string;
  export let overview:Overview;
  export let messages:LiveMessage[]=[];
  const dispatch=createEventDispatcher<{changed:void}>();
  const call=takeoverClient(apiPrefix,tenant,csrf);
  const lifetime=new AbortController();
  let chat:LiveChat|undefined, closed=false, busy=false, text='', problem='', notice='', timer:ReturnType<typeof setTimeout>;
  let revision=0, refreshProblem='';
  let requestId='', requestText='', received=Date.now(), clock=Date.now();
  const ticker=setInterval(()=>{clock=Date.now();},10000);
  $: elapsed=Math.max(0,(clock-received)/1000);
  $: hold=chat?.hold??null;
  $: left=hold?hold.seconds_left-elapsed:0;
  $: windowLeft=chat?.window_seconds==null?null:chat.window_seconds-elapsed;
  $: limit=channel==='whatsapp'?1400:4000;
  $: windowOpen=windowLeft===null||windowLeft>0;
  $: canType=Boolean(hold&&(hold.mine||hold.scope==='all')&&overview.can_reply&&overview.included&&windowOpen);

  async function load() {
    if(lifetime.signal.aborted)return;
    clearTimeout(timer);
    const current=++revision;
    if(document.hidden)return;
    try {
      const data=await call<LiveChat>('/'+reference,undefined,lifetime.signal);
      if(lifetime.signal.aborted||current!==revision)return;
      chat=data;messages=data.messages;received=clock=Date.now();closed=false;refreshProblem='';
    } catch(error) {
      if(lifetime.signal.aborted||current!==revision)return;
      const code=(error as {code?:string}).code;
      if(code==='conversation_not_found'||code==='takeover_not_ready'){
        closed=true;chat=undefined;refreshProblem=(error as Error).message;
        // A WhatsApp customer can reopen the same thread by messaging again.
        if(channel!=='whatsapp'||code!=='conversation_not_found')return;
      }else{
        refreshProblem='Live chat updates paused. Retrying…';
      }
    }
    timer=setTimeout(load,closed?30000:chat?.hold?4000:10000);
  }
  async function act(action:'claim'|'release',body:object={}) {
    if(busy)return;busy=true;problem=notice='';
    try {
      await call(`/${reference}/${action}`,body,lifetime.signal);
      notice=action==='claim'?'':'The AI is answering this customer again.';
    } catch(error){if(!lifetime.signal.aborted)problem=(error as Error).message;}
    finally{busy=false;await load();dispatch('changed');}
  }
  async function send() {
    const message=text.trim();
    if(busy||!canType||!message||message.length>limit)return;
    busy=true;problem=notice='';
    // A retry of the same words reuses its reference, so it can never send twice.
    if(!requestId||requestText!==message){requestId=crypto.randomUUID();requestText=message;}
    try {
      const result=await call<{state:string;reason?:string}>(`/${reference}/reply`,{text:message,request_id:requestId},lifetime.signal);
      problem=sendProblem(result.state,result.reason);
      requestId='';
      if(result.state!=='failed'&&text.trim()===message)text='';
    } catch(error){if(!lifetime.signal.aborted)problem=(error as Error).message;}
    finally{busy=false;await load();dispatch('changed');}
  }
  function keys(event:KeyboardEvent){if(event.key==='Enter'&&!event.shiftKey&&!event.isComposing){event.preventDefault();send();}}
  const wake=()=>{if(!document.hidden)load();};
  onMount(()=>{document.addEventListener('visibilitychange',wake);load();});
  onDestroy(()=>{lifetime.abort();clearTimeout(timer);clearInterval(ticker);document.removeEventListener('visibilitychange',wake);});
</script>

<section class="reply" aria-label="Reply to this customer">
  {#if closed}
    <p class="hint" role="status">{refreshProblem}</p>
  {:else if !chat}
    <p class="hint" role="status">{refreshProblem||'Checking who is replying…'}</p>
  {:else}
    {#if refreshProblem}<p class="hint warning" role="status">{refreshProblem}</p>{/if}
    <div class="who">
      <p role="status">
        {#if !hold}<strong>The AI is replying.</strong>
        {:else if hold.mine&&hold.scope==='chat'}<strong>You are replying. The AI is silent.</strong>
        {:else if hold.scope==='all'}<strong>Your team is replying to every chat. The AI is silent.</strong>
        {:else}<strong>{hold.name} is replying. The AI is silent.</strong>{/if}
        {#if hold}<span>The AI returns in {duration(left)} if nobody replies.</span>{/if}
        {#if notice}<span>{notice}</span>{/if}
      </p>
      {#if overview.can_reply}
        <div class="buttons">
          {#if !hold&&overview.included&&windowOpen}<button type="button" class="primary" disabled={busy} on:click={()=>act('claim')}>Take over</button>{/if}
          {#if hold&&hold.scope==='chat'&&!hold.mine&&overview.owner&&overview.included&&windowOpen}<button type="button" disabled={busy} on:click={()=>act('claim',{override:true})}>Take over from {hold.name}</button>{/if}
          {#if hold&&(hold.mine||overview.owner)}<button type="button" disabled={busy} on:click={()=>act('release')}>Hand back to AI</button>{/if}
        </div>
      {/if}
    </div>
    {#if windowLeft!==null}
      <p class="hint" class:warning={windowLeft<=0}>{windowLeft>0?`WhatsApp lets you reply for another ${duration(windowLeft)}.`:'The customer needs to message you again before you can reply on WhatsApp.'}</p>
    {:else if hold&&chat.visitor_seen_seconds!==null&&chat.visitor_seen_seconds+elapsed>90}
      <p class="hint">The customer may have closed the chat. They will see your reply if they come back to it today.</p>
    {/if}
    {#if canType}
      <form on:submit|preventDefault={send}>
        <label>Your reply<textarea bind:value={text} rows="3" maxlength={limit} on:keydown={keys} placeholder="Write to the customer"></textarea></label>
        <button type="submit" class="primary" disabled={busy||!text.trim()}>{busy?'Sending…':'Send reply'}</button>
      </form>
      <p class="hint">Customers see that a person replied, but not your name.</p>
    {/if}
    {#if problem}<p class="error" role="alert">{problem}</p>{/if}
  {/if}
</section>

<style>
  .reply{display:grid;gap:12px;padding:16px 20px;border-top:1px solid var(--v7-line);background:var(--v7-surface)}
  .who{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:12px}
  .who p{display:grid;gap:4px;margin:0;font-size:var(--v7-text-sm)}
  .who span,.hint{margin:0;color:var(--v7-muted);font-size:var(--v7-text-xs);line-height:1.6}
  .warning{color:var(--v7-danger)}
  .buttons{display:flex;flex-wrap:wrap;gap:8px}
  button{min-height:44px;padding:9px 14px;border:1px solid var(--v7-control-line);border-radius:var(--v7-radius-control);background:var(--v7-surface);color:var(--v7-ink);font:inherit;font-size:var(--v7-text-sm);font-weight:600;cursor:pointer}
  button.primary{background:var(--v7-accent);border-color:var(--v7-accent);color:#fff}
  button:disabled{opacity:.6;cursor:wait}
  :is(button,textarea):focus-visible{outline:3px solid var(--v7-accent);outline-offset:3px}
  form{display:flex;align-items:end;gap:12px}
  label{display:grid;flex:1;gap:6px;min-width:0;color:var(--v7-muted);font-size:var(--v7-text-xs);font-weight:600}
  textarea{width:100%;padding:10px 12px;border:1px solid var(--v7-control-line);border-radius:var(--v7-radius-control);background:var(--v7-surface);color:var(--v7-ink);font:inherit;font-size:var(--v7-text-sm);resize:vertical}
  .error{margin:0;padding:12px 14px;border-radius:var(--v7-radius-control);background:var(--v7-danger-soft);color:var(--v7-danger);font-size:var(--v7-text-sm)}
  @media(max-width:520px){.reply{padding:14px}form{flex-direction:column;align-items:stretch}}
</style>
