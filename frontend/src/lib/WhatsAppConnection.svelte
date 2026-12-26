<script lang="ts">
  import { onMount, onDestroy } from 'svelte';
  import { base } from './consoleBase';
  import {sectionHref} from './workspaceArchitecture';
  import { t, language } from './i18n';
  import { subscriptionLocales } from './subscription-format';
  import OwnerConnection from './OwnerConnection.svelte';
  import SupportRequests from './SupportRequests.svelte';
  export let csrf='';
  export let ownerSetup=false;
  export let tenant: string;
  export let apiPrefix = '';
  export let canTest = false;
  export let open:(pane:string)=>void;
  export let whatsappSenders:string[]=[];
  type ProviderName = 'meta' | 'twilio';
  type Provider = {enabled:boolean;configured:boolean;state:string;recipients:string[];missing_settings:string[];invalid_settings:string[]};
  type Plan = {id:string;name:string;monthly_pence:number;setup_pence:number;message_usage_model?:string};
  type Billing = {kind:string;plan:Plan|null;allowance:{used:number;paused:boolean}|null;usage_credit?:{available_pence:number;reserved_pence:number;spent_pence:number;unknown_reservations:number;paused:boolean};ai_processing_paused?:boolean;vat_percent?:number};
  type Status = {ready:boolean;tenant_active:boolean;subscription_enabled:boolean;blockers:{code:string;action:string}[];providers:{meta:Provider;twilio:Provider};setup?:{webhook_url:string;status_callback_url:string;public_https:boolean};billing?:Billing;voice:{configured:boolean;ready:boolean;compressed_audio_supported:boolean;bounded_audio_model:boolean;missing_settings:string[];invalid_settings:string[]}};
  let status: Status|null = null;
  let provider: ProviderName = 'meta';
  let providerChosen = false;
  let busy = false;
  let error = '';
  let copied = '';
  let copyLabel = '';
  let disposed = false;
  let lastCheck = 0;
  let controller: AbortController | undefined;
  const stateNames:Record<string,string> = {disabled:'Not enabled on this platform',unassigned:'Number still needs assigning',missing_settings:'Provider details needed',invalid_configuration:'Settings need correcting',configured:'Local settings ready'};
  const settingNames:Record<string,string> = {WHATSAPP_APP_SECRET:'Meta app secret',WHATSAPP_TOKEN:'Meta access token',WHATSAPP_VERIFY_TOKEN:'Webhook verification token',WHATSAPP_PHONE_ID:'Meta phone number ID',WHATSAPP_API_URL:'Meta API address',TWILIO_AUTH_TOKEN:'Twilio auth token',TWILIO_WHATSAPP_NUMBER:'Twilio WhatsApp sender number',OPENAI_API_KEY:'AI provider key'};
  const blockerNames:Record<string,string> = {whatsapp_not_configured:'Configure an enabled provider and assign its recipient to this company.',tenant_inactive:'Complete company activation.',whatsapp_subscription_inactive:'Activate WhatsApp access for this company.',whatsapp_not_in_plan:'WhatsApp is included from the Business plan; phone calling (experimental) is included in Scale.',whatsapp_allowance_exhausted:'The legacy message allowance is exhausted. Review your subscription.'};
  $: money = (pence:number) => new Intl.NumberFormat(subscriptionLocales[$language],{style:'currency',currency:'GBP',minimumFractionDigits:2,maximumFractionDigits:2}).format(pence/100);
  const link = (section:string) => sectionHref(base,section,tenant);
  $: providerName = provider === 'meta' ? 'Meta' : 'Twilio';
  $: selected = status?.providers[provider];
  $: hasRecipient = Boolean(selected?.recipients.length);
  $: providerReady = Boolean(!error && status?.ready && selected?.configured && hasRecipient && status.setup?.public_https);
  $: whatsappSenders = error ? [] : assignedNumbers(status);
  $: steps = status && selected ? [[status.tenant_active && status.subscription_enabled,'Your plan includes WhatsApp'],[hasRecipient,'Number assigned'],[selected.configured,'Provider settings'],[Boolean(status.setup?.public_https),'Public HTTPS']] as [boolean,string][] : [];
  function preferredProvider(providers:Status['providers']):ProviderName {
    const score=(p:Provider)=>p.configured ? 3 : !p.enabled ? 0 : p.recipients?.length ? 2 : 1;
    return score(providers.twilio)>=score(providers.meta)&&providers.twilio.enabled ? 'twilio' : 'meta';
  }
  function assignedNumbers(data:Status|null) {
    // A Meta phone number ID can look like a telephone number. Never use it as a chat destination.
    const sender=data?.providers.twilio;
    if(!data?.ready || !data.setup?.public_https || !sender?.enabled || !sender.configured)return [];
    // A legacy routing map can expose the same identifier under both providers.
    const metaIds = new Set(data.providers.meta.recipients);
    return sender.recipients.filter(number=>!metaIds.has(number) && /^[1-9]\d{6,14}$/.test(number))
      .map(number=>'+'+number);
  }
  function checkOnReturn(){
    if(!document.hidden && Date.now()-lastCheck>15000)void load();
  }
  onMount(() => { void load(); });
  onDestroy(() => { disposed = true; controller?.abort(); });
  async function load() {
    if (busy || disposed) return;
    const request = new AbortController(); controller = request;
    busy = true; error = ''; copied = '';
    const timeout = setTimeout(() => request.abort(), 15000);
    try {
      const response = await fetch(apiPrefix+'/admin/api/integrations?tenant='+encodeURIComponent(tenant), {credentials:'same-origin',cache:'no-store',signal:request.signal});
      if (!response.ok) throw new Error(response.status === 401 ? 'Your session expired. Sign in again.' : 'Could not load WhatsApp setup. Try refreshing.');
      const data = await response.json();
      if (disposed || request.signal.aborted) return;
      if (data.tenant !== tenant || !data.whatsapp?.providers?.meta || !data.whatsapp?.providers?.twilio) throw new Error('Could not load WhatsApp setup. Try refreshing.');
      status = data.whatsapp;
      if (!providerChosen && status) provider = preferredProvider(status.providers);
    } catch (failure) {
      if (!disposed && controller === request) error = request.signal.aborted ? 'Loading timed out. Try refreshing.' : failure instanceof Error && failure.message === 'Your session expired. Sign in again.' ? failure.message : 'Could not load WhatsApp setup. Try refreshing.';
    } finally { clearTimeout(timeout); if (!disposed && controller === request) {busy = false; lastCheck=Date.now();} }
  }
  async function copy(value:string, label:string) {
    try { await navigator.clipboard.writeText(value); if (!disposed) { copied = '{label} copied.'; copyLabel = label; } }
    catch { if (!disposed) copied = 'Copy is unavailable. Select the text and copy it manually.'; }
  }
  function chooseProvider(value:ProviderName) {
    provider = value; providerChosen = true; copied = '';
  }
  function copySetup() {
    if(!status || !selected)return;
    const urls=status.setup;
    const summary=[
      $t('WhatsApp setup for {tenant}',{tenant}),
      $t('Provider: {provider}',{provider:providerName}),
      $t('Assigned recipients: {recipients}',{recipients:selected.recipients.join(', ')||$t('Not assigned')}),
      $t('Incoming webhook: {url}',{url:urls?.webhook_url||$t('Awaiting public server address')}),
      ...(provider==='twilio'?[$t('Status callback: {url}',{url:urls?.status_callback_url||$t('Awaiting public server address')})]:[])
    ];
    void copy(summary.join('\n'),'Setup summary');
  }
  function settingLabel(setting:string, translate:typeof $t) { return translate(settingNames[setting] || 'Provider setting'); }
  function blockerLabel(code:string, translate:typeof $t) { return translate(blockerNames[code] || 'Review the provider settings before launch.'); }
