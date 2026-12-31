<script lang="ts">
  import {onMount,onDestroy,createEventDispatcher} from 'svelte';
  import {t,language} from './i18n';
  import {subscriptionLocales} from './subscription-format';
  export let tenant:string;
  export let csrf:string;
  export let canManageBilling=true;
  export let canViewCosts=true;
  export let isPlatform=false;
  export let apiPrefix='';
  export let showInitialBudgetChoice=false;
  export let presentation:'full'|'initial'|'history'='full';
  type Recharge={enabled:boolean;amount_pence:number;charge_pence:number;threshold_pence:number;cap_pence:number;cap_choices:number[];spent_this_month_pence:number;pending_this_month_pence:number;blocked_reason:string;live_available:boolean;attempts:{status:string;amount_pence:number;created:number;failure_code:string}[]};
  type MonthlySchedule={enabled:boolean;status:string;pack_id:string;credit_pence:number;next_due:number|null;cancel_at_end:boolean;checkout_pending:boolean;automatic_tax?:boolean;packs:{id:string;credit_pence:number;total_pence:number;tax_pence:number}[]};
  type Budget={initial_pack:string;processing_available:boolean;checkout_requests:{pack_id:string;request_id:string;status:string}[];available_pence:number;balance_pence:number;pending_usage_pence:number;added_pence:number;used_pence:number;monthly_spent_pence:number;month:string;paused:boolean;review_required:boolean;configured:boolean;internal:boolean;trial_active?:boolean;packs:{id:string;credit_pence:number;total_pence:number;tax_pence:number}[];transactions:{label:string;created:number|string;amount_pence:number;direction:string;receipt_url:string|null;less_than_penny?:boolean}[];page:number;has_next:boolean;automatic_recharge:Recharge;monthly_schedule?:MonthlySchedule;alerts:{enabled:boolean;email_enabled:boolean;threshold_pence:number;threshold_choices:number[]};notifications:{id:string;kind:string;created:number;seen:boolean;details:Record<string,unknown>}[];terms:{rates_url:string;month_reset:string;summary:string}};
  const dispatch=createEventDispatcher<{initialbudget:{total_pence:number};creditstatus:{tenant:string;alerts:{code:string;message:string}[]}}>();
  let data:Budget|null=null;
  let busy=false,error='',message='',page=1;
  let alertsEnabled=true,emailEnabled=false,alertThreshold=200,cap=2500;
  let reviewRecharge=false,accepted=false,initialPack='';
  let schedulePack='gbp_10',scheduleTouched=false;
  $: if(data?.monthly_schedule?.pack_id && !scheduleTouched) schedulePack=data.monthly_schedule.pack_id;
  let controller:AbortController|undefined;
  let disposed=false,confirmedReturn=false;
  const requestIds=new Map<string,string>();
  $: locale=subscriptionLocales[$language];
  $: money=(amount:number)=>new Intl.NumberFormat(locale,{style:'currency',currency:'GBP'}).format(amount/100);
  $: date=(value:number|string)=>new Intl.DateTimeFormat(locale,{dateStyle:'medium',timeStyle:'short',timeZone:'UTC'}).format(new Date(typeof value==='number'?value*1000:value));
  function requestId(key:string){
    const storageKey='v7-budget-request:'+tenant+':'+key;
    let id=requestIds.get(key);try{id=id||sessionStorage.getItem(storageKey)||undefined;}catch{/* Optional storage. */}
    if(!id||!/^[A-Za-z0-9_-]{8,100}$/.test(id))id=crypto.randomUUID();
    requestIds.set(key,id);try{sessionStorage.setItem(storageKey,id);}catch{/* In-view deduplication remains. */}return id;
  }
  function clearId(key:string){requestIds.delete(key);try{sessionStorage.removeItem('v7-budget-request:'+tenant+':'+key);}catch{/* Optional storage. */}}
  function syncRequests(result:Budget){
    for(const pack of result.packs){const key='funds:'+pack.id;const rows=result.checkout_requests||[];const pending=rows.find(row=>row.pack_id===pack.id&&!['paid','expired','cancelled','failed'].includes(row.status));
      let previous=requestIds.get(key);try{previous=previous||sessionStorage.getItem('v7-budget-request:'+tenant+':'+key)||undefined;}catch{/* Optional storage. */}
      if(pending){requestIds.set(key,pending.request_id);try{sessionStorage.setItem('v7-budget-request:'+tenant+':'+key,pending.request_id);}catch{/* Optional storage. */}}
      else if(rows.some(row=>row.pack_id===pack.id&&row.request_id===previous)){clearId(key);}
    }
  }
  function safeError(code:string){
    const errors:Record<string,string>={
      budget_live_recharge_not_enabled:'Automatic recharge is awaiting platform activation. You can add funds manually.',
      budget_payment_needs_review:'This authorisation needs review. Contact support before trying again.',
      budget_payment_in_progress:'A payment is already being checked. Refresh your balance before trying again.',
      budget_authorisation_required:'Review the recharge amount and monthly limit, then confirm your authorisation.',
      budget_authorisation_mismatch:'Your authorisation could not be confirmed. Refresh and try again.',
      budget_authorisation_needs_review:'This authorisation needs review. Contact support before trying again.',
      budget_active_business_required:'Activate your business subscription before adding AI funds.',
      budget_monthly_checkout_pending:'A monthly credit checkout is already in progress. Refresh AI Budget before changing the amount. If you have not paid, retry the original amount.',
      budget_checkout_unavailable:'Checkout is unavailable. Check your subscription and business approval, then try again.',
      trial_credit_ceiling:'The trial includes £1 of free AI credit. Extra credit cannot be added during the trial.',
      business_approval_required:'Your business needs approval before making a payment.',
      unauthorized:'Your sign-in has expired. Sign in again.',forbidden:'You do not have permission to change billing settings.',
      invalid_budget_settings:'Check your alert and spending settings.',invalid_budget_request:'Refresh AI Budget before trying again.'};
    return errors[code]||'AI Budget could not be updated. Refresh before trying again, or contact support.';
  }
  async function read(path:string,body?:Record<string,unknown>,signal?:AbortSignal){
    const response=await fetch(apiPrefix+'/billing/ai-budget'+path+(path.includes('?')?'&':'?')+'tenant='+encodeURIComponent(tenant),{credentials:'same-origin',signal,...(body?{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},body:JSON.stringify(body)}:{})});
    const result=await response.json();
    if(!response.ok)throw new Error(String(result.error||''));
    return result;
  }
  function apply(result:Budget){
    if(result.automatic_recharge.enabled){for(const choice of result.automatic_recharge.cap_choices)clearId('authorise:'+choice);}
    data=result;syncRequests(result);initialPack=result.initial_pack||'';dispatch('initialbudget',{total_pence:result.packs.find(pack=>pack.id===initialPack)?.total_pence||0});alertsEnabled=result.alerts.enabled;emailEnabled=result.alerts.email_enabled;
    alertThreshold=result.alerts.threshold_pence;cap=result.automatic_recharge.cap_pence;
    const alerts=result.internal?[]:result.review_required?[{code:'financial_review_required',message:'Your AI balance needs a review.'}]:result.paused?[{code:'insufficient_credit',message:'Add AI funds to resume paid responses.'}]:[];
    dispatch('creditstatus',{tenant,alerts});
  }
  async function refresh(){
    if(disposed||!canViewCosts)return;
    controller?.abort();const request=new AbortController();controller=request;busy=true;error='';
    const timeout=setTimeout(()=>request.abort(),25000);
    try{const result=await read('?page='+page,undefined,request.signal);if(!disposed&&controller===request&&!request.signal.aborted)apply(result);}
    catch(failure){if(!disposed&&controller===request)error=request.signal.aborted?'The update could not be confirmed. Refresh your balance before trying again.':safeError(failure instanceof Error?failure.message:'');}
    finally{clearTimeout(timeout);if(!disposed&&controller===request){busy=false;controller=undefined;}}
  }
  async function action(path:string,body:Record<string,unknown>){
    if(disposed||busy||!canManageBilling)return;
    const request=new AbortController();controller=request;busy=true;error='';message='';
    const timeout=setTimeout(()=>request.abort(),25000);
    try{
      const result=await read(path,body,request.signal);
      if(disposed||controller!==request||request.signal.aborted)return;
      if(result.url){const destination=new URL(result.url);if(destination.protocol!=='https:'||destination.hostname!=='checkout.stripe.com')throw new Error('');window.location.assign(result.url);return;}
      if(path==='/checkout'&&['paid','expired','failed'].includes(result.status)&&typeof body.pack_id==='string')clearId('funds:'+body.pack_id);
      if(path==='/automatic-recharge/disable'||path==='/automatic-recharge/confirm'){for(const choice of data?.automatic_recharge.cap_choices||[])clearId('authorise:'+choice);}
      reviewRecharge=false;accepted=false;message='AI Budget settings saved.';
      const report=await read('?page='+page,undefined,request.signal);
      if(!disposed&&controller===request&&!request.signal.aborted)apply(report);
    }catch(failure){if(!disposed&&controller===request)error=request.signal.aborted?'The update could not be confirmed. Refresh your balance before trying again.':safeError(failure instanceof Error?failure.message:'');}
    finally{clearTimeout(timeout);if(!disposed&&controller===request){busy=false;controller=undefined;}}
  }
  onMount(()=>{void (async()=>{await refresh();if(!disposed&&!confirmedReturn&&new URLSearchParams(window.location.search).get('authorisation')==='processing'){confirmedReturn=true;await action('/automatic-recharge/confirm',{});}})();});
  onDestroy(()=>{disposed=true;controller?.abort();});
