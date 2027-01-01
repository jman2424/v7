<script lang="ts">
  import {referralCodeFromSearch} from './referral-link';
  import { t } from './i18n';
  import { onMount, onDestroy, createEventDispatcher } from 'svelte';
  export let csrf = '';
  export let apiPrefix = '';
  const dispatch = createEventDispatcher<{login: {tenant:string;email:string}}>();
  type RequestState = {status:string;email:string;tenant:string};
  let enabled = false, loaded = false, busy = false, sender = '';
  let error = '', email = '', password = '', tenant = '', businessName = '', code = '';
  let kind = 'owner';
  let website = '', description = '', acceptedTerms = false;
  let planInterest = '';
  let applicationPolicy:{intake_enabled:boolean;guidance:string;policy_version:string} ={intake_enabled:false, guidance:'', policy_version:''};
  let state:RequestState|null = null;
  let alive = true;
  const requests = new Set<AbortController>();
  async function requestJson(path: string, options: RequestInit = {}) {
    const controller = new AbortController();
    requests.add(controller);
    const deadline = setTimeout(() => controller.abort(), 20000);
    try {
      const response = await fetch(apiPrefix + path, {...options, credentials:'same-origin', signal:controller.signal});
      const data = await response.json();
      if (controller.signal.aborted) throw new Error('Request timed out. Check request status before trying again.');
      return {response, data};
    } catch (failure) {
      if (controller.signal.aborted) throw new Error('Request timed out. Check request status before trying again.');
      throw failure;
    } finally { clearTimeout(deadline); requests.delete(controller); }
  }
  onDestroy(() => { alive = false; for (const controller of requests) controller.abort(); });
  async function refresh() {
    if(busy)return;
    busy=true;error='';
    try {
      const {response, data}=await requestJson('/auth/registration');
      if(!response.ok)throw new Error();
      if(!alive)return;
      enabled=data.enabled; sender=typeof data.sender==='string'?data.sender:''; state=data.request; loaded=true;
      if(data.application_policy)applicationPolicy=data.application_policy;
    } catch {if(alive)error='Signup status could not be loaded. Try again.';}
    finally {if(alive)busy=false;}
  }
  onMount(() => {
    const plan = new URLSearchParams(window.location.search).get('plan');
    planInterest = plan === 'starter' ? 'Starter' : plan === 'business' ? 'Business' : plan === 'scale' ? 'Scale' : '';
    void refresh();
  });
  async function submit() {
    if(busy)return;
    busy=true;error='';
    try {
      let sessionResult=await requestJson('/auth/session');
      if(sessionResult.response.status===401)sessionResult=await requestJson('/auth/session');
      if(!alive)return;
      if(!sessionResult.response.ok)throw new Error('Reload the page to start a secure signup session.');
      csrf=sessionResult.data.csrf_token;
      if(typeof csrf!=='string'||!csrf)throw new Error('Reload the page to start a secure signup session.');
      const verifying=state?.status==='verification';
      const {response,data}=await requestJson(verifying?'/auth/register/confirm':'/auth/register',{
        method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},
        body:JSON.stringify(verifying?{code}:{email,password,tenant:kind==='join'?tenant:'',business_name:businessName,kind,
          referral_code:kind==='owner'?referralCodeFromSearch(window.location.search):'',
          website,description,accepted_terms:acceptedTerms,policy_version:applicationPolicy.policy_version})});
      if(!alive)return;
      if(!response.ok)throw new Error(data.error || 'The request could not be completed.');
      state=data.request;password='';code='';
    } catch(failure) {if(alive)error=failure instanceof Error?failure.message:'Could not connect. Try again.';}
    finally {if(alive)busy=false;}
  }
</script>