</script>

<svelte:document on:visibilitychange={checkOnReturn}/>
<section class="whatsapp" lang={$language} dir={$language==='ar'?'rtl':'ltr'} aria-label={$t('WhatsApp setup')}>
  {#if error}<div class="notice error" role="alert">{$t(error)} <button type="button" on:click={load}>{$t('Try again')}</button></div>{/if}
  {#if !status && !error}<p role="status">{$t('Loading your WhatsApp setup…')}</p>{/if}
  {#if status && selected}
    <div class="panel readiness" class:ready={providerReady}>
      <div class="heading">
        <h2>{$t(status.billing?.allowance?.paused ? 'WhatsApp paused — monthly allowance reached' : providerReady ? 'Local setup ready — test before launch' : 'Finish setup')}</h2>
        <button type="button" disabled={busy} on:click={load}>{$t(busy?'Checking…':'Refresh setup')}</button>
      </div>
      <div class="provider-picker" role="group" aria-label={$t('Choose how to connect')}>
        <button type="button" aria-pressed={provider === 'meta'} on:click={()=>chooseProvider('meta')}>Meta Cloud API</button>
        <button type="button" aria-pressed={provider === 'twilio'} on:click={()=>chooseProvider('twilio')}>Twilio</button>
        <span>{$t(stateNames[selected.state]||'Check settings')}</span>
      </div>
      {#if !selected.enabled}<p>{$t('This provider is disabled in the platform settings. Ask the operator to enable it, or use the other available provider.')}</p>{/if}
      <ol class="steps">{#each steps as [done,label],index}<li class:done class:next={!done && steps.findIndex(row=>!row[0])===index}><span class="mark" aria-hidden="true">{done ? '✓' : ''}</span><span>{$t(label)}</span>{#if !done && index===0}<a href={link('subscription')}>{$t('See plans')}</a>{/if}</li>{/each}</ol>
      {#if selected.recipients.length}<p class="number">{$t(provider==='meta'?'Phone number ID':'WhatsApp number')}: {#each selected.recipients as recipient}<code dir="ltr">{provider === 'twilio' ? '+'+recipient : recipient}</code> {/each}</p>{/if}
      {#if providerReady}
        <p>{$t('Send a simple message from another phone. Ask about a saved product, opening hours or contact details. Testing can consume AI credit and incur provider charges.')}</p>
        <div class="provider-picker">
          {#if canTest}<button type="button" on:click={()=>open('test')}>{$t('Agent testing')}</button>{/if}
          <button type="button" on:click={()=>open('share')}>{$t('Create a link or QR')}</button>
        </div>
      {/if}
      {#if status.billing?.usage_credit}<p>{$t('AI credit left')}: <strong><bdi>{money(status.billing.usage_credit.available_pence)}</bdi></strong> · <a href={link('budget')}>{$t('Top up')}</a></p>{/if}
    </div>

    {#if ownerSetup&&provider==='twilio'}
      <OwnerConnection {tenant} {csrf} {apiPrefix} channel="whatsapp" disabled={busy} on:change={load}/>
    {/if}

    {#if ownerSetup && !status.providers.meta.recipients.length && !status.providers.twilio.recipients.length}
      <details class="panel"><summary>{$t('Get help with setup')}</summary>
        <SupportRequests {tenant} {csrf} {apiPrefix} setupChannel="whatsapp" {provider} canManageBilling={ownerSetup}/>
      </details>
    {/if}

    <details class="panel"><summary>{$t('Provider settings and troubleshooting')}</summary>
      <p>{$t('Provider: {provider}',{provider:providerName})}</p>
      <ol class="guide">
        <li>{$t(provider==='meta'?'Verify your business number in Meta and copy its phone number ID.':'Register your WhatsApp sender in Twilio.')} <a href={provider==='meta'?'https://developers.facebook.com/docs/whatsapp/cloud-api/get-started':'https://www.twilio.com/docs/whatsapp/self-sign-up'} target="_blank" rel="noopener noreferrer">{$t('Official {provider} setup guide',{provider:providerName})} ↗</a></li>
        <li>{provider==='twilio'?$t('Use Verify and connect Twilio above to link the registered sender.'):$t('Ask your platform operator to save the provider credentials securely and assign the sender to {tenant}.',{tenant})}
          <div class="provider-picker"><button type="button" disabled={busy || Boolean(error)} on:click={copySetup}>{$t('Copy setup summary for your operator')}</button></div>
        </li>
        <li>{$t('Paste these addresses into {provider}.',{provider:providerName})}
          <div class="copy"><label>{$t('Incoming messages')}<input readonly dir="ltr" value={status.setup?.webhook_url||''} placeholder={$t('Available after public HTTPS server setup')} spellcheck="false" /></label><button type="button" disabled={!status.setup?.webhook_url} on:click={()=>copy(status!.setup!.webhook_url,'Webhook URL')}>{$t('Copy')}</button></div>
          {#if provider === 'twilio'}<div class="copy"><label>{$t('Delivery updates')}<input readonly dir="ltr" value={status.setup?.status_callback_url||''} placeholder={$t('Available after public HTTPS server setup')} spellcheck="false" /></label><button type="button" disabled={!status.setup?.status_callback_url} on:click={()=>copy(status!.setup!.status_callback_url,'Status callback URL')}>{$t('Copy')}</button></div>{/if}
        </li>
      </ol>
      {#if copied}<p role="status">{$t(copied,{label:$t(copyLabel)})}</p>{/if}
      <p class="hint">{$t('{provider} bills you separately for messages.',{provider:providerName})} <a href={provider==='meta'?'https://business.whatsapp.com/products/platform-pricing':'https://www.twilio.com/en-us/whatsapp/pricing'} target="_blank" rel="noopener noreferrer">{$t('Current {provider} rates',{provider:providerName})} ↗</a></p>
      {#if status.blockers.length || selected.missing_settings.length || selected.invalid_settings.length}<details><summary>{$t('What still needs fixing')}</summary><ul>{#each status.blockers as blocker}<li>{blockerLabel(blocker.code,$t)}</li>{/each}{#each selected.missing_settings as setting}<li>{$t('Add {setting}.',{setting:settingLabel(setting,$t)})}</li>{/each}{#each selected.invalid_settings as setting}<li>{$t('Correct {setting}.',{setting:settingLabel(setting,$t)})}</li>{/each}</ul></details>{/if}
      <details><summary>{$t('Voice messages')}</summary><p>{$t(status.voice.ready?'Customers can send voice notes of up to 60 seconds. Replies are text.':'Voice notes are not set up yet. Customers can still type.')}</p></details>
    </details>
  {/if}
</section>

<style>
  .heading{display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;margin-bottom:16px}
  .whatsapp{display:grid;gap:20px;min-width:0;color:var(--v7-ink);overflow-wrap:anywhere}.panel{padding:22px 24px;border:1px solid var(--v7-line);border-radius:var(--v7-radius-panel);background:var(--v7-surface);min-width:0}details.panel{padding-block:8px}h2{margin:0;font-size:var(--v7-text-xl);font-weight:600}p,li{font-size:var(--v7-text-sm);line-height:1.6}p{margin:12px 0 0;color:var(--v7-ink-soft)}.hint{color:var(--v7-muted);padding-bottom:8px}
  .steps{list-style:none;margin:16px 0 0;padding:0}.steps li{display:flex;flex-wrap:wrap;align-items:center;gap:12px;min-height:44px;color:var(--v7-muted)}.steps li.next{color:var(--v7-ink);font-weight:600}.steps a{margin-inline-start:auto}.mark{display:grid;place-items:center;width:22px;height:22px;box-sizing:border-box;border:1.5px solid var(--v7-control-line);border-radius:50%;font-size:12px;flex:none}.done .mark{background:var(--v7-accent);border-color:var(--v7-accent);color:#fff}.next .mark{border:6px solid var(--v7-accent)}
  .provider-picker{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin-top:8px}.provider-picker span{font-size:var(--v7-text-sm);color:var(--v7-muted)}button{min-height:44px;padding:8px 16px;border:1px solid var(--v7-control-line);border-radius:var(--v7-radius-control);background:var(--v7-surface);color:var(--v7-ink);font:inherit;font-size:var(--v7-text-sm);font-weight:600;cursor:pointer}button:hover:not(:disabled){background:var(--v7-soft)}button:disabled{opacity:.55;cursor:not-allowed}button[aria-pressed=true]{background:var(--v7-mint-soft);border-color:var(--v7-accent);color:var(--v7-on-mint)}
  .guide{display:grid;gap:14px;margin:18px 0;padding-inline-start:20px}.copy{display:flex;align-items:end;gap:8px;margin-top:10px;max-width:640px}.copy label{flex:1;display:grid;gap:6px;font-size:var(--v7-text-xs);font-weight:600;min-width:0}input{width:100%;min-width:0;min-height:44px;box-sizing:border-box;padding:10px 12px;border:1px solid var(--v7-control-line);border-radius:var(--v7-radius-control);background:var(--v7-canvas);color:var(--v7-ink);font:inherit}
  summary{min-height:44px;align-content:center;font-size:var(--v7-text-sm);font-weight:600;cursor:pointer;color:var(--v7-link)}a{color:var(--v7-link)}.notice{padding:14px 18px;border:1px solid var(--v7-danger-line);border-radius:var(--v7-radius-control);background:var(--v7-danger-soft);color:var(--v7-danger);font-size:var(--v7-text-sm)}:is(a,button,input,summary):focus-visible{outline:3px solid var(--v7-focus);outline-offset:3px}@media(max-width:600px){.panel{padding-inline:18px}}
</style>
