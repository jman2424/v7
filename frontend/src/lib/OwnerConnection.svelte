<script lang="ts">
  import {createEventDispatcher,onDestroy,onMount} from 'svelte';
  import {setupNumber} from './channelSetup';

  type Channel='phone'|'email'|'whatsapp';
  type State={channel:Channel;revision:string;connected:boolean;enabled:boolean;recipient:string;
    blocked:string;endpoint:string;status_url:string;reuse?:string};
  export let channel:Channel;
  export let tenant:string;
  export let csrf:string;
  export let apiPrefix='';
  export let disabled=false;
  export let suggested='';
  const dispatch=createEventDispatcher<{change:boolean}>();
  let state:State|null=null,account='',token='',recipient='',error='',notice='';
  let busy=false,disposed=false,confirmed=false,removing=false,reuse=false;
  let controller:AbortController|undefined;
  const names={phone:'calls',whatsapp:'WhatsApp',email:'email'};
  $: email=channel==='email';
  $: provider=email?'Resend':'Twilio';
  const help:Record<string,string>={
    invalid_twilio_details:'Check the Account SID and Auth Token for the account that owns this number.',
    invalid_resend_key:'Enter a Resend API key for the account that manages this domain.',
    invalid_connection:'Check your address or number and the provider details.',
    invalid_number:'Enter a number with its country code, for example +44 7700 900123.',
    provider_access_denied:'The provider declined access. Check your account, key and permissions.',
    provider_rate_limited:'Your provider needs a short pause. Wait a minute and try again.',
    provider_unavailable:'We could not verify the provider. Check your account settings and try again.',
    number_not_found:'This account does not list that number. Check its country code and Twilio account.',
    callback_required:'Set the incoming webhook below in Twilio, choose HTTP POST, save and try again.',
    voice_unavailable:'This Twilio number does not support voice calls.',
    sender_not_online:'Finish WhatsApp registration in Twilio. Try again when your sender is online.',
    webhook_disabled:'Enable the V7 webhook in Resend and subscribe it to email.received, then reconnect.',
    provider_page_limit:'This account has too many webhooks to safely add another. Review them in Resend.',
    domain_not_ready:'In Resend, verify this exact domain and enable both sending and receiving before connecting.',
    route_in_use:'This address or number is already linked. Disconnect it from its current workspace first.',
    connection_changed:'Connection details changed. Refresh to see the latest setup.',
    disable_first:'Switch off handling in Settings before changing this connection.',
    workspace_paused:'Your workspace or this channel is paused. Review its status before connecting.',
    provider_disabled:'Twilio WhatsApp is unavailable on this platform.',
    channel_restricted:'Your workspace policy restricts this channel.',
    channel_not_in_plan:'This channel is outside your current plan.',
    worker_unavailable:'Processing is unavailable. You can retry when the service is running.',
    https_required:'A public HTTPS address is required before connecting.',
    connection_unavailable:'Connection checks are unavailable. Refresh and try again.'
  };
  async function request(action:'read'|'connect'|'disconnect'){
    if(disposed||busy)return;
    const read=action==='read';
    if(!read&&(disabled||!confirmed||!state))return;
    let value=recipient.trim();
    error='';notice='';
    if(action==='connect'&&!email){
      value=setupNumber(value);
      if(!value){error=help.invalid_number;return;}
    }
    const payload=read?null:{action,channel,revision:state?.revision,confirmed,
      ...(action==='connect'?{recipient:value,...(reuse?{reuse:true}:{token:token.trim(),...(email?{}:{account:account.trim()})})}:{})};
    busy=true;
    token='';
    const signal=new AbortController();controller=signal;
    const timer=setTimeout(()=>signal.abort(),35000);
    try{
      const path=apiPrefix+'/admin/api/channel-connections?tenant='+encodeURIComponent(tenant)+'&channel='+channel;
      const result=await fetch(path,{method:read?'GET':'POST',credentials:'same-origin',cache:'no-store',signal:signal.signal,
        ...(read?{}:{headers:{'X-CSRF-Token':csrf,'Content-Type':'application/json'},body:JSON.stringify(payload)})});
      const data=await result.json();
      if(disposed)return;
      if(!result.ok||data.channel!==channel){
        error=help[data.error]||help.connection_unavailable;
        return;
      }
      state=data;
      account='';confirmed=false;removing=false;reuse=false;
      recipient=data.recipient||suggested||(!email&&data.reuse)||'';
      if(!read){
        notice=action==='connect'?'Provider verified.':'Connection removed from V7.';
        dispatch('change',data.connected);
      }
    }catch{
      if(!disposed)error='Could not confirm the result. Refresh the connection before trying again.';
    }finally{clearTimeout(timer);if(!disposed)busy=false;}
  }
  async function copy(text:string){
    try{await navigator.clipboard.writeText(text);notice='Copied to clipboard.';}
    catch{notice='Select the address above and copy it manually.';}
  }
  onMount(()=>{void request('read');});
  onDestroy(()=>{disposed=true;controller?.abort();token='';account='';});
