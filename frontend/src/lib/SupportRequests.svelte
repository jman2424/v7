<script lang="ts">
  import {setupMessage,setupName,setupNumber,relatesTo,type SetupChannel} from './channelSetup';
  import {recordAnchor} from './workspaceSearch';
  import {onMount,onDestroy} from 'svelte';
  export let tenant:string;
  export let csrf:string;
  export let apiPrefix='';
  export let isPlatform=false;
  export let canManageBilling=false;
  export let setupChannel:''|SetupChannel='';
  let loadingRequests=true,confirmed=false;
  let profileNumber='';
  export let provider:'meta'|'twilio'='meta';
  let useExisting=true, businessNumber='', region='';
  $: channelName=setupChannel?setupName(setupChannel):'';
  $: visibleRequests=related(requests,setupChannel);
  function related(items:Request[],channel:SetupChannel|''){
    return channel?items.filter(row=>relatesTo(row,channel)):items;
  }
  async function suggestPhone(){
    const controller=new AbortController();controllers.add(controller);
    const timeout=setTimeout(()=>controller.abort(),10000);
    try{
      const response=await fetch(apiPrefix+'/admin/api/profile?tenant='+encodeURIComponent(tenant),{credentials:'same-origin',cache:'no-store',signal:controller.signal});
      if(!response.ok)return;
      const profile=await response.json();
      if(alive)profileNumber=setupNumber(profile?.phone);
    }catch{/* Manual entry works without access to a profile. */}
    finally{clearTimeout(timeout);controllers.delete(controller);}
  }
  $: pending=Boolean(setupChannel&&visibleRequests.some(row=>row.state==='needs_review'));
  type Request={id:string;kind:string;message:string;contact:string;state:string;reply:string;version:number};
  let requests:Request[]=[],message='',kind='setup',error='',notice='',busy=false,alive=true;
  let requestId=crypto.randomUUID().replaceAll('-','');
  const controllers=new Set<AbortController>();
  async function api(path='',body?:unknown){
    const controller=new AbortController();controllers.add(controller);
    const timeout=setTimeout(()=>controller.abort(),20000);
    try{
      const response=await fetch(apiPrefix+'/billing/support'+path+'?tenant='+encodeURIComponent(tenant),{credentials:'same-origin',signal:controller.signal,...(body?{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},body:JSON.stringify(body)}:{})});
      const data=await response.json();
      if(!response.ok)throw new Error(response.status===401?'Your session expired. Sign in again.':data.error==='support_daily_limit'?'You have reached the daily request limit. Email support@vertex-seven.com for help.':'Could not save or load support. Check request status before trying again.');
      return data;
    }finally{clearTimeout(timeout);controllers.delete(controller);}
  }
  async function load(){
    const data=await api();
    if(alive){requests=data.requests;loadingRequests=false;}
  }
  async function send(){
    if(busy)return;busy=true;error='';notice='';
    try{
      if(setupChannel&&(loadingRequests||pending||confirmed))return;
      const details=setupChannel?setupMessage(setupChannel,useExisting,businessNumber,region,provider):message;
      const result=await api('',{kind,message:details,request_id:requestId});
      if(!alive)return;
      confirmed=Boolean(setupChannel);
      requestId=crypto.randomUUID().replaceAll('-','');message='';
      notice='Request saved. Reference '+result.reference+'. '+(setupChannel?'We’ll check the number before connecting it.':'You can track updates below.');
      await load();
      confirmed=false;
    }
    catch(failure){if(alive)error=failure instanceof Error?failure.message:'Could not send request.';}
    finally{if(alive)busy=false;}
  }
  async function complete(row:Request){if(busy)return;busy=true;error='';try{await api('/'+row.id,{decision:'complete',version:row.version,reply:row.reply});await load();}catch(failure){if(alive)error=failure instanceof Error?failure.message:'Could not update request.';}finally{if(alive)busy=false;}}
  onMount(()=>{
    if(setupChannel&&canManageBilling)void suggestPhone();
    load().catch(()=>{if(alive)error='Support requests could not be loaded. Email support@vertex-seven.com for help.';});});
  onDestroy(()=>{alive=false;for(const controller of controllers)controller.abort();});
</script>