</script>

<section class="budget" id="ai-budget" aria-label={$t('AI Budget')} aria-busy={busy}>
  <header><div><h2>{$t(presentation==='history'?'Your usage and balance history':presentation==='initial'?'Initial AI budget':'Your AI balance')}</h2><p>{$t(presentation==='history'?'Review recorded usage and purchases, with receipts where available.':presentation==='initial'?'Optional initial funding, separate from your subscription.':'Each paid month includes AI credit for your plan. Extra credit can be bought if you need more than the included amount.')}</p></div><button class="secondary" disabled={busy} on:click={refresh}>{$t('Refresh balance')}</button></header>
  {#if error}<p class="notice error" role="alert">{$t(error)}</p>{/if}
  {#if message}<p class="notice" role="status">{$t(message)}</p>{/if}
  {#if data}
    {#if data.internal}
      <p class="notice">{$t('This internal workspace uses platform funding. It does not need a customer AI balance.')}</p>
      {#if isPlatform}<a href="/console/provider-funding">{$t('Open AI Provider Funding')}</a>{/if}
    {:else}
      <div class="balance-card"><p class="balance"><bdi>{money(data.available_pence)}</bdi><span>{$t('available')}</span></p><p>{$t('{used} used · {added} added',{used:money(data.used_pence),added:money(data.added_pence)})}</p>{#if data.pending_usage_pence}<p>{$t('{amount} is awaiting usage confirmation.',{amount:money(data.pending_usage_pence)})}</p>{/if}</div>
      {#if data.trial_active}<p class="notice" role="status">{$t('Your trial includes £1 of free AI credit. Paid replies pause when that credit runs out. Extra credit cannot be added during the trial.')}</p>{/if}
      {#if data.review_required}<p class="notice" role="status">{$t('Your balance needs a review. Contact support; your recorded funds and history are preserved.')}</p>{:else if !data.processing_available}<p class="notice" role="status">{$t('AI processing is temporarily unavailable. Your balance is preserved; adding funds will not resolve this.')}</p>{:else if data.paused}<p class="notice" role="status">{$t(data.trial_active?'Paid replies pause when the £1 trial credit runs out. Saved business knowledge remains available.':'Add funds to resume paid AI responses. Your contact details and saved business information remain available.')}</p>{/if}
      {#if showInitialBudgetChoice && !data.trial_active}<article class="panel"><h3>{$t('Initial AI budget')}</h3><form on:submit|preventDefault={()=>action('/preferences',{initial_pack:initialPack})}><label>{$t('Choose initial funding')}<select bind:value={initialPack} disabled={busy||!canManageBilling}><option value="">{$t('Choose later')}</option>{#each data.packs as pack}<option value={pack.id}>{money(pack.credit_pence)}</option>{/each}</select></label><p>{$t('Save your initial funding choice, then complete its separate checkout after business activation. This choice does not take payment or create a monthly purchase.')}</p><button disabled={busy||!canManageBilling}>{$t('Save initial budget choice')}</button></form></article>{/if}
      {#if presentation==='full' && !data.trial_active}<div class="budget-grid">
        <article class="panel"><h3>{$t('Add funds')}</h3><p>{$t('One-off payment. You receive the full credit amount. The listed price is the complete charge, the same whichever card you use, and nothing extra is added at checkout.')}</p><div class="fund-buttons">{#each data.packs as pack}<button disabled={busy||!canManageBilling||!data.configured} on:click={()=>action('/checkout',{pack_id:pack.id,request_id:requestId('funds:'+pack.id)})}>{money(pack.credit_pence)}<small>{$t(pack.tax_pence?'Pay {price} including VAT':'Pay {price}',{price:money(pack.total_pence)})}</small></button>{/each}</div></article>
        <article class="panel"><h3>{$t('Monthly scheduled AI credit')}</h3><p>{$t('Added every month. Unused credit carries forward. Change or cancel any time.')}</p>
          {#if data.monthly_schedule?.enabled}
            <strong>{$t('Current schedule: {amount} of credit / month',{amount:money(data.monthly_schedule.credit_pence)})}</strong>
            {#if data.monthly_schedule.next_due}<p>{data.monthly_schedule.cancel_at_end?$t('Ends on {date}. Your existing AI balance stays available.',{date:date(data.monthly_schedule.next_due)}):$t('Next scheduled payment: {date}',{date:date(data.monthly_schedule.next_due)})}</p>{/if}
          {:else}
            <p class="small">{$t('No monthly schedule set up yet.')}</p>
          {/if}
          <form on:submit|preventDefault={()=>{scheduleTouched=false;void action('/schedule',{pack_id:schedulePack});}}>
            <label>{$t('Monthly amount')}<select bind:value={schedulePack} on:change={()=>scheduleTouched=true} disabled={busy||!canManageBilling||!data.configured}>{#each (data.monthly_schedule?.packs||data.packs) as pack}<option value={pack.id}>{$t('{credit} credit / month · pay {price}',{credit:money(pack.credit_pence),price:money(pack.total_pence)})}</option>{/each}</select></label>
            <div class="fund-buttons">
              <button disabled={busy||!canManageBilling||!data.configured}>{data.monthly_schedule?.enabled?$t('Update monthly amount'):$t('Set up monthly AI credit')}</button>
              {#if data.monthly_schedule?.enabled && !data.monthly_schedule.cancel_at_end}<button type="button" class="secondary" disabled={busy||!canManageBilling||!data.configured} on:click={()=>action('/schedule/cancel',{})}>{$t('Cancel monthly schedule')}</button>{/if}
              {#if data.monthly_schedule?.enabled && data.monthly_schedule.cancel_at_end}<button type="button" class="secondary" disabled={busy||!canManageBilling||!data.configured} on:click={()=>action('/schedule/reactivate',{})}>{$t('Keep monthly schedule')}</button>{/if}
            </div>
          </form>
        </article>
        <article class="panel"><h3>{$t('Monthly spending')}</h3><p class="figure"><bdi>{money(data.monthly_spent_pence)}</bdi></p><p>{$t('Used this month (UTC)')}</p><p>{$t('Automatic purchases: {spent} of {cap}',{spent:money(data.automatic_recharge.spent_this_month_pence),cap:money(data.automatic_recharge.cap_pence)})}</p>{#if data.automatic_recharge.pending_this_month_pence}<p>{$t('{amount} of the limit is awaiting payment confirmation.',{amount:money(data.automatic_recharge.pending_this_month_pence)})}</p>{/if}</article>
        <article class="panel"><h3>{$t('Automatic £5 recharge')}</h3><p>{$t('Automatically add £5 when your settled AI balance falls below £2.')}</p><strong>{$t(data.automatic_recharge.enabled?(data.automatic_recharge.blocked_reason?'Paused':'Enabled'):'Disabled')}</strong><p>{$t('Monthly automatic purchase limit: {amount}',{amount:money(data.automatic_recharge.cap_pence)})}</p><p class="small">{$t('Limits automatic purchases only. Resets each month (UTC).')}</p>
          {#if data.automatic_recharge.blocked_reason}<p class="notice">{$t('Automatic recharge needs attention. Add funds manually or review your payment authorisation.')}</p>{/if}
          {#if data.automatic_recharge.enabled}<button class="secondary" disabled={busy||!canManageBilling} on:click={()=>action('/automatic-recharge/disable',{})}>{$t('Disable automatic recharge')}</button><button class="secondary" disabled={busy||!canManageBilling} on:click={()=>reviewRecharge=!reviewRecharge}>{$t('Change spending limit')}</button>
          {:else if data.automatic_recharge.live_available}<button disabled={busy||!canManageBilling} on:click={()=>reviewRecharge=!reviewRecharge}>{$t('Set up automatic recharge')}</button>
          {:else}<p class="small">{$t('Automatic recharge is awaiting platform activation. You can add funds manually.')}</p>{/if}
          {#if data.automatic_recharge.attempts.some(attempt=>['reserved','requires_action','unknown','processing'].includes(attempt.status))}<button class="secondary" disabled={busy||!canManageBilling} on:click={()=>action('/automatic-recharge/resolve',{})}>{$t('Review or cancel pending payment')}</button>{/if}
          {#if data.automatic_recharge.blocked_reason&&!data.automatic_recharge.attempts.some(attempt=>['reserved','dispatching','requires_action','unknown','processing'].includes(attempt.status))}<button class="secondary" disabled={busy||!canManageBilling} on:click={()=>reviewRecharge=!reviewRecharge}>{$t('Review payment authorisation')}</button>{/if}
          {#if !data.automatic_recharge.enabled&&data.automatic_recharge.blocked_reason==='authorisation_pending'}<button class="secondary" disabled={busy||!canManageBilling} on:click={()=>action('/automatic-recharge/disable',{})}>{$t('Cancel pending card setup')}</button>{/if}
          {#if reviewRecharge}<form on:submit|preventDefault={()=>action('/automatic-recharge/authorise',{cap_pence:Number(cap),accepted_terms:accepted,request_id:requestId('authorise:'+cap)})}><label>{$t('Monthly automatic purchase limit')}<select bind:value={cap}>{#each data.automatic_recharge.cap_choices as choice}<option value={choice}>{money(choice)}</option>{/each}</select></label><p>{$t('Authorise future {price} card payments, each adding £5 of credit, when your settled balance is below £2, up to {cap} each calendar month (UTC).',{price:money(data.automatic_recharge.charge_pence),cap:money(Number(cap))})}</p><p class="small">{$t('You can disable future recharges at any time. An already-started payment may complete. Each {price} payment adds £5 of V7 AI balance and includes any applicable VAT.',{price:money(data.automatic_recharge.charge_pence)})}</p><label class="check"><input type="checkbox" bind:checked={accepted} required/><span>{$t('I authorise these automatic payments and accept the displayed amount and monthly limit.')}</span></label><button disabled={busy||!accepted}>{$t('Authorise securely with Stripe')}</button></form>{/if}
        </article>
        <article class="panel"><h3>{$t('Low-balance alerts')}</h3><form on:submit|preventDefault={()=>action('/preferences',{alerts_enabled:alertsEnabled,email_alerts:emailEnabled,alert_threshold_pence:Number(alertThreshold)})}><label class="check"><input type="checkbox" bind:checked={alertsEnabled} disabled={!canManageBilling||busy}/><span>{$t('Show low-balance alerts')}</span></label><label class="check"><input type="checkbox" bind:checked={emailEnabled} disabled={!canManageBilling||busy}/><span>{$t('Email me low-balance alerts')}</span></label><label>{$t('Notify below')}<select bind:value={alertThreshold} disabled={!canManageBilling||busy}>{#each data.alerts.threshold_choices as threshold}<option value={threshold}>{money(threshold)}</option>{/each}</select></label><button disabled={busy||!canManageBilling}>{$t('Save alert settings')}</button></form></article>
      </div>
      {/if}<p class="terms">{$t('Cost depends on the model and how much text or audio it handles. Each paid month includes AI credit for your plan.')} <a href={data.terms.rates_url}>{$t('View usage prices and payment terms')}</a></p>
      {#if presentation==='full' && data.notifications.length}<article class="panel"><h3>{$t('Budget notifications')}</h3>{#each data.notifications as notice}<div class="notification"><p>{$t(notice.kind==='low_balance'?'Your AI balance is running low.':notice.kind==='recharge_succeeded'?'£5 was added by automatic recharge.':notice.kind==='recharge_cap'?'Your monthly automatic purchase limit has been reached.':notice.kind==='authentication_required'?'Your card needs confirmation. Automatic recharge is paused.':'A payment needs attention. Review your AI Budget settings.')} <small>{date(notice.created)}</small></p>{#if !notice.seen}<button class="secondary" disabled={busy||!canManageBilling} on:click={()=>action('/notifications/seen',{id:notice.id})}>{$t('Mark as read')}</button>{/if}</div>{/each}</article>{/if}
      {#if presentation!=='initial'}<article class="panel"><h3>{$t('Balance and usage history')}</h3>
      <!-- svelte-ignore a11y_no_noninteractive_tabindex (Keyboard users must be able to scroll the transaction table.) -->
      <div class="history" role="region" aria-label={$t('Balance and usage history')} tabindex="0"><table><thead><tr><th>{$t('Date (UTC)')}</th><th>{$t('Description')}</th><th>{$t('Balance change')}</th><th>{$t('Receipt')}</th></tr></thead><tbody>{#each data.transactions as entry}<tr><td>{date(entry.created)}</td><td>{$t(entry.label)}</td><td><bdi>{entry.direction==='used'?'−':'+'}{entry.less_than_penny?$t('Less than £0.01'):money(entry.amount_pence)}</bdi></td><td>{#if entry.receipt_url}<a href={entry.receipt_url} target="_blank" rel="noopener noreferrer">{$t('View receipt')}</a>{:else}{$t('Not available')}{/if}</td></tr>{:else}<tr><td colspan="4">{$t('No transactions yet.')}</td></tr>{/each}</tbody></table></div><div class="pagination"><button class="secondary" disabled={busy||page===1} on:click={()=>{page--;void refresh();}}>{$t('Previous')}</button><span>{$t('Page {page}',{page})}</span><button class="secondary" disabled={busy||!data.has_next} on:click={()=>{page++;void refresh();}}>{$t('Next')}</button></div></article>{/if}
    {/if}
  {:else if busy}<p role="status">{$t('Loading AI Budget…')}</p>{/if}
</section>

<style>
  .budget{display:grid;grid-template-columns:minmax(0,1fr);gap:20px;color:var(--v7-ink);min-width:0;width:100%;box-sizing:border-box}
  .budget header{display:flex;align-items:start;justify-content:space-between;gap:16px}
  .budget h2,.budget h3,.budget p{margin-block:0 12px}
  .budget h2{font-size:var(--v7-text-xl);font-weight:600}
  .budget h3{font-size:var(--v7-text-md);font-weight:600}
  .budget-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px}
  .panel,.balance-card{min-width:0;max-width:100%;box-sizing:border-box;padding:22px;border:1px solid var(--v7-line);border-radius:var(--v7-radius-panel);background:var(--v7-surface)}
  .balance-card{background:var(--v7-tint);border-color:var(--v7-tint-line)}
  .balance{display:flex;align-items:baseline;gap:12px;flex-wrap:wrap}
  .balance bdi{font-size:var(--v7-text-figure);font-weight:650;letter-spacing:-.04em;font-variant-numeric:tabular-nums;color:var(--v7-ink)}
  .balance span,.small,.terms{color:var(--v7-muted);font-size:var(--v7-text-sm);line-height:1.6}
  .figure{font-size:var(--v7-text-2xl);font-weight:650;font-variant-numeric:tabular-nums;color:var(--v7-ink)}
  .fund-buttons{display:flex;flex-wrap:wrap;gap:10px;margin-block:14px}
  .budget button{min-height:44px;border:1px solid var(--v7-accent);border-radius:var(--v7-radius-control);background:var(--v7-accent);color:#fff;padding-block:10px;padding-inline:16px;font:inherit;font-size:var(--v7-text-sm);font-weight:600;cursor:pointer}
  .budget button:hover:not(:disabled){background:color-mix(in srgb,var(--v7-accent) 84%,var(--v7-brand-deep));border-color:color-mix(in srgb,var(--v7-accent) 84%,var(--v7-brand-deep))}
  .budget button.secondary{background:var(--v7-surface);color:var(--v7-ink);border-color:var(--v7-control-line)}
  .budget button.secondary:hover:not(:disabled){background:var(--v7-soft);border-color:var(--v7-accent);color:var(--v7-ink)}
  .budget button:disabled{opacity:.55;cursor:not-allowed}
  .budget button small{display:block;font-size:var(--v7-text-xs);font-weight:400;opacity:.92}
  .budget button:focus-visible,.budget a:focus-visible,.budget input:focus-visible,.budget select:focus-visible{outline:3px solid var(--v7-focus);outline-offset:2px}
  .budget a{color:var(--v7-link);text-decoration:underline}
  .budget form{display:grid;gap:14px;margin-block-start:14px}
  .budget label{display:grid;gap:7px;font-size:var(--v7-text-xs);font-weight:600}
  .budget .check{display:flex;align-items:start;gap:10px;line-height:1.5;font-size:var(--v7-text-sm);font-weight:500}
  .budget input[type=checkbox]{width:18px;height:18px;accent-color:var(--v7-accent);flex:none;margin-block:2px}
  .budget select{min-height:44px;border:1px solid var(--v7-control-line);border-radius:var(--v7-radius-control);padding-block:8px;padding-inline:12px;background:var(--v7-surface);color:var(--v7-ink);font:inherit;font-size:var(--v7-text-sm)}
  .notice{padding-block:12px;padding-inline:16px;background:var(--v7-mint-soft);border:1px solid var(--v7-mint-line);border-radius:var(--v7-radius-control);color:var(--v7-on-mint);line-height:1.6}
  .notice.error{border-color:var(--v7-danger-line);background:var(--v7-danger-soft);color:var(--v7-danger)}
  .notification{display:flex;justify-content:space-between;align-items:center;gap:14px;border-block-start:1px solid var(--v7-line);padding-block:12px}
  .notification small{display:block;color:var(--v7-muted);font-size:var(--v7-text-xs)}
  .history{overflow:auto;border:1px solid var(--v7-line);border-radius:var(--v7-radius-control)}
  .history table{width:100%;border-collapse:collapse;font-size:var(--v7-text-sm)}
  .history th,.history td{padding:12px;text-align:start;border-block-end:1px solid var(--v7-line);white-space:nowrap;font-variant-numeric:tabular-nums}
  .history thead th{background:var(--v7-canvas);color:var(--v7-muted);font-size:var(--v7-text-xs);font-weight:600}
  .history tbody tr:last-child td{border-block-end:0}
  .history tbody tr:hover{background:var(--v7-canvas)}
  .pagination{display:flex;align-items:center;justify-content:space-between;gap:12px;margin-block-start:14px;font-size:var(--v7-text-xs);color:var(--v7-muted)}
  @media(max-width:720px){.budget-grid{grid-template-columns:1fr}.budget header{flex-direction:column}.panel,.balance-card{padding:18px}.notification{flex-direction:column;align-items:stretch}.fund-buttons button{flex:1}}
</style>
