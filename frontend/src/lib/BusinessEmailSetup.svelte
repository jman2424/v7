<script lang="ts">
  import DraftGuard from './DraftGuard.svelte';
  import ConfirmDialog from './ConfirmDialog.svelte';
  let draftConfirmation:ConfirmDialog;
  let savedDraft='';
  import {onMount,onDestroy} from 'svelte';
  export let tenant:string;
  export let csrf:string;
  export let canManage=false;
  export let apiPrefix='';
  let address='',provider='hosted_email',revision='',state='not_started',loading=true,busy=false,disposed=false;
  let storageAvailable=false,cleanupCounts:Record<string,number>|null=null;
  let connectionReady=false;
  let forwardTo:string[]=[],connectedAddress='';
  let message='',error=false;
  $: dirty=Boolean(savedDraft&&savedDraft!==JSON.stringify({address,provider}));
  const controllers=new Set<AbortController>();
  const states:Record<string,string>={not_started:'Not set up',requested:'Awaiting mailbox verification and routing',routing_configured:'Mailbox routing configured'};
  const providerHelp:Record<string,string>={google_workspace:'Ask your Google Workspace administrator to forward only this support mailbox to the verified target shown here. Keep your existing mailbox while testing.',microsoft_365:'Ask your Microsoft 365 administrator to allow forwarding for this support mailbox to the verified target shown here. Organisation policies may block external forwarding.',hosted_email:'Use your mail provider’s forwarding settings for this support address. Your operator will supply the verified target after checking ownership.',resend_inbox:'Your operator must bind the exact Resend Inbox and signed incoming webhook to this business. Entering an inbox address alone does not connect it.'};
  async function copyTarget(target:string) {
    try {await navigator.clipboard.writeText(target);message='Forwarding address copied.';error=false;}
    catch {message='Copy is unavailable. Select and copy the forwarding address shown above.';error=true;}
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
        'Disable email handling before changing its connected address.':'Could not save or load email setup. Refresh and check the address and your permissions.');
      return data;
    } catch(err) {
      if(controller.signal.aborted)throw new Error('The request timed out. Refresh setup to check whether it saved before trying again. Your entered details are still here.');
      throw err;
    } finally {clearTimeout(timeout);controllers.delete(controller);}
  }
  function apply(data:any) {
    address=data.settings.address;connectedAddress=address;provider=data.settings.provider;revision=data.revision;state=data.state;
    connectionReady=data.can_enable===true;
    storageAvailable=data.storage_available;cleanupCounts=data.cleanup_counts;
    forwardTo=data.forward_to||[];
    savedDraft=JSON.stringify({address,provider});
  }
  async function load() {
    if(dirty&&!await draftConfirmation.ask())return;
    loading=true;error=false;message='';
    try {const data=await request();if(!disposed)apply(data);}
    catch(err){if(!disposed){error=true;message=err instanceof Error?err.message:'Email setup is unavailable.';}}
    finally{if(!disposed)loading=false;}
  }
  async function save() {
    if(!canManage||busy)return;
    busy=true;message='';error=false;
    try {const data=await request('PUT');if(!disposed){apply(data);message=data.state==='routing_configured'?
      'Setup saved. Check the connection and choose your reply and retention settings below.':
      'Setup request saved. Your platform operator must verify the mailbox and configure its routing before it can receive or send mail.';}}
    catch(err){if(!disposed){error=true;message=err instanceof Error?err.message:'Could not save setup.';}}
    finally{if(!disposed)busy=false;}
  }
  onMount(load);
  onDestroy(()=>{disposed=true;for(const controller of controllers)controller.abort();});
</script>
<DraftGuard {dirty}/><ConfirmDialog bind:this={draftConfirmation}/>