<section id={setupChannel?setupChannel+"-managed-setup":"billing-support"} class="support" aria-label={setupChannel?channelName+" setup":"Setup and billing support"}>
  <h2>{setupChannel?'Let us connect '+channelName+' for you':'Setup and billing support'}</h2>
  {#if setupChannel}
    <p>{setupChannel==='phone'?'Keep your published number and forward calls to your assistant, or ask for a new line.':'Use your existing business number or ask for a new one. You may need to confirm it with Meta.'} We confirm any number charges first.</p>
  {:else}
  <p>Never include passwords, card details or customer records.</p>
  <p>Locked out? Email <a href="mailto:support@vertex-seven.com">support@vertex-seven.com</a>.</p>{/if}
  {#if error}<p role="alert">{error}</p>{/if}{#if notice}<p role="status">{notice}</p>{/if}
  {#if setupChannel==='both'&&pending&&!notice}
    {#if visibleRequests.some(row=>row.state==='needs_review'&&relatesTo(row,'phone')&&relatesTo(row,'whatsapp'))}
      <p>We have your request for both channels. You can track it here or on either channel page.</p>
    {:else}
      <p>We have a setup request in progress. Check the details below before requesting a number on another channel.</p>
    {/if}
  {/if}
  {#if canManageBilling&&!pending&&!confirmed&&(!setupChannel||!loadingRequests)}<form on:submit|preventDefault={send}>
    {#if setupChannel}
      {#if setupChannel==='both'}
        <label>WhatsApp provider<select bind:value={provider} disabled={busy}><option value="meta">Meta Cloud API</option><option value="twilio">Twilio</option></select></label>
      {/if}
      <label>Which number would you like to use?<select bind:value={useExisting} disabled={busy}><option value={true}>Keep my existing business number</option><option value={false}>Request a new number</option></select></label>
      {#if useExisting}
        {#if profileNumber&&profileNumber!==businessNumber}
          <button class="suggestion" type="button" disabled={busy} on:click={()=>businessNumber=profileNumber}>Use profile number · {profileNumber}</button>
        {/if}
        <label>Existing business number<input type="tel" bind:value={businessNumber} autocomplete="tel" placeholder="+44 7700 900123" maxlength="31" required disabled={busy}/></label>{/if}
      <label>Country or region<input bind:value={region} autocomplete="country-name" maxlength="80" required disabled={busy}/></label>
    {:else}<label>What do you need?<select bind:value={kind} disabled={busy}><option value="setup">Setup assistance</option><option value="billing">Billing question</option><option value="access">Account access</option></select></label>
    <label>Tell us what you need help with<textarea bind:value={message} minlength="10" maxlength="2000" rows="3" required disabled={busy}></textarea></label>{/if}
    <button disabled={busy}>{busy?'Saving…':setupChannel?'Request '+channelName+' setup':'Send support request'}</button>
  </form>{/if}
  <div class="requests">{#each visibleRequests as row}<article id={recordAnchor('support',row.id)}><h3>{row.kind==='demo'?'Demo enquiry':row.kind==='setup'?'Setup assistance':row.kind==='billing'?'Billing question':'Account access'}</h3><p>Reference {row.id} · {row.state==='needs_review'?'Waiting for support':row.state==='completed'?'Completed':'Closed'}</p><p class="message">{row.message}</p>{#if isPlatform}<p>Contact: {row.contact}</p>{/if}{#if row.reply}<p class="message">{row.reply}</p>{/if}
    {#if isPlatform&&row.state==='needs_review'}<label>Update for the customer<textarea bind:value={row.reply} maxlength="6000" rows="2"></textarea></label><button disabled={busy} on:click={()=>complete(row)}>Save update and complete</button>{/if}
  </article>{:else}{#if !setupChannel}<p>No support requests recorded for this business.</p>{/if}{/each}</div>
</section>

<style>
  .support{padding:24px;background:var(--v7-surface);border:1px solid var(--v7-line);border-radius:var(--v7-radius-panel);scroll-margin-top:24px}h2{margin:0 0 12px}p{line-height:1.6;color:var(--v7-muted)}form,label{display:grid;gap:10px}form{gap:16px}input,textarea,select,button{font:inherit;box-sizing:border-box;max-width:100%;padding:12px;border:1px solid var(--v7-control-line);border-radius:var(--v7-radius-control);background:var(--v7-surface);color:var(--v7-ink);min-height:44px}button{cursor:pointer;justify-self:start}button:disabled{opacity:.5}article{border-top:1px solid var(--v7-line);padding:16px 0}.message{white-space:pre-wrap;overflow-wrap:anywhere}a{color:var(--v7-link)}
  .support form{max-width:560px}
  .support .suggestion{background:var(--v7-mint-soft);color:var(--v7-on-mint);border:1px solid var(--v7-mint-line);min-height:44px;overflow-wrap:anywhere}
</style>
