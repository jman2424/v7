<script lang="ts">
  import {onMount} from 'svelte';
  export let tenant: string;
  export let channel: string;
  export let csrf: string;
  export let apiPrefix = '';
  type State = {mode:string; email?:string; revision:string};
  let state: State | undefined;
  let email='', notice='', saving=false;
  const headers = () => ({'Content-Type':'application/json','X-CSRF-Token':csrf});
  const api = (route:string) => apiPrefix+'/admin/api/'+route+'?tenant='+encodeURIComponent(tenant);
  const widget = channel==='web';
  async function update(mode?:string) {
    const confirm = mode==='shutdown'||mode==='disconnected';
    if (confirm && !window.confirm(widget ? 'Hide chat on your website and stop new replies? You can enable it again without reinstalling.' :
      'Stop new '+channel+' conversations in V7? Pending work may need review. Already submitted messages or calls cannot be recalled. Provider registrations and history stay in place.')) return;
    saving=true;
    notice='';
    try {
      const response=await fetch(api('channel-control/'+channel),mode?{method:'PUT',headers:headers(),body:JSON.stringify({mode,email,confirm,revision:state?.revision})}:{});
      if (!response.ok) throw new Error(!mode?'Could not load delivery controls.':response.status===409?'Another owner changed the setting. Reload before saving.':'Check the public address and your owner access.');
      state=await response.json();
      email=state?.email||'';
      notice=mode?'Saved. Changes apply to new requests.':'';
    } catch(e) {notice=e instanceof Error?e.message:'Could not load delivery controls.'}
    finally {saving=false}
  }
  onMount(()=>{void update()});
</script>

{#if state}
<section aria-label="Channel availability">
  <div class="line">
    <p><span class="dot" class:off={state.mode!=='enabled'} aria-hidden="true"></span><strong>{widget?'Website chat':'New conversations'}: {state.mode==='enabled'?'on':state.mode==='temporary'?'paused, email shown':widget?'hidden':'paused'}</strong></p>
    {#if state.mode==='enabled'}{#if !widget}<button disabled={saving} on:click={()=>update('disconnected')}>Pause this channel</button>{/if}{:else}<button disabled={saving} on:click={()=>update('enabled')}>Turn back on</button>{/if}
  </div>
  {#if widget}<details><summary>Pause or hide the chat</summary>
    <label>Email address to show instead<input type="email" bind:value={email} placeholder="support@example.com" maxlength="254"/></label>
    <div class="buttons"><button disabled={saving||!email.trim()} on:click={()=>update('temporary')}>Show email instead</button><button disabled={saving} on:click={()=>update('shutdown')}>Hide the chat</button></div>
  </details>{/if}
</section>
{/if}
<p class="result" role="status">{notice}</p>
<style>
 section{padding:14px 18px;border:1px solid var(--v7-line);border-radius:var(--v7-radius-panel);background:var(--v7-surface);color:var(--v7-ink)}.line{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:12px}.line p{display:flex;align-items:center;gap:10px;margin:0;font-size:var(--v7-text-sm)}strong{font-weight:600}
 .dot{width:9px;height:9px;border-radius:50%;background:var(--v7-accent)}.dot.off{background:var(--v7-signal);box-shadow:0 0 0 1px var(--v7-warning)}summary{display:inline-flex;align-items:center;min-height:44px;font-size:var(--v7-text-sm);color:var(--v7-link);cursor:pointer}label{display:grid;gap:8px;max-width:420px;margin:4px 0 12px;font-size:var(--v7-text-sm);font-weight:600}
 input{min-height:44px;padding:10px 12px;border:1px solid var(--v7-control-line);border-radius:var(--v7-radius-control);background:var(--v7-surface);color:var(--v7-ink);font:inherit;box-sizing:border-box;min-width:0}.buttons{display:flex;flex-wrap:wrap;gap:8px;padding-bottom:6px}button{min-height:44px;padding:8px 14px;border:1px solid var(--v7-control-line);border-radius:var(--v7-radius-control);background:var(--v7-surface);color:var(--v7-ink);font:inherit;font-size:var(--v7-text-sm);font-weight:600;cursor:pointer}button:hover:not(:disabled){background:var(--v7-soft)}button:disabled{opacity:.55;cursor:not-allowed}
 .result{margin:8px 0 0;font-size:var(--v7-text-sm);color:var(--v7-muted)}.result:empty{display:none}button:focus-visible,input:focus-visible,summary:focus-visible{outline:3px solid var(--v7-focus);outline-offset:3px}
</style>
