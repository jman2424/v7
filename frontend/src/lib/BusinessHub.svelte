<script lang="ts">
  import {recordAnchor} from './workspaceSearch';
  import { businessLabel } from './businessLabel';
  import {onMount,onDestroy,createEventDispatcher} from 'svelte';
  import {hubStatus,type Pane} from './channelStatus';
  import SupportRequests from './SupportRequests.svelte';
  export let ownerSetup=false;
  import OwnerConnection from './OwnerConnection.svelte';
  import BusinessEmailSetup from './BusinessEmailSetup.svelte';
  import AgentModules from './AgentModules.svelte';
  import DraftGuard from './DraftGuard.svelte';
  import ConfirmDialog from './ConfirmDialog.svelte';
  export let tenant: string;
  export let csrf: string;
  export let isPlatform = false;
  export let canManage = false;
  export let apiPrefix = '';
  type Channel = 'email'|'phone';
  export let channel:Channel|''='';
  export let presentation:'all'|'activity'='all';
  export let showRules=true;
  /** The visible tab when a channel page hosts this hub. Empty shows everything. */
  export let pane:Pane|''='';
  export let billingHref='';
  const dispatch=createEventDispatcher<{open:Pane}>();
  $: progress=channel&&savedSettings?hubStatus(channel,JSON.parse(savedSettings)[channel],readiness[channel],grants[channel],workerEnabled,delivery[channel]!=='disconnected'):null;
  $: visibleChannels=channel?[channel]:['email','phone'] as Channel[];
  export let initialReview = false;
  let activitySearch='',activityState=initialReview?'needs_review':'';
  $: channelOperations=operations.filter(row=>!channel||row.channel===channel);
  $: visibleOperations=filterOperations(channelOperations,activitySearch,activityState);
  $: reviewCount=channelOperations.filter(row=>row.state==='needs_review').length;
  type Preferences = {enabled:boolean;mode:'review'|'automatic';daily_limit:number;retention_days:number;privacy_confirmed:boolean;language:string;handover_number?:string;backup_number?:string;auto_transfer?:boolean;turn_limit?:number;voice?:string;draco?:boolean|null;provider_cleanup?:'keep'|'trash_handled';cleanup_confirmed?:boolean};
  type Operation = {id:string;channel:string;state:string;source_address:string;reply:string;provider_id:string;error_code:string;version:number;created:number;payload:{subject?:string;text?:string;recipient?:string}};
  let savedSettings='',savedDrafts='',settingsRevision='';
  let confirmation:ConfirmDialog;
  $: dirty=Boolean(savedSettings&&savedSettings!==JSON.stringify(settings))||Boolean(savedDrafts&&savedDrafts!==JSON.stringify(drafts))||Boolean(actionFor);
  let settings: Record<Channel,Preferences>|null = null;
  // Draco sits on top of the ordinary voice, which stays saved as its backup.
  // Until an owner picks, the platform's original choice applies.
  $: dracoChosen=settings?.phone.draco??readiness.phone.draco_default??false;
  $: phoneVoice=dracoChosen&&settings?.phone.language==='en-GB'?'draco':(settings?.phone.voice??'natural')==='natural'?'natural':'standard';
  const standardVoices=[['standard','Amy – woman'],['emma','Emma – woman'],['brian','Brian – man'],['arthur','Arthur – man'],['google_woman','Google – woman'],['google_man','Google – man'],['budget_woman','Google basic – woman (cheapest)'],['budget_man','Google basic – man (cheapest)']];
  function pickVoice(choice:'draco'|'natural'|'standard'){
    if(!settings)return;
    settings={...settings,phone:{...settings.phone,draco:choice==='draco',...(choice==='draco'||(choice==='standard'&&(settings.phone.voice??'natural')!=='natural')?{}:{voice:choice})}};
  }
  let grants: Record<Channel,boolean> = {email:false,phone:false};
  let delivery: Record<string,string> = {};
  let readiness: Record<Channel,{configured:boolean;recipients:string[];in_plan?:boolean;checks?:Record<string,boolean>;provider_cleanup_available?:boolean;draco_available?:boolean;draco_default?:boolean}> = {email:{configured:false,recipients:[]},phone:{configured:false,recipients:[]}};
  let emailNotice='';
  const operationReasons:Record<string,string>={email_receipt_sent:'V7 automatically acknowledged this email. Review the enquiry and send the customer a substantive reply.',email_human_followup:'A person needs to take over this conversation. Check the customer’s question and the draft before replying.',email_thread_limit:'This thread reached the automatic reply limit. A person needs to check the conversation.',reply_review_required:'Review this draft and check its business details before approving it.',call_followup_required:'The assistant could not complete the request. Review the caller’s message and follow up.',call_reply_timed_out:'The live call ended before a verified reply was ready. Follow up with the caller.',channel_processing_failed:'The enquiry could not be processed safely. Check the connection and prepare a reply manually.',call_transcript_unclear:'The caller was difficult to understand twice. Check the transcript with them before acting.',call_message_received:'A caller left a message for your team. No automatic action was taken.',call_handed_over:'A caller asked to speak to a person and the call was passed to your hand-over number. If nobody answered, a separate message from the caller may follow.',channel_disabled:'Handling was disabled. Review this enquiry manually.',channel_route_changed:'The provider route changed. Ask the operator to check it before sending.',channel_sender_changed:'The verified sender changed. Check the email connection.',channel_invalid_answer:'The reply did not pass validation. Prepare a checked reply manually.',channel_unapproved_link:'An unapproved link was blocked. Use only your verified business links.',send_window_expired:'The safe sending window expired. Check the provider before replying manually.'};
  let workerEnabled = false;
  let moduleInitialized = false;
  let phoneWebhook = '';
  let phoneStatusWebhook = '';
  let quickConsent=false;
  let activityRequested=false;
  let metaPhoneWebhook = '';
  let phoneProvider: 'twilio' | 'meta' = 'twilio';
  let operations:Operation[] = [];
  let drafts:Record<string,string> = {};
  let actionFor = '';
  let actionType = 'callback',actionName = '',actionContact = '',actionDetails = '',actionSlot = '';
  let actionConsent = false;
  let status = '',error = false,loading = true,saving = false,busyId = '';
  let disposed = false;
  let generation = 0;
  const controllers = new Set<AbortController>();
  const channelNames:Record<Channel,string> = {email:'Email',phone:'Phone'};
  const stateNames:Record<string,string> = {queued:'Queued',processing:'Preparing reply',needs_review:'Needs your review',approved:'Approved for sending',sending:'Sending',completed:'Completed',failed:'Failed',uncertain:'Outcome needs checking',rejected:'Declined / skipped'};
  const errorMessages:Record<string,string> = {operation_changed:'This item changed. Refresh activity before continuing.',
    channel_storage_unavailable:'Channel storage is not available yet. Email setup can be prepared; live processing is awaiting platform provisioning.',
    email_cleanup_not_supported:'Connected-inbox cleanup needs an explicitly configured Resend Inbox. Other mailbox copies use your provider’s own retention settings.',
    email_setup_verification_required:'The requested mailbox must be verified and routed before email handling can be enabled.',
    channel_settings_changed:'Someone changed the phone or email settings. Reload them and review the changes before saving.',
    channel_not_granted:'The platform operator must permit this channel first.',invalid_channel_settings:'Check these settings. A hand-over number needs the country code, for example +447700900123, and cannot be your assistant’s own number.',channel_not_in_plan:'This channel is not part of your current plan. Email is included from the Business plan; calls are included in the Scale plan.',channel_connection_required:'Provider routing and the channel worker must be configured first.',
    channel_disabled:'This channel is disabled. Enable it before approving a reply.',action_unavailable:'This action is disabled in your agent settings. Refresh activity after configuring it.',
    slot_unavailable:'That V7 slot is unavailable. Refresh activity and choose another slot or submit a request without a slot.',
    action_outcome_unknown:'The action outcome needs checking. Refresh activity and check existing requests before doing anything again.',
    action_outcome_needs_reconciliation:'Check existing requests before taking further action. Refresh activity for its status.',
    consent_required:'Confirm the customer’s consent before submitting.',invalid_operation_reply:'Enter a reply of up to 6,000 characters.'};
  function url(path:string) {
    const review=path==='business-operations'&&channel?'&review='+encodeURIComponent(channel):'';
    return `${apiPrefix}/admin/api/${path}?tenant=${encodeURIComponent(tenant)}${review}`;
  }
  function filterOperations(rows:Operation[],search:string,state:string) {
    const query=search.trim().toLocaleLowerCase();
    return rows.filter(row=>(!state||row.state===state)&&(!query||[row.source_address,row.payload.subject||'',row.payload.text||''].some(value=>value.toLocaleLowerCase().includes(query))));
  }
  function emailPreview(reply:string) {
    const footer='\n\n---\n'+emailNotice;
    return reply.endsWith(footer)?reply:reply+footer;
  }
  function emailSubject(subject:string) {
    subject=subject||'Your enquiry';
    return subject.toLowerCase().startsWith('re:')?subject:'Re: '+subject;
  }
  async function copyWebhook(targetUrl = phoneWebhook, label = 'Incoming call webhook') {
    try {await navigator.clipboard.writeText(targetUrl);status=`${label} copied.`;error=false;}
    catch {status='Copy is unavailable. Select and copy the webhook URL above.';error=true;}
  }
  async function call(path:string,options:RequestInit={}) {
    const controller = new AbortController();controllers.add(controller);
    const timeout=setTimeout(()=>controller.abort(),20000);
    try {
      const response = await fetch(url(path),{...options,credentials:'same-origin',signal:controller.signal,
        headers:{...(options.body?{'Content-Type':'application/json'}:{}),'X-CSRF-Token':csrf,...options.headers}});
      if(response.status===429)throw new Error('Too many checks in a short time. Wait a minute, then try again.');
      const data = await response.json().catch((reason:unknown)=>{
        if(path==='business-channels'&&response.status===409)throw new Error(errorMessages.channel_settings_changed);
        throw reason;
      });
      if (!response.ok) throw new Error(errorMessages[data.error] || 'The business hub could not complete this request. Refresh activity or ask the platform operator.');
      return data;
    } catch(err) {
      if(controller.signal.aborted)throw new Error('The request timed out. Refresh activity to check its outcome before retrying; a submitted change may already have completed.');
      throw err;
    } finally {clearTimeout(timeout);controllers.delete(controller);}
  }
  async function load(withActivity=true) {
    if(dirty&&!await confirmation.ask())return;
    const current = ++generation;loading = true;status = '';error = false;
    try {
      const [configurationResult,activityResult] = await Promise.allSettled([call('business-channels'),withActivity?call('business-operations'):Promise.resolve({operations:[]})]);
      if (disposed || current !== generation) return;
      if(configurationResult.status==='rejected')throw configurationResult.reason;
      const configuration=configurationResult.value;
      settings = configuration.settings;grants = configuration.grants;readiness = configuration.channels;
      settingsRevision=configuration.revision||'';
      delivery = configuration.delivery || {};
      phoneWebhook=configuration.phone_setup?.incoming||'';
      phoneStatusWebhook=configuration.phone_setup?.status||'';
      metaPhoneWebhook=phoneWebhook?new URL('/whatsapp/webhook',phoneWebhook).href:'';
      quickConsent=false;
      workerEnabled = configuration.worker_enabled;
      emailNotice=configuration.email_notice||'';
      if(activityResult.status==='fulfilled')operations=activityResult.value.operations;
      else {operations=[];error=true;status=activityResult.reason instanceof Error?activityResult.reason.message:'Activity is unavailable.';}
      drafts = Object.fromEntries(operations.map(row=>[row.id,row.reply]));
      savedSettings=JSON.stringify(settings);savedDrafts=JSON.stringify(drafts);
    } catch (err) {if (!disposed && current === generation) {error = true;status = err instanceof Error?err.message:'Could not load the business hub.';}}
    finally {if (!disposed && current === generation) loading = false;}
  }
  // Opening Activity must not reload settings: the owner may have unsaved changes there.
  async function loadActivity() {
    const current = ++generation;loading = true;status = '';error = false;
    try {
      const result = await call('business-operations');
      if (disposed || current !== generation) return;
      operations=result.operations;
      drafts = Object.fromEntries(operations.map(row=>[row.id,row.reply]));
      savedDrafts=JSON.stringify(drafts);
    } catch (err) {if (!disposed && current === generation) {error = true;status = err instanceof Error?err.message:'Activity is unavailable.';}}
    finally {if (!disposed && current === generation) loading = false;}
  }
  async function startPhone() {
    if (!canManage||saving||dirty||loading||!settingsRevision||!quickConsent||!settings||settings.phone.enabled||
        channel!=='phone'||progress?.pane!=='settings'||delivery.phone!=='enabled') return;
    const previous=settings.phone;
    settings={...settings,phone:{...previous,privacy_confirmed:true,enabled:true}};
    await save();
    if(disposed)return;
    if(error){settings={...settings,phone:previous};return;}
    quickConsent=false;
    status='Phone settings saved. Call your number from another phone to check the connection.';
  }
  async function save() {
    if (!settings || saving || loading || !canManage) return;
    const submitted = JSON.stringify(settings);saving = true;status = '';error = false;
    try {
      const result = await call('business-channels',{method:'PUT',body:JSON.stringify({settings:JSON.parse(submitted),revision:settingsRevision})});
      if (disposed) return;
      settingsRevision=result.revision;
      savedSettings=submitted;
      if (submitted === JSON.stringify(settings)){settings = result.settings;savedSettings=JSON.stringify(settings);}
      readiness=result.channels;workerEnabled=result.worker_enabled;
      status = 'Channel settings saved.';
    } catch (err) {if (!disposed) {error = true;status = err instanceof Error?err.message:'Could not save settings.';}}
    finally {if (!disposed) saving = false;}
  }
  async function saveGrants() {
    if (!isPlatform || saving) return;
    saving = true;status = '';error = false;
    try {await call('business-channel-grants',{method:'PUT',body:JSON.stringify(grants)});if (!disposed) status = 'Platform channel permissions saved.';}
    catch(err) {if (!disposed) {error = true;status = err instanceof Error?err.message:'Could not save permissions.';}}
    finally {if (!disposed) saving = false;}
  }
  async function decide(row:Operation,decision:'approve'|'reject'|'complete') {
    if (!canManage || busyId) return;
    busyId = row.id;status = '';error = false;
    try {
      const result = await call(`business-operations/${row.id}/decision`,{method:'POST',body:JSON.stringify({decision,version:row.version,reply:drafts[row.id]})});
      if (disposed) return;
      operations = operations.map(item=>item.id===row.id?result.operation:item);
      const latestReply=result.operation.reply??drafts[row.id]??'';
      drafts={...drafts,[row.id]:latestReply};savedDrafts=JSON.stringify({...JSON.parse(savedDrafts||'{}'),[row.id]:latestReply});
      status = decision==='approve'?'Reply approved and queued for sending. Check activity for the provider result.':decision==='complete'?'Marked as handled by your team.':'Item declined.';
    } catch(err) {if (!disposed) {error = true;status = err instanceof Error?err.message:'Could not update this item.';}}
    finally {if (!disposed) busyId = '';}
  }
  function prepareAction(row:Operation) {
    actionFor=row.id;actionType='callback';actionName='';actionContact=row.source_address==='anonymous'?'':row.source_address;
    actionDetails='';actionSlot='';actionConsent=false;
  }
  async function performAction(row:Operation) {
    if (!canManage||busyId||!actionConsent) return;
    busyId=row.id;status='';error=false;
    const action={action:actionType,name:actionName,contact:actionContact,details:actionDetails,consent:actionConsent,
      ...(actionType==='consultation'&&actionSlot?{slot_id:actionSlot}:{})};
    try {
      const result=await call(`business-operations/${row.id}/action`,{method:'POST',body:JSON.stringify({version:row.version,action})});
      if(disposed)return;
      operations=operations.map(item=>item.id===row.id?result.operation:item);actionFor='';
      status=result.outcome.status==='confirmed'?`Appointment confirmed. Reference: ${result.outcome.reference}`:`Request saved for your team. Reference: ${result.outcome.reference}`;
    } catch(err) {if(!disposed){error=true;status=err instanceof Error?err.message:'Could not record the action. Refresh activity before retrying.';}}
    finally {if(!disposed)busyId='';}
  }
  onMount(()=>{
    activityRequested=!pane||pane==='activity';
    void load(activityRequested);
  });
  // Opening setup needs configuration only. Keep the customer's review
  // queue off the initial path and fetch it once when Activity opens.
  $: if(pane==='activity'&&!activityRequested&&!loading&&!disposed){
    activityRequested=true;
    void (settings?loadActivity():load());
  }
  onDestroy(()=>{disposed = true;generation++;for(const controller of controllers) controller.abort();});
