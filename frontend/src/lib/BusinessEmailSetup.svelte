<script lang="ts">
  import OwnerConnection from './OwnerConnection.svelte';
  import DraftGuard from './DraftGuard.svelte';
  import ConfirmDialog from './ConfirmDialog.svelte';
  let draftConfirmation:ConfirmDialog;
  let savedDraft='';
  import {onMount,onDestroy,createEventDispatcher} from 'svelte';
  export let direct=false;
  export let parentBusy=false;
  const dispatch=createEventDispatcher<{settings:void;connected:void}>();
  export let tenant:string;
  export let csrf:string;
  export let canManage=false;
  export let apiPrefix='';
  let address='',provider='hosted_email',revision='',state='not_started',loading=true,busy=false,disposed=false;
  let storageAvailable=false,cleanupCounts:Record<string,number>|null=null;
  let linkedByOwner=false;
  let connectionReady=false,handlingEnabled=false,inPlan=true;
  let senders:string[]=[],profileAddress='',connectedProvider='';
  let profileLookup:AbortController|undefined;
  let setup:HTMLElement;
  let lastChecked=0;
  let forwardTo:string[]=[],connectedAddress='';
  let message='',error=false;
  $: dirty=Boolean(savedDraft&&savedDraft!==JSON.stringify({address,provider}));
  $: savedMailbox=Boolean(connectedAddress&&address===connectedAddress&&provider===connectedProvider);
  const controllers=new Set<AbortController>();
  const states:Record<string,string>={not_started:'Not set up',requested:'Awaiting mailbox verification and routing',routing_configured:'Mailbox routing configured'};
  const providerHelp:Record<string,string>={google_workspace:'Ask your Google Workspace administrator to forward only this support mailbox to the verified target shown here. Keep your existing mailbox while testing.',microsoft_365:'Ask your Microsoft 365 administrator to allow forwarding for this support mailbox to the verified target shown here. Organisation policies may block external forwarding.',hosted_email:'Use your mail provider’s forwarding settings for this support address. Your operator will supply the verified target after checking ownership.',resend_inbox:'Your operator must bind the exact Resend Inbox and signed incoming webhook to this business. Entering an inbox address alone does not connect it.'};
  async function copyTarget(target:string) {
    try {await navigator.clipboard.writeText(target);message='Forwarding address copied.';error=false;}
    catch {message='Copy is unavailable. Select and copy the forwarding address shown above.';error=true;}
  }
  async function suggestProfile() {
    profileLookup?.abort();profileAddress='';
    if(!canManage||disposed||connectedAddress||senders.length)return;
    const controller=new AbortController();profileLookup=controller;controllers.add(controller);
    const timeout=setTimeout(()=>controller.abort(),8000);
    try {
      // Keep the profile's separate read permission. Never replace typed details.
      const response=await fetch(`${apiPrefix}/admin/api/profile?tenant=${encodeURIComponent(tenant)}`,{
        credentials:'same-origin',cache:'no-store',signal:controller.signal});
      if(!response.ok)return;
      const data=await response.json();
      const email=typeof data.email==='string'?data.email.trim():'';
      if(!disposed&&!controller.signal.aborted&&!connectedAddress&&!senders.length&&email.length<=254&&/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email))
        profileAddress=email;
    } catch {/* The optional suggestion must not block manual setup. */}
    finally {clearTimeout(timeout);controllers.delete(controller);}
  }
  function forwardingInstructions() {
    if(!savedMailbox||state!=='routing_configured'||forwardTo.length!==1)return '';
    return `Please forward incoming mail for ${connectedAddress} to ${forwardTo[0]}. Preserve the original sender and keep a copy in the mailbox while testing. Please confirm when the rule is active.`;
  }
  async function copyInstructions() {
    const text=forwardingInstructions();
    if(!text)return;
    try {await navigator.clipboard.writeText(text);message='Instructions copied. Share them with your mail administrator.';error=false;}
    catch {message='Copy is unavailable. Select and copy the instructions below.';error=true;}
  }
  async function request(method='GET') {
    const controller=new AbortController();controllers.add(controller);
    const timeout=setTimeout(()=>controller.abort(),20000);
    try {
      const response=await fetch(`${apiPrefix}/admin/api/business-email-setup?tenant=${encodeURIComponent(tenant)}`,{
        method,credentials:'same-origin',cache:'no-store',signal:controller.signal,
        headers:{'X-CSRF-Token':csrf,...(method==='PUT'?{'Content-Type':'application/json'}:{})},
        ...(method==='PUT'?{body:JSON.stringify({revision,settings:{address,provider,purpose:'support'}})}:{})});
      const data=await response.json();
      if(!response.ok)throw new Error(data.error==='email_setup_disable_before_change'?
        'Disable email handling before changing its connected address.':data.error==='invalid_email_setup'?
        'Check the mailbox address and provider. Use a single address without a display name.':response.status===409?
        'This address changed elsewhere. Check again before saving.':'Could not save or load email setup. Refresh and check the address and your permissions.');
      return data;
    } catch(err) {
      if(controller.signal.aborted)throw new Error('The request timed out. Refresh setup to check whether it saved before trying again. Your entered details are still here.');
      throw err;
    } finally {clearTimeout(timeout);controllers.delete(controller);}
  }
  function apply(data:any) {
    connectedAddress=data.settings.address;provider=connectedProvider=data.settings.provider;revision=data.revision;state=data.state;
    senders=Array.isArray(data.sending_addresses)?data.sending_addresses:[];
    address=connectedAddress||(canManage&&senders.length===1?senders[0]:'');
    handlingEnabled=data.handling_enabled===true;inPlan=data.in_plan!==false;
    linkedByOwner=data.connection_method==='owner_resend';
    connectionReady=data.can_enable===true;
    storageAvailable=data.storage_available;cleanupCounts=data.cleanup_counts;
    forwardTo=state==='routing_configured'?data.forward_to||[]:[];
    lastChecked=Date.now();
    savedDraft=JSON.stringify({address,provider});
  }
  async function load() {
    if(dirty&&!await draftConfirmation.ask())return;
    loading=true;error=false;message='';
    try {const data=await request();if(!disposed){apply(data);void suggestProfile();}}
    catch(err){if(!disposed){error=true;message=err instanceof Error?err.message:'Email setup is unavailable.';}}
    finally{if(!disposed)loading=false;}
  }
  async function save() {
    if(!canManage||busy||loading||!savedDraft)return;
    busy=true;message='';error=false;
    try {const data=await request('PUT');if(!disposed){apply(data);message=data.state==='routing_configured'?
      'Mailbox details saved.':
      'Setup request saved. Your platform operator must verify the mailbox and configure its routing before it can receive or send mail.';}}
    catch(err){if(!disposed){error=true;message=err instanceof Error?err.message:'Could not save setup.';}}
    finally{if(!disposed)busy=false;}
  }
  function recheckOnReturn() {
    if(document.hidden||setup?.closest('[hidden]')||disposed||busy||loading||dirty||!connectedAddress||Date.now()-lastChecked<15000)return;
    void load();
  }
  onMount(()=>{
    void load();
    document.addEventListener('visibilitychange',recheckOnReturn);
    return ()=>document.removeEventListener('visibilitychange',recheckOnReturn);
  });
  onDestroy(()=>{disposed=true;for(const controller of controllers)controller.abort();});