</script>

{#if state?.blocked!=='managed_route'}
<section class="direct" aria-label={'Connect '+names[channel]+' yourself'} aria-busy={busy}>
  <header><h3>{state?.connected?provider+' connected':'Connect '+names[channel]+' yourself'}</h3>
    <button type="button" disabled={busy} on:click={()=>request('read')}>Refresh connection</button>
  </header>
  {#if !state}
    {#if !error}<p role="status">Checking connection…</p>{/if}
  {:else if state.connected}
    <p><strong dir="ltr">{state.recipient}</strong></p>
    {#if state.blocked}
      <p role="alert">{help[state.blocked]||help.connection_unavailable}</p>
    {:else}
      <p>{channel==='whatsapp'?'Send a message from another number to test your assistant.':state.enabled?
        'Handling is on. Test the connection and check Activity.':'Review privacy and reply settings, then switch on handling when ready.'}</p>
    {/if}
    {#if state.enabled}
      <p>{help.disable_first}</p>
    {:else if !removing}
      <button type="button" disabled={disabled||busy} on:click={()=>{removing=true;confirmed=false;}}>Disconnect from V7</button>
    {:else}
      <p>{email?'Remove the V7 webhook in Resend too.':'Change your incoming webhook in Twilio too.'} Your provider account and billing stay unchanged.</p>
      <label class="check"><input type="checkbox" bind:checked={confirmed} disabled={busy}/>Stop routing this channel to V7.</label>
      <div class="row">
        <button type="button" disabled={disabled||busy||!confirmed} on:click={()=>request('disconnect')}>Confirm disconnect</button>
        <button type="button" disabled={busy} on:click={()=>{removing=false;confirmed=false;}}>Cancel</button>
      </div>
    {/if}
  {:else if state.blocked}
    <p>{help[state.blocked]||help.connection_unavailable}</p>
  {:else}
    {#if email}
      <p>Use a <a href="https://resend.com/domains" target="_blank" rel="noopener noreferrer">verified Resend domain ↗</a> with sending and receiving enabled. You can use a dedicated subdomain to keep your existing inbox.</p>
      <p>V7 will register an incoming email webhook for this workspace. Resend may deliver events for other addresses on the account. V7 only processes the connected address.</p>
    {:else}
      <p>{channel==='phone'?'Open your voice number in Twilio. Under “A call comes in”, choose Webhook.':'Register your WhatsApp sender in Twilio. Open its messaging endpoint settings.'}
        <a href={channel==='phone'?'https://console.twilio.com/us1/develop/phone-numbers/manage/incoming':'https://console.twilio.com/us1/develop/sms/senders/whatsapp-senders'} target="_blank" rel="noopener noreferrer">Open Twilio ↗</a></p>
      <p>Save this incoming address with <strong>HTTP POST</strong>. Changing an existing webhook redirects traffic from your current service.</p>
      <div class="row"><code dir="ltr">{state.endpoint}</code><button type="button" on:click={()=>copy(state?.endpoint||'')}>Copy webhook</button></div>
      {#if state.status_url}
        <details><summary>Optional status callback</summary>
          <div class="row"><code dir="ltr">{state.status_url}</code><button type="button" on:click={()=>copy(state?.status_url||'')}>Copy status URL</button></div>
        </details>
      {/if}
    {/if}
    <form on:submit|preventDefault={()=>request('connect')} autocomplete="off">
      <fieldset disabled={busy||disabled}>
        {#if email}
          <label>Resend support address<input type="email" autocomplete="off" required bind:value={recipient} placeholder="support@mail.example.com" maxlength="254" /></label>
        {:else}
          <label>{channel==='phone'?'Twilio voice number':'Twilio WhatsApp number'}<input type="tel" required bind:value={recipient} placeholder="+44 7700 900123" maxlength="32"/></label>
          {#if state.reuse}
            <label class="check"><input type="checkbox" bind:checked={reuse} on:change={()=>{token='';account='';}}/>Use my connected Twilio account for {state.reuse}</label>
          {/if}
          {#if !reuse}<label>Twilio Account SID<input required dir="ltr" bind:value={account} maxlength="34" placeholder="AC…" autocomplete="off" spellcheck="false"/></label>{/if}
        {/if}
        {#if !reuse}
          <label>{email?'Resend API key':'Twilio Auth Token'}<input required type="password" autocomplete="new-password" spellcheck="false" bind:value={token} maxlength="190"/></label>
          <small>{email?'Use a dedicated full-access key to verify the domain and manage the webhook.':'Use the account that owns the number. A dedicated Twilio subaccount limits access.'}
            <a href={email?'https://resend.com/api-keys':'https://console.twilio.com/'} target="_blank" rel="noopener noreferrer">Find credentials ↗</a> V7 stores credentials encrypted.</small>
        {/if}
        <label class="check"><input type="checkbox" bind:checked={confirmed} required/>
          {email?'I authorise V7 to connect this mailbox and create or reuse a Resend webhook.':channel==='whatsapp'?'I authorise V7 to answer on this number under my current settings. Provider charges may apply.':'I manage this number and authorise V7 to verify and connect it. I will switch calls on separately.'}
        </label>
        <button class="primary" type="submit" disabled={!confirmed}>{busy?'Checking…':'Verify and connect '+provider}</button>
      </fieldset>
    </form>
    {#if disabled}<p>Save your current changes before connecting.</p>{/if}
  {/if}
  {#if error}<p role="alert">{error}</p>{/if}
  {#if notice}<p role="status">{notice}</p>{/if}
</section>
{/if}

<style>
  .direct{padding:clamp(16px,3vw,24px);border:1px solid var(--v7-mint-line);background:var(--v7-surface);border-radius:var(--v7-radius-panel);display:grid;gap:14px;min-width:0;overflow-wrap:anywhere}
  header,.row{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:10px}
  h3,p,fieldset{margin:0}
  p,small,label,summary{line-height:1.55}
  fieldset{display:grid;gap:14px;padding:0;border:0;min-width:0;max-width:580px}
  code{flex:1 1 240px;min-width:0}
  label{display:grid;gap:5px}
  label.check{display:flex;align-items:flex-start;gap:10px}
  input:not([type=checkbox]),button{box-sizing:border-box;min-width:0;padding:11px 14px;min-height:44px;font:inherit;border:1px solid var(--v7-control-line);background:var(--v7-surface);border-radius:var(--v7-radius-control);color:var(--v7-ink)}
  input[type=checkbox]{flex:none;width:18px;height:18px;margin:3px 0}
  input:not([type=checkbox]){width:100%}
  button,summary{cursor:pointer}
  button{justify-self:start}
  button.primary{background:var(--v7-accent);color:white;border-color:transparent}
  button:disabled{opacity:.55;cursor:wait}
  a{color:var(--v7-link)}
  [role=alert]{color:var(--v7-danger)}
</style>