</script>

<DraftGuard {dirty}/><ConfirmDialog bind:this={confirmation}/>
<section class="hub" aria-label={channel?channelNames[channel]:'Email, calls and follow-ups'} hidden={Boolean(pane)&&!['setup','settings','activity'].includes(pane)}>
  {#if !channel}<div class="heading"><h2>{presentation==='activity'?'Review and follow up':'Email, calls and follow-ups'}</h2></div>{/if}
  {#if status}<p role="status" class:error>{status}</p>{/if}
  {#if error&&!loading&&(!settings||status===errorMessages.channel_settings_changed)}
    <button type="button" on:click={()=>load(activityRequested)} disabled={saving}>{settings?'Reload settings':'Try again'}</button>
  {/if}
  {#if loading}<p role="status">Loading…</p>{/if}
  {#if settings && presentation!=='activity'}
    {#if showRules}<AgentModules {tenant} {csrf} {canManage} {isPlatform} {apiPrefix} onReady={(value)=>moduleInitialized=value} onSaved={()=>load()}/>{/if}
    <div class="stack" data-pane="setup" hidden={Boolean(pane)&&pane!=='setup'}>
      {#if progress}<section class="progress" id="channel-connect" data-state={progress.state}>
        <div class="progress-head">
          <h2>{progress.state==='live'?'Your '+(channel==='phone'?'phone line':'email')+' is configured':progress.title}{#if channel==='phone'}<span class="badge">Experimental</span>{/if}</h2>
          <button type="button" disabled={saving||loading||dirty} on:click={()=>load(activityRequested)}>Check again</button>
          <span class="state-pill" data-tone={progress.state==='live'?'done':'attention'}>{progress.steps.filter(row=>row.done).length} of {progress.steps.length} done</span>
        </div>
        <ol>{#each progress.steps as step, stepIndex}{@const next=step===progress.steps.find(row=>!row.done)}<li class:done={step.done} class:next><span class="mark" aria-hidden="true">{step.done?'✓':stepIndex + 1}</span><span class="step-label"><span>{next?step.task:step.label}<span class="sr">{step.done?' (done)':' (to do)'}</span></span><span class="state-pill" data-tone={step.done?'done':next?'attention':'ready'}>{step.done?'Done':next?'Next step':'Ready'}</span></span>
          {#if next&&step.pane==='billing'}<a class="step-cta" href={billingHref}>See plans</a>{:else if next&&step.pane==='settings'}<button class="go" type="button" on:click={()=>dispatch('open','settings')}>Open settings</button>{/if}</li>{/each}</ol>
      </section>{/if}
      {#if channel==='phone'&&canManage&&ownerSetup&&pane==='setup'}
        {#key savedSettings}
          <OwnerConnection {tenant} {csrf} {apiPrefix} channel="phone" disabled={dirty||saving||loading} on:change={()=>load(activityRequested)}/>
        {/key}
      {/if}
      {#if !channel||channel==='email'}
        <BusinessEmailSetup {tenant} {csrf} {canManage} {apiPrefix} direct={channel==='email'&&ownerSetup&&pane==='setup'} parentBusy={dirty||saving||loading} on:connected={()=>load(activityRequested)} on:settings={()=>dispatch('open','settings')}/>
        {#if canManage&&!channel}
          <details class="card"><summary>Email campaigns</summary>{#await import('./EmailCampaigns.svelte')}<p role="status">Loading email campaigns…</p>{:then campaignPanel}<svelte:component this={campaignPanel.default} {tenant} {csrf} {canManage} {apiPrefix}/>{:catch}<p role="alert">Email campaigns could not be loaded. Reload the page to try again.</p>{/await}</details>
        {/if}
      {/if}
      {#if !channel||channel==='phone'}
        {#if readiness.phone?.recipients?.length}
          <section class="number"><h3>Your number</h3>{#each readiness.phone.recipients as line}<a href={'tel:'+line}>{line}</a>{/each}{#if progress?.state==='live'}<p class="hint">Call it from another phone to hear your assistant.</p>{/if}</section>
        {:else if ownerSetup && readiness.phone.in_plan!==false && readiness.phone.checks?.business_active!==false}
          <details class="guide"><summary>Prefer help or need a new number?</summary>
            <SupportRequests {tenant} {csrf} {apiPrefix} setupChannel="phone" canManageBilling={ownerSetup}/>
          </details>
        {/if}
        {#if channel==='phone'&&progress?.pane==='settings'&&canManage&&!settings.phone.enabled&&delivery.phone==='enabled'&&settingsRevision&&!dirty}
          <section class="settings quick-phone">
            <h3>Start taking calls</h3>
            <p class="hint">{settings.phone.mode==='review'?'Your assistant will take messages for your team.':'Your assistant will answer routine questions automatically.'}
              {phoneVoice==='natural'?' Natural voice can cost more.':''} Provider charges apply.</p>
            <label class="check"><input type="checkbox" bind:checked={quickConsent} disabled={saving}/>
              <span>My <a href={'/privacy?tenant='+encodeURIComponent(tenant)+'#phone-calls'} target="_blank" rel="noopener noreferrer">privacy notice</a> covers calls and saved messages.</span>
            </label>
            <button type="button" class="go" disabled={!quickConsent||saving||loading} on:click={startPhone}>{saving?'Saving…':'Switch on calls'}</button>
          </section>
        {/if}
        <details class="guide"><summary id="phone-setup-title">Set up your provider</summary>
          <div class="provider-tabs" role="group" aria-label="Phone provider">
            <button type="button" aria-pressed={phoneProvider==='twilio'} on:click={()=>phoneProvider='twilio'}>Twilio</button>
            <button type="button" aria-pressed={phoneProvider==='meta'} on:click={()=>phoneProvider='meta'}>WhatsApp Calling</button>
          </div>
          {#if !phoneWebhook}
            <p>Ask Vertex Seven to configure the public HTTPS address before setting up your provider.</p>
          {:else if phoneProvider==='twilio'}<ol>
            <li>Open <a href="https://console.twilio.com/" target="_blank" rel="noopener noreferrer">Twilio ↗</a> and choose a number that supports Voice.</li>
            <li>Under <strong>A call comes in</strong>, choose Webhook, HTTP POST and paste this address:
              <div class="copy"><input readonly dir="ltr" aria-label="Twilio call webhook" value={phoneWebhook}/><button type="button" on:click={()=>copyWebhook(phoneWebhook,'Webhook address')}>Copy</button></div></li>
            <li>For call outcomes, set the status callback to HTTP POST and use this address.
              <div class="copy"><input readonly dir="ltr" aria-label="Twilio call status callback" value={phoneStatusWebhook}/><button type="button" on:click={()=>copyWebhook(phoneStatusWebhook,'Status callback')}>Copy</button></div></li>
            {#if !readiness.phone.recipients.length}<li>Use Verify and connect Twilio above to link the number to your business.</li>{/if}
            <li>After enabling calls, dial the assigned number from a different phone.</li>
          </ol>{:else}<ol>
            <li>WhatsApp calling is separate from the Twilio line that answers regular phone calls. Check availability with the team first.</li>
            <li>In <a href="https://business.facebook.com/" target="_blank" rel="noopener noreferrer">Meta Business Suite ↗</a>, turn on Calling for your verified WhatsApp number.</li>
            <li>Under <strong>WhatsApp → Configuration</strong>, subscribe to <code>messages</code> and <code>calls</code> with this address:
              <div class="copy"><input readonly dir="ltr" aria-label="Meta webhook" value={metaPhoneWebhook}/><button type="button" on:click={()=>copyWebhook(metaPhoneWebhook,'Webhook address')}>Copy</button></div></li>
            <li>Send your Phone Number ID to Vertex Seven so it can be linked to your business.</li>
          </ol>{/if}
          <p class="hint">Your provider bills number rental and call minutes separately.</p>
        </details>
      {/if}
    </div>
    {#if isPlatform&&!moduleInitialized}<fieldset><legend>Platform permissions for {$businessLabel || tenant}</legend>{#each ['email','phone'] as key}<label class="check"><input type="checkbox" bind:checked={grants[key as Channel]} disabled={saving}/>{channelNames[key as Channel]} allowed</label>{/each}<button type="button" on:click={saveGrants} disabled={saving}>Save platform permissions</button></fieldset>{/if}

    <form id="channel-settings" data-pane="settings" hidden={Boolean(pane)&&pane!=='settings'} on:submit|preventDefault={save}>
      <div class="channels">{#each visibleChannels as key}{@const channel=key as Channel}{@const locked=!settings[channel].enabled&&(!grants[channel]||readiness[channel].in_plan===false||!readiness[channel].configured||!workerEnabled)}
        <section class="settings" aria-label={channelNames[channel]+' settings'}>
          <div class="setting"><div><h3>Answer {channel==='phone'?'calls':'emails'}</h3><p class="hint">{locked?'Finish setup first.':settings[channel].enabled?'On':'Off'}</p></div>
            <label class="switch"><input type="checkbox" role="switch" id={"enable-channel-"+channel} aria-label={'Answer '+(channel==='phone'?'calls':'emails')} bind:checked={settings[channel].enabled} disabled={!canManage||locked}/></label></div>

          <fieldset class="choices"><legend>How should it handle {channel==='phone'?'calls':'emails'}?</legend>
            <label class:on={settings[channel].mode==='review'}><input type="radio" name={'mode-'+channel} value="review" bind:group={settings[channel].mode} disabled={!canManage}/><span><strong>{channel==='phone'?'Take a message':'Draft for me to approve'}</strong><small>{channel==='phone'?'Your team calls back.':'Nothing is sent without you.'}</small></span></label>
            <label class:on={settings[channel].mode==='automatic'}><input type="radio" name={'mode-'+channel} value="automatic" bind:group={settings[channel].mode} disabled={!canManage}/><span><strong>Answer routine questions</strong><small>Anything important still comes to your team.</small></span></label>
          </fieldset>

          {#if channel==='phone'}
            <fieldset class="choices"><legend>Voice</legend>
              {#if readiness.phone.draco_available||dracoChosen}
                <label class:on={phoneVoice==='draco'}><input type="radio" name="voice" value="draco" checked={phoneVoice==='draco'} on:change={()=>pickVoice('draco')} disabled={!canManage||settings.phone.language!=='en-GB'}/><span><strong>Draco</strong><small>{settings.phone.language==='en-GB'?'An AI voice for UK English calls.':'Only for calls in English (UK).'}</small></span></label>
              {/if}
              <label class:on={phoneVoice==='natural'}><input type="radio" name="voice" value="natural" checked={phoneVoice==='natural'} on:change={()=>pickVoice('natural')} disabled={!canManage}/><span><strong>Natural (default)</strong><small>Lifelike. Twilio charges more for it.</small></span></label>
              <label class:on={phoneVoice==='standard'}><input type="radio" name="voice" value="standard" checked={phoneVoice==='standard'} on:change={()=>pickVoice('standard')} disabled={!canManage}/><span><strong>Standard</strong><small>Clear and cheaper to run.{settings.phone.language==='en-GB'?' Choose from 8 voices.':''}</small></span></label>
            </fieldset>
            {#if phoneVoice==='standard'&&settings.phone.language==='en-GB'}
              <div class="fields"><label>Standard voice<select bind:value={settings.phone.voice} disabled={!canManage}>{#each standardVoices as [value,name]}<option {value}>{name}</option>{/each}</select></label></div>
            {/if}
            {#if phoneVoice==='draco'}<p class="hint">Draco has a daily limit. If it runs out or is unavailable, callers hear the {(settings.phone.voice??'natural')==='natural'?'Natural':'Standard'} voice instead.</p>{/if}
            <div class="fields">
              <label>Call language<select bind:value={settings.phone.language} disabled={!canManage}><option value="en-GB">English (UK)</option><option value="en-US">English (US)</option><option value="fr-FR">French</option><option value="es-ES">Spanish</option><option value="de-DE">German</option></select></label>
              <label>Your team’s number<input type="tel" bind:value={settings.phone.handover_number} placeholder="+447700900123" maxlength="16" disabled={!canManage}/></label>
              <label>Backup number (optional)<input type="tel" bind:value={settings.phone.backup_number} placeholder="+447700900124" maxlength="16" disabled={!canManage}/></label>
            </div>
            <p class="hint">Callers can press 0 or ask for a person at any time. V7 rings your main team number first, automatically tries your backup number if nobody picks up, and rings your live dashboard so your team can jump in.</p>
            <label>Questions per call<input type="number" min="2" max="30" bind:value={settings.phone.turn_limit} disabled={!canManage} required/></label>
            <label class="check"><input type="checkbox" bind:checked={settings.phone.auto_transfer} disabled={!canManage}/>Also ring my team (and backup number) when the AI cannot answer</label>
          {/if}

          <label class="check"><input type="checkbox" bind:checked={settings[channel].privacy_confirmed} disabled={!canManage}/><span>My <a href={'/privacy?tenant='+encodeURIComponent(tenant)+(channel==='phone'?'#phone-calls':'')} target="_blank" rel="noopener noreferrer">privacy notice</a> covers {channel==='phone'?'calls and saved messages':'email and saved messages'}.</span></label>

          <details><summary>Limits and storage</summary>
            <div class="fields">
              <label>{channel==='phone'?'Questions answered':'Emails handled'} per day<input type="number" min="1" max="1000" bind:value={settings[channel].daily_limit} disabled={!canManage} required/></label>
              <label>Delete saved content after (days)<input type="number" min="1" max="90" bind:value={settings[channel].retention_days} disabled={!canManage} required/></label>
              {#if channel==='email'}<label>Messages in the connected inbox<select bind:value={settings.email.provider_cleanup} disabled={!canManage}>
                <option value="keep">Keep them</option>
                <option value="trash_handled" disabled={!readiness.email.provider_cleanup_available}>Move old, handled ones to Trash</option>
              </select></label>{/if}
            </div>
            <p class="hint">Customer records and your provider’s own copies are kept separately.</p>
            {#if channel==='email'&&settings.email.provider_cleanup==='trash_handled'}<p class="hint">Works with Resend Inbox only. Trash is permanently deleted after 30 days.</p><label class="check"><input type="checkbox" bind:checked={settings.email.cleanup_confirmed} disabled={!canManage} required/>I am authorised to delete old, handled conversations in this inbox.</label>{/if}
          </details>
        </section>
      {/each}</div>
      <div class="save"><button type="submit" class="go" disabled={!canManage||saving}>{saving?'Saving…':'Save settings'}</button>{#if savedSettings&&savedSettings!==JSON.stringify(settings)}<span class="hint">Unsaved changes</span>{/if}</div>
    </form>
  {/if}
  <section class="activity" data-pane="activity" hidden={Boolean(pane)&&pane!=='activity'} aria-labelledby="hub-activity"><div class="row"><h3 id="hub-activity">{reviewCount?reviewCount+' waiting for you':'Nothing waiting for you'}</h3><button type="button" on:click={()=>load()} disabled={loading||saving||Boolean(busyId)}>Refresh</button></div>
    <div class="activity-filters"><label>Search<input type="search" bind:value={activitySearch} placeholder="Sender, subject or enquiry"/></label><label>Status<select bind:value={activityState}><option value="">All statuses</option>{#each Object.entries(stateNames) as [value,label]}<option {value}>{label}</option>{/each}</select></label></div>
    {#if !visibleOperations.length&&!loading&&!error}<p>{channelOperations.length?'No matches.':'Enquiries appear here once the channel is live.'}</p>{/if}
    {#each visibleOperations as row (row.id)}
      <article id={recordAnchor('operations',row.id)}><div class="row"><div class="op-title"><strong>{row.channel==='email'?'Email':row.channel==='phone'?'Phone':'Workflow'}</strong><span class="state-pill" data-tone={row.state==='completed'?'done':row.state==='needs_review'||row.state==='uncertain'?'attention':row.state==='failed'?'danger':'ready'}>{stateNames[row.state]||row.state}</span></div><time datetime={new Date(row.created*1000).toISOString()}>{new Date(row.created*1000).toLocaleString()}</time></div>
        <p class="source">{row.source_address}</p>{#if row.payload.subject}<h4>{row.payload.subject}</h4>{/if}
        {#if row.payload.text}<pre>{row.payload.text}</pre>{/if}
        {#if row.error_code}<p class="hint">{operationReasons[row.error_code]||'This item needs a review. Check its state and connection before taking further action.'} <span>Reference: {row.error_code.replaceAll('_',' ')}</span></p>{/if}
        {#if row.state==='needs_review'&&row.channel==='email'}<label for={'draft-'+row.id}>Reply to {row.source_address}<textarea id={'draft-'+row.id} bind:value={drafts[row.id]} maxlength="6000" rows="6" disabled={!canManage||Boolean(busyId)}></textarea></label><details class="email-preview"><summary>Preview final email</summary><p><strong>To:</strong> {row.source_address}</p><p><strong>Subject:</strong> {emailSubject(row.payload.subject||'')}</p><pre>{emailPreview(drafts[row.id]||'')}</pre></details>{:else if row.reply}<pre>{row.reply}</pre>{/if}
        {#if isPlatform&&row.provider_id}<p class="hint">Result reference: <code>{row.provider_id}</code></p>{/if}
        {#if row.state==='uncertain'}<p>Check the provider before taking further action. V7 will not automatically repeat this send.</p>{/if}
        {#if row.state==='needs_review'&&canManage}<div class="buttons">{#if row.channel==='email'}<button type="button" class="go" disabled={Boolean(busyId)||!drafts[row.id]?.trim()} on:click={()=>decide(row,'approve')}>Approve and send reply</button>{/if}<button type="button" disabled={Boolean(busyId)} on:click={()=>prepareAction(row)}>Prepare business action</button><button type="button" disabled={Boolean(busyId)} on:click={()=>decide(row,'complete')}>Mark handled by our team</button><button type="button" class="danger" disabled={Boolean(busyId)} on:click={()=>decide(row,'reject')}>Decline</button></div>{/if}
        {#if row.state==='needs_review'&&actionFor===row.id&&canManage}
          <form on:submit|preventDefault={()=>performAction(row)}>
            <h4>Review and confirm a business action</h4>
            <p class="hint">This saves a request for your team. It does not contact the customer.</p>
            <label>Action<select bind:value={actionType}><option value="callback">Callback request</option><option value="quote">Quote request</option><option value="consultation">Consultation request / V7 appointment</option></select></label>
            <label>Customer name<input bind:value={actionName} maxlength="120" required/></label>
            <label>Contact details<input bind:value={actionContact} maxlength="254" required/></label>
            <label>Request details<textarea bind:value={actionDetails} maxlength="2000" rows="3"></textarea></label>
            {#if actionType==='consultation'}<label>Existing V7 slot ID (optional)<input bind:value={actionSlot} maxlength="64"/></label><p class="hint">Leave blank to save a request without booking a time.</p>{/if}
            <label class="check"><input type="checkbox" bind:checked={actionConsent} required/>The customer asked for this and agreed to use these contact details.</label>
            <div class="buttons"><button type="submit" disabled={Boolean(busyId)||!actionConsent}>Confirm and run action</button><button type="button" disabled={Boolean(busyId)} on:click={()=>actionFor=''}>Cancel action</button></div>
          </form>
        {/if}
      </article>
    {/each}
  </section>
</section>

<style>
  .hub,.stack,form,.channels{display:grid;gap:20px;min-width:0;color:var(--v7-ink)}.hub[hidden],[data-pane][hidden]{display:none}
  h2,h3,h4,p{margin:0}h2{font-size:var(--v7-text-xl);font-weight:600}h3{font-size:var(--v7-text-md);font-weight:600}p,li{line-height:1.6}
  .hint,time{font-size:var(--v7-text-sm);color:var(--v7-muted)}
  .progress,.settings,.number,.guide,fieldset,article{padding-block:22px;padding-inline:24px;border:1px solid var(--v7-line);border-radius:var(--v7-radius-panel);background:var(--v7-surface);min-width:0;box-sizing:border-box}
  .progress-head{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:12px}
  .progress h2{display:flex;flex-wrap:wrap;align-items:center;gap:10px}
  .badge{padding-block:3px;padding-inline:10px;border-radius:var(--v7-radius-pill);background:var(--v7-warning-soft);border:1px solid var(--v7-warning-line);color:var(--v7-warning-ink);font-size:var(--v7-text-xs);font-weight:600;letter-spacing:0;font-family:var(--v7-font-body)}
  .state-pill{display:inline-flex;align-items:center;padding-block:2px;padding-inline:10px;border-radius:var(--v7-radius-pill);border:1px solid var(--v7-line);background:var(--v7-soft);color:var(--v7-ink-soft);font-size:var(--v7-text-xs);font-weight:600;line-height:1.45;font-variant-numeric:tabular-nums}
  .state-pill[data-tone=done]{background:var(--v7-mint-soft);border-color:var(--v7-mint-line);color:var(--v7-on-mint)}
  .state-pill[data-tone=attention]{background:var(--v7-warning-soft);border-color:var(--v7-warning-line);color:var(--v7-warning-ink)}
  .state-pill[data-tone=danger]{background:var(--v7-danger-soft);border-color:var(--v7-danger-line);color:var(--v7-danger)}
  .progress ol{list-style:none;margin-block:18px 0;padding:0}
  .progress li{display:flex;flex-wrap:wrap;align-items:center;gap:12px;min-height:52px;padding-block:10px;font-size:var(--v7-text-sm);color:var(--v7-muted)}
  .progress li+li{border-block-start:1px solid var(--v7-line)}
  .progress li.next{color:var(--v7-ink);font-weight:600}
  .step-label{display:flex;flex-wrap:wrap;align-items:center;gap:8px;min-width:0;flex:1 1 200px}
  .progress li>.step-cta,.progress li>button{margin-inline-start:auto}
  .step-cta{display:inline-flex;align-items:center;justify-content:center;min-height:44px;padding-block:8px;padding-inline:16px;border-radius:var(--v7-radius-control);background:var(--v7-accent);border:1px solid var(--v7-accent);color:#fff;font-size:var(--v7-text-sm);font-weight:600;text-decoration:none}
  .step-cta:hover{background:color-mix(in srgb,var(--v7-accent) 84%,var(--v7-brand-deep));border-color:color-mix(in srgb,var(--v7-accent) 84%,var(--v7-brand-deep))}
  .mark{display:grid;place-items:center;width:26px;height:26px;box-sizing:border-box;border:1.5px solid var(--v7-control-line);border-radius:50%;font-size:var(--v7-text-xs);font-weight:700;font-variant-numeric:tabular-nums;flex:none;color:var(--v7-ink-soft)}
  .done .mark{background:var(--v7-accent);border-color:var(--v7-accent);color:#fff}
  .next .mark{border-color:var(--v7-accent);background:var(--v7-mint-soft);color:var(--v7-on-mint)}
  .number{display:flex;flex-wrap:wrap;align-items:baseline;gap:6px 16px}.number a{font-size:var(--v7-text-xl);font-weight:600;color:var(--v7-ink);font-variant-numeric:tabular-nums}.number .hint{width:100%}
  .settings{display:grid;gap:22px}.setting{display:flex;align-items:center;justify-content:space-between;gap:16px}
  .switch{display:inline-flex;align-items:center;min-height:44px}.switch input{appearance:none;width:52px;height:30px;margin:0;border:1px solid var(--v7-control-line);border-radius:var(--v7-radius-pill);background:var(--v7-soft);position:relative;cursor:pointer;transition:background-color .15s var(--v7-ease-out),border-color .15s var(--v7-ease-out);padding:0}.switch input::after{content:"";position:absolute;inset-block-start:3px;inset-inline-start:3px;width:22px;height:22px;border-radius:50%;background:var(--v7-control-line);transition:transform .15s var(--v7-ease-out),background-color .15s var(--v7-ease-out)}.switch input:checked{background:var(--v7-accent);border-color:var(--v7-accent)}.switch input:checked::after{transform:translateX(22px);background:#fff}.switch input:disabled{opacity:.5;cursor:not-allowed}
  .choices{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,240px),1fr));gap:10px;padding:0;border:0;background:none}
  legend{padding:0;margin-block-end:10px;font-size:var(--v7-text-sm);font-weight:600}
  .choices label{display:flex;gap:12px;align-items:flex-start;padding-block:14px;padding-inline:16px;border:1px solid var(--v7-line);border-radius:var(--v7-radius-control);cursor:pointer;transition:border-color .15s var(--v7-ease-out),background-color .15s var(--v7-ease-out)}
  .choices label:hover{border-color:var(--v7-accent)}
  .choices label.on{border-color:var(--v7-accent);background:var(--v7-mint-soft);color:var(--v7-on-mint)}
  .choices label.on small{color:inherit}
  .choices input{margin-block-start:4px;accent-color:var(--v7-accent)}
  .choices span{display:grid;gap:2px}.choices strong{font-size:var(--v7-text-sm);font-weight:600}
  small{font-size:var(--v7-text-sm);color:var(--v7-muted);line-height:1.45}
  .fields,.activity-filters{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,210px),1fr));gap:16px}
  label{display:grid;gap:8px;font-size:var(--v7-text-sm);font-weight:600;min-width:0}
  .check{display:flex;gap:10px;align-items:flex-start;font-weight:400;line-height:1.5}
  .check input{width:18px;height:18px;margin-block:2px 0;flex:none;accent-color:var(--v7-accent)}
  input:not([type=checkbox],[type=radio]),select,textarea{width:100%;min-width:0;min-height:44px;box-sizing:border-box;padding-block:10px;padding-inline:12px;border:1px solid var(--v7-control-line);border-radius:var(--v7-radius-control);background:var(--v7-surface);color:var(--v7-ink);font:inherit;font-weight:400}
  button{min-height:44px;padding-block:8px;padding-inline:16px;border:1px solid var(--v7-control-line);border-radius:var(--v7-radius-control);background:var(--v7-surface);color:var(--v7-ink);font:inherit;font-size:var(--v7-text-sm);font-weight:600;cursor:pointer}
  button:hover:not(:disabled){background:var(--v7-soft);border-color:var(--v7-accent)}
  button:disabled{opacity:.55;cursor:not-allowed}
  .go{background:var(--v7-accent);border-color:var(--v7-accent);color:#fff}
  .go:hover:not(:disabled){background:color-mix(in srgb,var(--v7-accent) 84%,var(--v7-brand-deep));border-color:color-mix(in srgb,var(--v7-accent) 84%,var(--v7-brand-deep))}
  button.danger{color:var(--v7-danger);border-color:var(--v7-danger-line);background:var(--v7-surface)}
  button.danger:hover:not(:disabled){background:var(--v7-danger-soft);border-color:var(--v7-danger)}
  a{color:var(--v7-link)}
  .save{display:flex;align-items:center;gap:14px;position:sticky;inset-block-end:0;padding-block:12px;background:var(--v7-canvas);border-block-start:1px solid var(--v7-line)}
  summary{min-height:44px;align-content:center;font-size:var(--v7-text-sm);font-weight:600;cursor:pointer;color:var(--v7-link)}
  .settings details .fields{margin-block:8px 12px}
  .guide{padding-block:8px}.guide ol{display:grid;gap:12px;margin-block:16px;padding-inline-start:20px;font-size:var(--v7-text-sm)}.guide .hint{padding-block-end:12px}
  .provider-tabs{display:flex;gap:8px;margin-block-start:8px}.provider-tabs button[aria-pressed=true]{background:var(--v7-mint-soft);border-color:var(--v7-accent);color:var(--v7-on-mint)}
  .quick-phone{display:grid;justify-items:start;gap:12px}
  .copy{display:flex;gap:8px;margin-block-start:8px;max-width:620px}
  .heading,.row{display:flex;flex-wrap:wrap;justify-content:space-between;gap:12px;align-items:center}
  .op-title{display:inline-flex;flex-wrap:wrap;align-items:center;gap:10px}
  .source{color:var(--v7-muted);font-size:var(--v7-text-sm)}
  .activity{display:grid;gap:18px}
  article{display:grid;gap:12px}
  article form{gap:14px;padding-block-start:14px;border-block-start:1px solid var(--v7-line)}
  pre{margin:0;white-space:pre-wrap;overflow-wrap:anywhere;font:inherit;font-size:var(--v7-text-sm);line-height:1.6}
  code{overflow-wrap:anywhere}
  .buttons{display:flex;flex-wrap:wrap;gap:8px}
  .error{color:var(--v7-danger)}
  .sr{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)}
  :is(button,a,input,select,textarea,summary):focus-visible{outline:3px solid var(--v7-focus);outline-offset:2px}
  @media(max-width:600px){.progress,.settings,.number,.guide,article{padding-inline:18px}.save button{flex:1}.progress li>.step-cta,.progress li>button{width:100%;margin-inline-start:0}}
  @media(prefers-reduced-motion:reduce){.switch input,.switch input::after,.choices label{transition:none}}
</style>
