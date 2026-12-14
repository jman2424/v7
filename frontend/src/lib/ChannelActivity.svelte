<script lang="ts">
  import {onMount} from 'svelte';
  export let tenant:string;
  export let apiPrefix:string;
  export let channel:string;
  export let phoneHref:string;
  type Step={stamp:number;stage:string;reason:string;elapsed:number|null};
  type Trace={trace:string;account:string;channel:string;steps:Step[]};
  let open=channel==='phone', day='',status='',busy=false,error=false;
  let traces:Trace[]=[];
  let configured:Record<string,boolean>={};
  const provider:Record<string,string>={email:'https://resend.com/emails',phone:'https://console.twilio.com/',whatsapp:'https://developers.facebook.com/apps/'};
  const labels:Record<string,string>={sample_test:'Sample test reached V7',accepted:'Provider accepted',public_answer:'Approved public answer',
    completed:'Answer ready',playback_requested:'Playback requested',needs_review:'Held for review',script_requested:'Widget script requested',
    response_returned:'Web response prepared',handoff:'Team help needed',duplicate:'Duplicate skipped',uncertain:'Send outcome unknown'};
  const label=(s:string)=>labels[s]||s.replaceAll('_',' ');
  function summary(t:Trace){
    const outcomes=t.steps.filter(s=>!['duplicate','sent'].includes(s.stage));
    return label((outcomes.at(-1)||t.steps.at(-1))?.stage||'');
  }
  function advice(t:Trace){
    const has=(stage:string)=>t.steps.some(s=>s.stage===stage);
    if(has('team_complete')||has('team_reject'))return 'Team decision recorded.';
    if(has('bounced')||has('failed'))return 'Check the failure in provider diagnostics or channel settings.';
    if(has('team_connected')||has('backup_connected'))return 'The provider reports a connected transfer.';
    if(has('read')||has('delivered'))return 'Delivery confirmed by the provider.';
    if(has('receipt_bounced')||has('receipt_failed'))return 'The acknowledgement failed. Review the enquiry.';
    if(has('needs_review')&&!has('team_approve'))return 'Open Approvals & follow-ups to review this request.';
    if(has('empty_speech'))return 'No speech was recognized. Check the call logs.';
    if(has('blocked'))return 'Check the reason below against channel settings.';
    if(has('accepted')||has('uncertain'))return 'Delivery unknown. Check the provider before resending.';
    if(has('sample_test'))return 'Test only. A real message still needs verification.';
    if(has('handoff'))return 'Follow up with the customer.';
    if(has('rejected'))return 'Skipped. Check the reason before following up.';
    if(has('attempt_failed'))return 'Check the provider and look for a retry.';
    if(t.channel==='phone')return has('playback_requested')?'Check call logs for playback errors.':'No playback request recorded here. Check Phone Activity.';
    if(t.channel==='web')return 'Check the installed widget on the approved site. Browser display is unconfirmed.';
    return 'Refresh to check for progress.';
  }
  let controller:AbortController;
  async function load(){
    controller?.abort();
    const current=controller=new AbortController();
    busy=true;error=false;traces=[];
    try{
      const params=new URLSearchParams({tenant,channel,day,status,view:'activity'});
      const res=await fetch(apiPrefix+'/admin/api/business-operations?'+params,{credentials:'same-origin',signal:current.signal});
      if(!res.ok)throw Error();
      const result=await res.json();
      if(current===controller){traces=result.traces;configured=result.configured;}
    }catch{if(current===controller)error=true;}
    finally{if(current===controller)busy=false;}
  }
  onMount(()=>{if(open)void load();return ()=>controller?.abort();});
</script>

<section>
  <button aria-expanded={open} on:click={()=>{open=!open;if(open)void load();}}>Channel activity {open?'−':'+'}</button>
  {#if open}
    <p>{tenant} · {channel||'All channels'} · Latest 100 matches within 14 days. Use the Channel filter above.</p>
    {#if channel in configured}<p>{channel==='whatsapp'?'Meta':channel} · {configured[channel]?'Configured':'Setup incomplete'} · Local settings only</p>{/if}
    <p>A test or incoming event does not prove reply delivery.</p>
    <form on:submit|preventDefault={load}>
      <label>Status reached<select bind:value={status}><option value="">Any</option>
        {#each ['received','sample_test','blocked','duplicate','queued','drafted','needs_review','handoff','approved','playback_requested','accepted','delivered','bounced','uncertain','attempt_failed','failed'] as value}
          <option {value}>{label(value)}</option>
        {/each}
      </select></label>
      <label>Day (UTC)<input type="date" bind:value={day}/></label>
      <button>Refresh</button>
    </form>
    {#if channel==='phone' && phoneHref}<a href={phoneHref}>Open Phone Activity</a>{/if}
    {#if busy}<p role="status">Loading activity…</p>
    {:else if error}<p role="alert">Activity unavailable. Refresh to retry.</p>
    {:else}
      {#each traces as t}
        <details>
          <summary>{t.channel} · {new Date(t.steps[0].stamp*1000).toLocaleString()} · {summary(t)}</summary>
          <p>{advice(t)} {t.channel==='phone'?'Whether the caller heard the answer is unknown.':''}</p>
          <small>Trace {t.trace} · Account {t.account.slice(0,10)||'unknown'}</small>
          <ol>{#each t.steps as step}
            <li>{new Date(step.stamp*1000).toISOString().slice(11,23)} UTC · {label(step.stage)}
              {step.elapsed===null?'':' · '+step.elapsed+' ms'} {step.reason}</li>
          {/each}</ol>
          {#if provider[t.channel]}<a href={provider[t.channel]} target="_blank" rel="noreferrer">Provider diagnostics ↗</a>{/if}
        </details>
      {:else}<p>No matching events recorded by V7. If you expected a message, check provider logs. The cause is unknown.</p>{/each}
    {/if}
  {/if}
</section>
<style>
  section{margin:1rem 0;overflow-wrap:anywhere}
  form{display:flex;flex-wrap:wrap;align-items:end;gap:.6rem;margin-bottom:.8rem}
  label{display:grid;gap:.25rem;max-width:100%}
  details{padding:.85rem 0;border-bottom:1px solid #71887955}
  summary{cursor:pointer;font-weight:600}
  p,li{font-size:.9rem;line-height:1.55}
  ol{padding-left:1.4rem}
</style>
