<script lang="ts">
  import {onMount,createEventDispatcher} from 'svelte';
  import {t} from './i18n';
  import {referralCodeFromSearch} from './referral-link';
  export let tenant:string;
  export let csrf:string;
  export let apiPrefix='';
  export let isPlatform=false;
  export let configured=false;
  type Reward={id:string;kind:string;percent:number;status:string};
  type Report={signup_code?:string;referred_businesses_paid:number;program:{enabled:number;percent:number;joining_setup_percent:number;sponsor_setup_percent:number};payments_configured:boolean;code:string;link:string;claim:{percent:number;joining_setup_percent:number;status:string}|null;rewards:Reward[]};
  let data:Report|null=null;
  let code='';
  let busy=false;
  let error='';
  let message='';
  const dispatch=createEventDispatcher<{changed:void}>();
  const errors:Record<string,string>={invalid_referral_code:'Enter a valid referral code.',invalid_or_self_referral:'This code is invalid or belongs to your own business.',referral_already_accepted:'This business or owner has already accepted a referral.',referral_program_disabled:'New referrals are currently disabled.',referral_requires_new_business_before_checkout:'Accept a referral before your first checkout. Existing or complimentary businesses cannot claim a welcome discount.',referral_does_not_stack_with_existing_discount:'Your existing discount stays in place. This reward remains available.',active_paid_subscription_required:'An active paid subscription is needed to apply a renewal reward.',no_available_referral_reward:'No subscription reward is available.'};
  async function shareLink(){
    if(!data?.link)return;
    try { data = await read() as Report; }
    catch { error='Could not refresh your referral link. Please try again.'; return; }
    try { await navigator.clipboard.writeText(data.link); message='Referral link copied.'; }
    catch { const field=document.getElementById('referral-link') as HTMLInputElement|null; field?.focus();field?.select();message='Select and copy your referral link.'; }
  }
  async function read(action='',body?:Record<string,unknown>){
    const response=await fetch(apiPrefix+'/billing/referrals'+(action?'/'+action:'')+'?tenant='+encodeURIComponent(tenant),{credentials:'same-origin',...(body?{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},body:JSON.stringify(body)}:{})});
    const result=await response.json();
    if(!response.ok)throw new Error(errors[result.error]||'Could not update referrals. Please refresh and try again.');
    return result;
  }
  async function action(name:string,body:Record<string,unknown>){
    busy=true;error='';message='';
    try{await read(name,body);data=await read();message=name==='claim'?'Referral accepted. Your discounts are saved.':name==='apply'?'Your discount is applied to the next subscription invoice.':'Referral settings saved.';dispatch('changed');}
    catch(err){error=err instanceof Error?err.message:'Could not update referrals. Please refresh and try again.';}
    finally{busy=false;}
  }
  onMount(async()=>{
    code=referralCodeFromSearch(window.location.search);
    try{data=await read();code ||= data?.signup_code || '';}catch(err){error=err instanceof Error?err.message:'Could not update referrals. Please refresh and try again.';}
  });