<section class="registration" aria-labelledby="signup-title">
  <h1 id="signup-title">Create your V7 account</h1>
  <ol>
    <li>Apply with your business details. No payment is taken now.</li>
    <li>Verify the email code we send you.</li>
    <li>Sign in with your password and set up an authenticator app.</li>
    <li>Wait for approval. Eligible businesses can be approved automatically when auto-screening is enabled; others wait for a personal review.</li>
    <li>If approved, choose a plan in your workspace. Each plan includes monthly AI credit, and extra credit can be bought. Eligible new businesses get a 14-day trial with £1 of trial credit.</li>
  </ol>
  {#if error}<p role="alert" class="error">{error}</p>{#if loaded}<button disabled={busy} type="button" on:click={refresh}>Check request status</button>{/if}{/if}
  {#if !loaded}<p>Checking signup availability…</p><button disabled={busy} on:click={refresh}>Retry</button>
  {:else if state?.status==='approved'}
    <h2>Account ready</h2><p>Sign in with your password and set up your authenticator. Eligible businesses can be approved automatically when auto-screening is enabled; others wait for a personal review before payment. You can track the application in your workspace.</p>
    <button on:click={()=>dispatch('login',{tenant:state!.tenant,email:state!.email})}>Go to sign in</button>
  {:else if state?.status==='pending'}
    <h2>Waiting for the business owner</h2><p>Your email is verified. The owner of <strong>{state.tenant}</strong> must approve your staff-access request. You have no access to their data yet.</p><button disabled={busy} on:click={refresh}>Refresh request status</button>
  {:else if state?.status==='rejected'}
    <p>The business owner declined this request. Contact them if you think this is a mistake.</p>
  {:else if state?.status==='creating'}
    <p>Your workspace is being created. Refresh shortly, or contact the operator if this continues.</p><button disabled={busy} on:click={refresh}>Refresh status</button>
  {:else if !enabled && state?.status!=='verification'}
    <p>Account creation is not available yet. The platform operator must configure a verified sender email first. Existing accounts can still sign in.</p>
  {:else}
    <form aria-busy={busy} on:submit|preventDefault={submit}>
      {#if state?.status==='verification'}
        <p>Enter the verification code for <strong>{state.email}</strong>{sender ? ` from ${sender}` : ''}. It expires after 10 minutes. If it has not arrived, check spam or start again after one minute. Verification does not grant access to an existing business.</p>
        <label>Email verification code<input disabled={busy} bind:value={code} inputmode="numeric" pattern={'[0-9]{6}'} maxlength="6" autocomplete="one-time-code" required/></label>
        <button disabled={busy} type="submit">{busy?'Verifying…':'Verify email'}</button>
        <button disabled={busy} type="button" on:click={()=>{state=null;code='';}}>{$t("Start again")}</button>
      {:else}
        {#if state}<p>Your previous request could not be completed or has expired. Start a new request.</p>{/if}
        <p>See our <a href="/privacy">privacy notice</a> for how we use signup and application information. If you need help using this form, email <a href="mailto:support@vertex-seven.com">support@vertex-seven.com</a>.</p>
        <label>I want to<select disabled={busy} bind:value={kind}><option value="owner">Create my business workspace</option><option value="join">Request to join an existing business</option></select></label>
        {#if kind==='owner'&&!applicationPolicy.intake_enabled}
          <p role="status">New business applications are paused. Existing customers can sign in and staff can still request to join an existing business.</p>
          <p>If your business has already been approved and you need help with your service, email <a href="mailto:support@vertex-seven.com">support@vertex-seven.com</a>.</p>
        {:else}
          <label>{$t("Email")}<input disabled={busy} type="email" maxlength="254" autocomplete="email" bind:value={email} required/></label>
          {#if sender}<p>Verification codes are sent from <strong>{sender}</strong>.</p>{/if}
          <label>{$t("Password")}<input disabled={busy} type="password" minlength="12" maxlength="256" autocomplete="new-password" bind:value={password} required/><small>At least 12 characters. An authenticator is also required at sign-in.</small></label>
          {#if kind==='join'}<label>Company key from your business owner<input disabled={busy} bind:value={tenant} maxlength="64" pattern={'[A-Za-z0-9][A-Za-z0-9_\\-]{0,63}'} required/></label>{/if}
          {#if kind==='owner'}
            <p>{applicationPolicy.guidance}</p>
            <label>Business name<input disabled={busy} bind:value={businessName} maxlength="120" required/></label>
            <label>Business website (optional)<input disabled={busy} type="url" placeholder="https://example.com" bind:value={website} maxlength="2048"/></label>
            <label>What does your business do? {website?'(optional)':''}<textarea disabled={busy} bind:value={description} maxlength="2000" required={!website} rows="3"></textarea></label>
            <label><span><input disabled={busy} type="checkbox" bind:checked={acceptedTerms} required/> I agree to the <a href="/acceptable-use" target="_blank" rel="noopener noreferrer">Acceptable Use Policy</a> and <a href="/terms" target="_blank" rel="noopener noreferrer">terms</a>.</span></label>
            {#if planInterest}<p>You came from the <strong>{planInterest}</strong> plan. Applying does not buy or commit you to it.</p>{/if}
            <p>No payment now. After approval, choose a plan in your workspace. Each plan includes monthly AI credit, and extra credit can be bought. Eligible new businesses get a 14-day trial with £1 of trial credit.</p>
          {:else}<p>Your verified request goes to this business’s owner. Approval grants staff access only, with no billing permissions by default.</p>{/if}
          <button disabled={busy} type="submit">{busy?'Sending…':kind==='owner'?'Apply and verify email':'Send verification code'}</button>
        {/if}
      {/if}
    </form>
  {/if}
</section>

<style>
  .registration{display:grid;gap:var(--v7-space-4);width:100%;max-width:none;padding:0;border:0;background:transparent}
  h1{margin:0;color:var(--v7-ink);font-size:var(--v7-text-2xl);font-weight:600;line-height:1.15;letter-spacing:-.03em}
  h2{margin:0;font-size:var(--v7-text-lg);font-weight:600}
  p{margin:0;font-size:var(--v7-text-sm);line-height:1.6;color:var(--v7-muted)}
  form{display:grid;gap:var(--v7-space-4)}
  label{display:grid;gap:var(--v7-space-2);font-size:var(--v7-text-sm);font-weight:600;color:var(--v7-ink)}
  label>span{display:flex;flex-wrap:wrap;align-items:flex-start;gap:6px 10px;font-weight:400;line-height:1.5}
  label a{color:var(--v7-link);text-decoration-color:var(--v7-mint);text-decoration-thickness:2px}
  input:not([type=checkbox]),select,textarea{box-sizing:border-box;width:100%;max-width:100%;min-height:48px;padding:12px 14px;border:1px solid var(--v7-control-line);border-radius:var(--v7-radius-control);background:var(--v7-surface);color:var(--v7-ink);font:inherit;font-size:var(--v7-text-md);font-weight:400;transition:border-color .15s}
  textarea{line-height:1.5;resize:vertical}
  input[type=checkbox]{width:18px;height:18px;margin:2px 0 0;accent-color:var(--v7-accent)}
  input:not([type=checkbox]):hover,select:hover,textarea:hover{border-color:var(--v7-accent)}
  input:focus,select:focus,textarea:focus{border-color:var(--v7-accent);outline:3px solid var(--v7-mint);outline-offset:0}
  small{font-weight:400;line-height:1.5;color:var(--v7-muted)}
  ol{margin:0;padding-left:1.2rem;display:grid;gap:6px;font-size:var(--v7-text-sm);line-height:1.6;color:var(--v7-muted)}
  button{min-height:48px;padding:0 16px;border:1px solid var(--v7-accent);border-radius:var(--v7-radius-control);background:var(--v7-accent);color:#fff;font:inherit;font-size:var(--v7-text-md);font-weight:600;cursor:pointer;transition:background-color .15s,transform .15s var(--v7-ease-out)}
  button:hover{background:var(--v7-accent-hover)}button:active{transform:translateY(1px)}
  button[type=button]{border-color:var(--v7-control-line);background:var(--v7-surface);color:var(--v7-ink)}
  button[type=button]:hover{background:var(--v7-soft)}
  button:disabled{opacity:.6;cursor:default}
  [role=status]{padding:12px 14px;border:1px solid var(--v7-mint-line);border-radius:var(--v7-radius-control);background:var(--v7-mint-soft);color:var(--v7-on-mint)}
  .error{padding:12px 14px;border:1px solid var(--v7-danger-line);border-radius:var(--v7-radius-control);background:var(--v7-danger-soft);color:var(--v7-danger)}
  :focus-visible{outline:3px solid var(--v7-focus);outline-offset:2px}
</style>