</script>
<DraftGuard {dirty}/><ConfirmDialog bind:this={draftConfirmation}/>

{#if direct&&canManage}
  <OwnerConnection {tenant} {csrf} {apiPrefix} channel="email" suggested={address||profileAddress}
    disabled={parentBusy||dirty||busy||loading} on:change={()=>{void load();dispatch('connected');}}/>
{/if}
<section aria-labelledby="client-email-title" class="setup" bind:this={setup}>
  <h3 id="client-email-title">{savedMailbox&&state==='routing_configured'?'Mailbox settings':direct?'Other email providers and assisted setup':'Connect your support address'}</h3>
  {#if loading}<p role="status">Loading email setup…</p>{:else}
    {#if !savedDraft}
      <button type="button" on:click={load}>Try again</button>
    {:else}
    {#if savedMailbox}
      <p><strong>{states[state]||'Check setup'}</strong> · {connectedAddress}</p>
      {#if state==='requested'}
        <p>This assisted setup is waiting for verification. You can also connect a verified Resend domain directly.</p>
      {:else if state==='routing_configured'}
        {#if forwardTo.length}
          <p>Set up forwarding from this support mailbox. Preserve the original sender and keep a copy while testing.</p>
          {#if forwardTo.length>1}<p>Ask your operator which target to use. Use one to avoid duplicate replies.</p>{/if}
          <ul>{#each forwardTo as target}<li><code>{target}</code> <button type="button" on:click={()=>copyTarget(target)}>Copy forwarding address</button></li>{/each}</ul>
          {#if forwardTo.length===1}
            <details><summary>Instructions for your mail administrator</summary>
              <p>{forwardingInstructions()}</p><button type="button" on:click={copyInstructions}>Copy instructions</button>
            </details>
          {/if}
        {:else}
          <p>V7 has a direct route for this address. Switch on handling and test it with an email from another mailbox.</p>
        {/if}
        {#if !inPlan}<p>Email needs a Business or Scale plan.</p>
        {:else if connectionReady}
          <p role="status">{handlingEnabled?'Email handling was enabled at the last check. See Activity for incoming messages.':'Review your privacy notice and choose how to handle replies.'}</p>
          <button type="button" on:click={()=>dispatch('settings')}>Open email settings</button>
        {:else if storageAvailable}<p role="status">Check workspace permissions and processing availability.</p>{/if}
      {/if}
    {:else}
      <p>Choose the address customers use. Saving requests verification from Vertex Seven and leaves your current mailbox in place.</p>
    {/if}
    {#if !storageAvailable}<p class="notice">Email is not available on this platform yet. You can save your details now.</p>{/if}
    {#if !linkedByOwner}
    <form on:submit|preventDefault={save}>
      {#if canManage&&!connectedAddress}
        {#if senders.length===1}
          <p class="notice">We filled in your configured sender. Check the address and select its provider before saving.</p>
        {:else if senders.length>1}
          <p>Choose a configured sender or type a different address.</p>
          {#each senders as sender}<button type="button" disabled={busy} aria-pressed={sender===address} on:click={()=>address=sender}>{sender}</button>{/each}
        {:else if profileAddress&&profileAddress!==address}
          <button type="button" disabled={busy} on:click={()=>address=profileAddress}>Use profile email · {profileAddress}</button>
        {/if}
      {/if}
      <label>Company support email<input type="email" bind:value={address} maxlength="254" placeholder="support@yourcompany.com" required disabled={!canManage||busy}/></label>
      <label>Where you manage this mailbox<select bind:value={provider} disabled={!canManage||busy}>
        <option value="hosted_email">Other hosted business email</option><option value="google_workspace">Google Workspace</option>
        <option value="microsoft_365">Microsoft 365</option><option value="resend_inbox">Resend Inbox</option>
      </select></label>
      {#if !savedMailbox||state!=='routing_configured'||forwardTo.length}<p class="notice">{providerHelp[provider]}</p>{/if}
      <p>Never enter your mailbox password here.</p>
      <button type="submit" disabled={!canManage||busy||savedMailbox}>{busy?'Saving…':'Save address'}</button>
      <button type="button" on:click={load} disabled={busy||loading}>Check again</button>
    </form>
    {/if}
    {#if cleanupCounts&&Object.keys(cleanupCounts).length}<h4>Recent connected-inbox cleanup</h4><ul>
      <li>Conversations moved to Trash: {cleanupCounts.retention_trashed||0}</li><li>Kept for review or newer activity: {cleanupCounts.retention_skipped||0}</li>
      <li>Reopened after newer activity: {cleanupCounts.retention_restored||0}</li><li>Outcomes requiring a provider check: {cleanupCounts.retention_failed||0}</li>
    </ul>{/if}
    {/if}
    {#if message}<p role="status" class:error>{message}</p>{/if}
  {/if}
</section>

<style>
  .setup{min-width:0;overflow-wrap:anywhere}code,button{overflow-wrap:anywhere}summary{cursor:pointer}button[aria-pressed=true]{background:var(--v7-mint-soft)}
  .setup{padding:1.25rem;border:1px solid var(--v7-line);border-radius:var(--v7-radius-panel);background:var(--v7-surface)}h3,h4{margin:.2rem 0 .8rem}p,li{line-height:1.5}li{margin:.5rem 0}form{max-width:620px}label{display:grid;gap:.4rem;margin:1rem 0}input,select,button{font:inherit;padding:.7rem;border:1px solid var(--v7-control-line);border-radius:var(--v7-radius-control);box-sizing:border-box;max-width:100%;min-width:0}button{color:var(--v7-accent-hover);background:var(--v7-canvas);cursor:pointer;min-height:44px}button:disabled{opacity:.6;cursor:not-allowed}.notice{padding:.8rem;background:var(--v7-canvas);border-radius:var(--v7-radius-control)}.error{color:var(--v7-danger)}
</style>