</script>
<section id="business-referrals" class="referrals" aria-labelledby="referral-heading">
  <header><h3 id="referral-heading">{$t('Refer a business')}</h3>{#if data}<span>{$t(data.program.enabled?'Open to new referrals':'New referrals paused')}</span>{/if}</header>
  {#if error}<p role="alert">{$t(error)}</p>{/if}{#if message}<p role="status">{$t(message)}</p>{/if}
  {#if data}
    <p>{$t('Both businesses receive {percent}% off one subscription month.',{percent:data.program.percent})}</p>
    {#if data.program.joining_setup_percent===100}<p>{$t('The new business gets its first subscription month discounted and can claim free setup assistance.')}</p>
    {:else}<p>{$t('The new business gets {percent}% off its unpaid assistance fee.',{percent:data.program.joining_setup_percent})}</p>{/if}
    <p class="hint">{$t('You earn your subscription reward and {percent}% off unpaid assistance only after the new business makes its first successful subscription payment.',{percent:data.program.sponsor_setup_percent})}</p>
    <p class="hint">{$t('Already-paid assistance fees are not refunded. Discounts do not stack or apply to AI credit.')}</p>
    <p>{$t('Each link can be accepted once. Copy a fresh link for the next business.')}</p>
    <label for="referral-link">{$t('Your referral link')}</label><input id="referral-link" readonly value={data.link} dir="ltr" on:focus={(event)=>event.currentTarget.select()}/>
    <button type="button" on:click={shareLink} disabled={!data.program.enabled}>{$t('Copy referral link')}</button>
    <p>{$t('Referral code')} <bdi>{data.code}</bdi></p>
    <p>{$t('Referred businesses that made their first payment')} <strong>{data.referred_businesses_paid}</strong></p>
    {#if data.claim}<p>{$t(({pending:'Awaiting first payment',qualified:'First payment confirmed',review:'Payment under review'} as Record<string,string>)[data.claim.status] || 'Under review')}</p><p>{$t('Your accepted offer is saved: {percent}% off your first subscription month and {setup_percent}% off unpaid assistance.',{percent:data.claim.percent,setup_percent:data.claim.joining_setup_percent})}</p>
    {:else if data.program.enabled}<form on:submit|preventDefault={()=>action('claim',{code})}><label for="referral-code">{$t('Have a referral code?')}</label><div><input id="referral-code" bind:value={code} maxlength="35" dir="ltr" required/><button disabled={busy}>{$t('Accept referral')}</button></div></form>{/if}
    {#if data.rewards.length}<ul>{#each data.rewards as reward}<li>{$t(reward.kind==='platform'?'Subscription month':'Unpaid assistance fee')} · {reward.percent}% · {$t(({available:'Available',reserved:'Checkout pending',applied:'Applied to next invoice',used:'Used',review:'Under review'} as Record<string,string>)[reward.status]||'Under review')}</li>{/each}</ul>
      <button disabled={busy||!(configured||data.payments_configured)||data.rewards.some(reward=>reward.kind==='platform'&&['reserved','applied'].includes(reward.status))||!data.rewards.some(reward=>reward.kind==='platform'&&reward.status==='available')} on:click={()=>action('apply',{})}>{$t('Apply reward to next subscription month')}</button>
      <p class="hint">{$t('Welcome and unpaid assistance discounts are applied at checkout. Only one subscription reward can be applied at a time.')}</p>
    {/if}
    {#if isPlatform}<div class="settings"><button disabled={busy} on:click={()=>action('program',{enabled:!data?.program.enabled})}>{$t(data.program.enabled?'Pause new referrals':'Enable new referrals')}</button><p class="hint">{$t('Pausing stops new claims. Accepted offers and earned rewards stay saved.')}</p></div>{/if}
  {/if}
</section>
<style>
  .referrals{border:1px solid var(--v7-line);border-radius:var(--v7-radius-panel);padding:1.5rem;background:var(--v7-surface);color:var(--v7-ink);margin:1.5rem 0}header{display:flex;align-items:center;justify-content:space-between;gap:1rem;flex-wrap:wrap}h3{margin:0}bdi{overflow-wrap:anywhere}header span,.hint{font-size:.9rem;color:var(--v7-muted)}input{width:100%;min-width:0;padding:.75rem;border:1px solid var(--v7-control-line);border-radius:var(--v7-radius-control);background:var(--v7-surface);color:var(--v7-ink);margin:.4rem 0;box-sizing:border-box}form div{display:flex;align-items:center;gap:.6rem}button{padding:.75rem 1rem;border:0;border-radius:var(--v7-radius-control);background:var(--v7-accent);color:white;cursor:pointer}button:hover:not(:disabled){background:var(--v7-accent-hover)}button:disabled{opacity:.55;cursor:default}.settings{border-top:1px solid var(--v7-line);margin-top:1.2rem;padding-top:1.2rem}li{margin:.4rem 0}@media(max-width:550px){form div{flex-wrap:wrap}.referrals{padding:1rem}}
</style>
