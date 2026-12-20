<script lang="ts">
  import {onMount} from 'svelte';
  export let tenant: string;
  export let channel: string;
  export let csrf: string;
  export let apiPrefix = '';
  export let showControls = true;
  type State = {mode:string; email?:string; revision:string};
  type Turn = {question:string; reply:string; html?:string; outcome?:string; trace:string; version:string;
    warning?:string; source?:string; elapsed_ms:number; import_status:string; refreshed?:string; pages:number;
    website?:string; ended?:boolean; conversation_token:string};
  let state: State | undefined;
  let email='', notice='', question='', token='', error='';
  let turns:Turn[]=[];
  let busy=false, saving=false;
  const headers = {'Content-Type':'application/json','X-CSRF-Token':csrf};
  const api = (route:string) => apiPrefix+'/admin/api/'+route+'?tenant='+encodeURIComponent(tenant);
  const widget = channel==='web';
  $: starting = channel==='phone' && !token;
  $: ended = turns.at(-1)?.ended;
  async function update(mode?:string) {
    const confirm = mode==='shutdown'||mode==='disconnected';
    if (confirm && !window.confirm(widget ? 'Hide chat on your website and stop new replies? You can enable it again without reinstalling.' :
      'Stop new '+channel+' conversations in V7? Pending work may need review. Already submitted messages or calls cannot be recalled. Provider registrations and history stay in place.')) return;
    saving=true;
    notice='';
    try {
      const response=await fetch(api('channel-control/'+channel),mode?{method:'PUT',headers,body:JSON.stringify({mode,email,confirm,revision:state?.revision})}:{});
      if (!response.ok) throw new Error(response.status===409?'Another owner changed the setting. Reload before saving.':'Check the public address and your owner access.');
      state=await response.json();
      email=state?.email||'';
      notice=mode?'Saved. Changes apply to new requests.':'';
    } catch(e) {notice=e instanceof Error?e.message:'Could not load delivery controls.'}
    finally {saving=false}
  }
  onMount(()=>{if(showControls) void update()});
  async function send(){
    const message=starting?'start':question.trim();
    if(!message||busy||ended)return;
    busy=true;error='';
    try {
      const response=await fetch(api('test-agent'),{method:'POST',headers,body:JSON.stringify({message,preview:channel,conversation_token:token||undefined})});
      if(!response.ok)throw new Error(response.status===429?'Test allowance reached. Try later.':response.status===403?'Check owner access or start a new test.':'Preview unavailable. Check saved knowledge and AI availability.');
      const result:Turn=await response.json();
      turns=[...turns,{...result,question:starting?'Call opening':message}];
      token=result.conversation_token;question='';
    } catch(e){error=e instanceof Error?e.message:'Could not run this test.'}
    finally{busy=false}
  }
</script>

<section aria-label="Channel controls">
  {#if showControls && state}
    <details>
      <summary>{widget?'Widget availability':'Connection controls'} · {state.mode==='temporary'?'Temporarily down':state.mode==='shutdown'?'Shut down':state.mode==='enabled'?'Enabled in V7':'Disconnected'}</summary>
      {#if widget}
        <p>Temporarily down replaces chat with a public email link. Shut down hides the widget on reload. Both stop live replies and preserve history.</p>
        <label>Public support email<input type="email" bind:value={email} placeholder="support@example.com" maxlength="254"/></label>
        <div><button disabled={saving} on:click={()=>update('enabled')}>Enabled</button>
          <button disabled={saving||!email.trim()} on:click={()=>update('temporary')}>Temporarily down</button>
          <button disabled={saving} on:click={()=>update('shutdown')}>Shut down</button></div>
      {:else}
        <p>Disconnect stops V7 handling this channel only. Reconnect here, then check provider setup, permissions and live mode below. History stays available.</p>
        <button disabled={saving} on:click={()=>update(state?.mode==='enabled'?'disconnected':'enabled')}>{state.mode==='enabled'?'Disconnect':'Reconnect'}</button>
      {/if}
    </details>
  {/if}
  <span role="status">{notice}</span>
  {#if !widget}
    <details open={channel==='phone'}>
      <summary>Test Assistant · {channel==='whatsapp'?'WhatsApp':channel==='phone'?'Phone':'Email'}</summary>
      <p>Private simulation using saved knowledge. Model usage may apply. No sends, customer records or calls. {channel==='phone'?'Automatic mode preview. Type a transcript, 0 for help or 9 to end. No audio is tested.':''}</p>
      <div role="log" aria-live="polite">
        {#each turns as turn}
          <article><strong>{turn.question}</strong>
            <p>{#each turn.reply.split(/(https:\/\/[^\s<>"']+)/g) as part}{#if part.startsWith('https://') && channel!=='phone'}<a href={part} target="_blank" rel="noreferrer">{part}</a>{:else}{part}{/if}{/each}</p>
            {#if turn.html}<details><summary>HTML version</summary><iframe title="Simulated email" sandbox="" srcdoc={turn.html}></iframe></details>{/if}
            <small>{turn.outcome||'answer'} · {turn.elapsed_ms} ms · {turn.source||'Saved knowledge'} · {turn.version} · Trace {turn.trace}</small>
            {#if turn.warning}<p>{turn.warning}</p>{/if}
          </article>
        {/each}
      </div>
      {#if turns.length}{@const info=turns[turns.length-1]}<small>{info.import_status} · {info.pages} pages · {info.website||''} {info.refreshed||''}</small>{/if}
      <form on:submit|preventDefault={send}>
        {#if !starting && !ended}<label>{channel==='phone'?'Caller transcript':'Customer message'}<textarea bind:value={question} maxlength="4000" rows="2" required></textarea></label>{/if}
        {#if !ended}<button disabled={busy}>{busy?'Preparing…':starting?'Start simulated call':'Test reply'}</button>{/if}
        <button type="button" disabled={busy} on:click={()=>{token='';turns=[];question='';error=''}}>New test</button>
      </form>
      {#if error}<p role="alert">{error}</p>{/if}
    </details>
  {/if}
</section>
<style>
 section{border:1px solid #cadbd4;background:white;border-radius:14px;padding:1rem;margin-block:1rem;color:#12382f;overflow-wrap:anywhere}
 details+span,small{display:block;color:#425f56;font-size:.85rem}summary{cursor:pointer;font-weight:650;padding:.5rem}
 label{display:grid;gap:.4rem;margin-block:.8rem}input,textarea,iframe{width:100%;box-sizing:border-box;padding:.75rem;border:1px solid #abc4b7;border-radius:.65rem}
 button{margin:.3rem;padding:.65rem .85rem;border-radius:.7rem;border:1px solid #98b8ab;background:#e7f7ef;color:#104336;cursor:pointer}
 article{border-left:3px solid #2d9478;padding:.8rem;margin-block:.7rem;background:#f7faf8}article p{white-space:pre-wrap}a{color:#00604c;text-decoration:underline}
</style>