<section aria-labelledby="client-email-title" class="setup">
  <h3 id="client-email-title">Set up your company’s support email</h3>
  <p>Connect a support address your business controls. Replies use this account’s saved business knowledge, policies and approved links.</p>
  <ol>
    <li><strong>Save your support address.</strong> Enter the address customers already email. Your operator verifies it with Resend and supplies the forwarding destination if your mailbox needs one.</li>
    <li><strong>Check the connection.</strong> Once forwarding is in place, refresh the status here. Send a question from a different mailbox so V7 can identify it as an incoming customer enquiry.</li>
    <li><strong>Choose who replies.</strong> Select Automatic, confirm the privacy notice, enable email and save. Try a question from your published FAQs. Check the sender’s inbox for the reply and Activity for the outcome. Choose Review if every draft should wait for you.</li>
  </ol>
  {#if loading}<p role="status">Loading email setup…</p>{:else}
    <p><strong>{states[state]||'Check setup'}</strong></p>
    {#if state==='routing_configured'}<p role="status">{connectionReady?'Mailbox routing and processing prerequisites are configured.':'Mailbox routing is saved. Check worker, channel access and queue availability before enabling processing.'}</p>{/if}
    {#if forwardTo.length&&address===connectedAddress}<p>After your operator confirms verification, forward support enquiries from <strong>{connectedAddress}</strong> to:</p><ul>{#each forwardTo as target}<li><code>{target}</code> <button type="button" on:click={()=>copyTarget(target)}>Copy forwarding address</button></li>{/each}</ul><p>V7 replies from your approved business address. Forward only the mailbox or messages you want the assistant to handle.</p>{/if}
    {#if !storageAvailable}<p class="notice">The platform’s email queue storage is not available yet. You can prepare setup, but live processing must remain off until the operator provisions it.</p>{/if}
    <form on:submit|preventDefault={save}>
      <label>Company support email<input type="email" bind:value={address} maxlength="254" placeholder="support@yourcompany.com" required disabled={!canManage||busy}/></label>
      <label>Where you manage this mailbox<select bind:value={provider} disabled={!canManage||busy}>
        <option value="hosted_email">Other hosted business email</option><option value="google_workspace">Google Workspace</option>
        <option value="microsoft_365">Microsoft 365</option><option value="resend_inbox">Resend Inbox</option>
      </select></label>
      <p class="notice">{providerHelp[provider]}</p>
      <p>Use an address you are authorised to connect. A verified sending domain or approved sender is required; entering an address does not prove ownership. Do not enter your mailbox password or API keys here.</p>
      <button type="submit" disabled={!canManage||busy}>{busy?'Saving…':'Save support email setup'}</button>
      <button type="button" on:click={load} disabled={busy||loading}>Refresh connection status</button>
    </form>
    {#if message}<p role="status" class:error>{message}</p>{/if}
    <p class="notice">V7 answers routine business support questions. Account access, refunds, cancellations and other consequential requests need the configured verification and approval steps. A sender address is not account authentication.</p>
    {#if cleanupCounts&&Object.keys(cleanupCounts).length}<h4>Recent connected-inbox cleanup</h4><ul>
      <li>Conversations moved to Trash: {cleanupCounts.retention_trashed||0}</li><li>Kept for review or newer activity: {cleanupCounts.retention_skipped||0}</li>
      <li>Reopened after newer activity: {cleanupCounts.retention_restored||0}</li><li>Outcomes requiring a provider check: {cleanupCounts.retention_failed||0}</li>
    </ul>{/if}
  {/if}
</section>

<style>
  .setup{padding:1.25rem;border:1px solid var(--v7-line);border-radius:var(--v7-radius-panel);background:var(--v7-surface)}h3,h4{margin:.2rem 0 .8rem}p,li{line-height:1.5}li{margin:.5rem 0}form{max-width:620px}label{display:grid;gap:.4rem;margin:1rem 0}input,select,button{font:inherit;padding:.7rem;border:1px solid var(--v7-control-line);border-radius:var(--v7-radius-control);box-sizing:border-box;max-width:100%;min-width:0}button{color:var(--v7-accent-hover);background:var(--v7-canvas);cursor:pointer;min-height:44px}button:disabled{opacity:.6;cursor:not-allowed}.notice{padding:.8rem;background:var(--v7-canvas);border-radius:var(--v7-radius-control)}.error{color:var(--v7-danger)}
</style>
