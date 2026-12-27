<script lang="ts">
  import {onMount} from 'svelte';
  import {base} from './consoleBase';
  import ChannelIcon from './ChannelIcon.svelte';
  import {TAKEOVER_HASH,followCall,sharedMicrophone,loadedForVoice,phoneCallState,refusalText,voiceErrorText,type ActiveCalls} from './phoneTakeover';
  export let tenant:string;
  export let csrf='';
  let progress='', working=false, muted=false;
  let device:import('@twilio/voice-sdk').Device|undefined;
  let voice:import('@twilio/voice-sdk').Call|undefined;
  let watch:ReturnType<typeof setTimeout>;
  let microphone:MediaStream|undefined;
  function release(){
    clearTimeout(watch);
    const active=device;
    device=undefined;voice=undefined;muted=false;working=false;
    active?.destroy();
    microphone?.getTracks().forEach(track=>track.stop());microphone=undefined;
  }
  class Refused extends Error {}
  /** Opening the choices reloads Home once when this page was reached without microphone access. */
  function choose(){
    if(!asked&&data?.takeover.modes?.includes('browser')&&location.hash!==TAKEOVER_HASH
      &&!loadedForVoice(performance.getEntriesByType('navigation')[0]?.name||'',base)){
      history.replaceState(history.state,'',TAKEOVER_HASH);location.reload();return;
    }
    asked=!asked;progress='';
  }
  async function api(ref:string,body?:Record<string,string>){
    const url=apiPrefix+'/admin/api/phone-calls/'+ref+(body?'/takeover':'/status')+'?tenant='+encodeURIComponent(tenant);
    const result=await fetch(url,{credentials:'same-origin',cache:'no-store',
      signal:AbortSignal.any([lifetime.signal,AbortSignal.timeout(12000)]),
      ...(body?{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},body:JSON.stringify(body)}:{})});
    if(result.status===409)throw new Refused(refusalText((await result.json().catch(()=>({}))).reason));
    if(!result.ok)throw Error();
    return result.json();
  }
  async function transfer(ref:string|null,mode:string){
    if(working||!ref)return;
    working=true;progress='Checking the selected call…';
    let requested=false;
    try{
      let ticket='';
      if(mode==='browser'){
        progress='Allow microphone access to answer here.';
        const mic=await navigator.mediaDevices.getUserMedia({audio:true}).catch(()=>{throw new Refused('Microphone access is blocked. Allow it for this site in your browser, then try again. Nothing was changed.');});
        if(lifetime.signal.aborted){mic.getTracks().forEach(track=>track.stop());return;}
        microphone=mic;
        const {Device}=await import('@twilio/voice-sdk');
        const setup=await api(ref,{mode:'prepare'});
        if(lifetime.signal.aborted)return;
        ticket=setup.ticket;
        const receiver=new Device(setup.token,{closeProtection:true,
          getUserMedia:sharedMicrophone(mic,constraints=>navigator.mediaDevices.getUserMedia(constraints))} as import('@twilio/voice-sdk').Device.Options);
        device=receiver;
        // The call is answered as it arrives, so it needs no ringtone.
        receiver.audio?.incoming(false);
        receiver.on('incoming',call=>{
          if(!requested||receiver!==device||voice){call.reject();return;}
          voice=call;
          followCall(call,{
            connected:()=>{clearTimeout(watch);progress='Connected in this browser. Stay on Home.';},
            reconnecting:()=>{progress='The connection dropped. Reconnecting…';},
            ended:text=>{if(receiver===device){progress=text;release();}},
          });
          call.accept();
        });
        receiver.on('error',failure=>{if(receiver===device&&!voice){progress=requested?'The browser lost its connection to Twilio. Check the call before trying again.':voiceErrorText(failure?.code);release();}});
        watch=setTimeout(()=>{if(receiver===device){progress='Browser registration timed out.';release();}},15000);
        await receiver.register();
        if(receiver!==device)return;
        clearTimeout(watch);
      }
      if(lifetime.signal.aborted)return;
      requested=true;progress='Requesting transfer…';
      const result=await api(ref,{mode,ticket});
      if(!working||voice)return;
      progress=result.state==='requested'?'Transfer requested. Waiting for an answer…':'Waiting for provider confirmation…';
      if(mode==='browser'){
        watch=setTimeout(()=>{if(!voice){progress='Browser connection unconfirmed.';release();}},36000);
        return;
      }
      async function check(attempt:number){
        if(lifetime.signal.aborted)return;
        try{
          const {state}=await api(result.operation);
          if(state==='answered'||state==='ended'||state==='missed'){
            progress=state==='answered'?'Twilio reports the team line answered.':state==='ended'?'Transfer ended.':'Team line unanswered. The caller can leave a message if still connected.';
            release();return;
          }
          if(state==='ringing')progress='Ringing the configured team number…';
        }catch{/* Repeat status reads only. */}
        if(attempt<14)watch=setTimeout(()=>void check(attempt+1),2000);
        else{progress='Transfer outcome unconfirmed. Check the call before taking further action.';release();}
      }
      void check(0);
    }catch(failure){
      if(voice)return;
      progress=failure instanceof Refused?failure.message:requested?'Transfer unconfirmed. Check the call before trying again.':'Could not connect this browser to Twilio. Nothing was changed.';
      release();
    }
  }
  export let apiPrefix='';
  export let messagesHref:string;
  export let phoneHref='';
  let data:ActiveCalls|undefined, failed=false, busy=false, asked=false;
  let timer:ReturnType<typeof setTimeout>;
  const lifetime=new AbortController();
  $: view=phoneCallState(data,failed);
  $: call=data?.calls.find(item=>item.ref);

  async function load(){
    if(busy)return;
    clearTimeout(timer);
    if(!document.hidden){
      busy=true;
      try{
        const response=await fetch(`${apiPrefix}/admin/api/phone-calls/active?tenant=${encodeURIComponent(tenant)}`,
          {credentials:'same-origin',cache:'no-store',signal:AbortSignal.any([lifetime.signal,AbortSignal.timeout(20000)])});
        if(!response.ok)throw Error();
        data=await response.json();failed=false;
      }catch{if(!lifetime.signal.aborted){failed=true;data=undefined;}}
      finally{busy=false;}
    }
    if(!lifetime.signal.aborted)timer=setTimeout(load,20000);
  }
  onMount(()=>{
    if(location.hash===TAKEOVER_HASH){asked=true;history.replaceState(history.state,'',location.pathname+location.search);}
    const wake=()=>{if(!document.hidden)void load();};
    document.addEventListener('visibilitychange',wake);void load();
    return ()=>{lifetime.abort();release();clearTimeout(timer);document.removeEventListener('visibilitychange',wake);};
  });
</script>

<section class="phone-calls" class:live={view.live} aria-labelledby="phone-calls-title">
  <span class="mark"><ChannelIcon channel="phone"/></span>
  <div class="copy">
    <h3 id="phone-calls-title">{view.title}</h3>
    <p id="phone-calls-detail">{view.detail}</p>
    <p class="asked" role="status">{progress||(asked&&!data?.takeover.available?view.refusal:'')}</p>
    {#if asked&&data?.takeover.available&&!working}
      {#each data.calls as item (item.ref)}
        {#if item.ref&&!item.with_team}
          <div class="choices">
            <a href={messagesHref+'#thread-'+item.ref}>Call at {new Date(item.started_utc).toLocaleTimeString()} · {item.ref.slice(-5)}</a>
            {#if data.takeover.modes?.includes('number')}
              <button type="button" on:click={()=>transfer(item.ref,'number')}>Ring team number</button>
            {/if}
            {#if data.takeover.modes?.includes('browser')}
              <button type="button" on:click={()=>transfer(item.ref,'browser')}>Answer in browser</button>
            {:else}<p>Browser answering needs a Twilio Voice API key.</p>{/if}
          </div>
        {/if}
      {/each}
      <p>Transferring stops the AI. Stay on Home for browser calls. Provider charges may apply.</p>
    {/if}
  </div>
  <div class="actions">
    {#if failed}<button type="button" class="plain" disabled={busy} on:click={load}>{busy?'Checking…':'Check again'}</button>
    {:else if call}<a class="plain" target={voice?'_blank':undefined} href={messagesHref+'#thread-'+call.ref}>Open the call</a>
    {:else if data?.phone==='off'&&phoneHref}<a class="plain" href={phoneHref}>Phone settings</a>{/if}
    {#if voice}
      <button type="button" on:click={()=>{muted=!muted;voice?.mute(muted);}}>{muted?'Unmute':'Mute'}</button>
      <button type="button" on:click={()=>voice?.disconnect()}>End call</button>
    {:else if data?.takeover.available&&data.calls.some(c=>c.ref&&!c.with_team)}
      <button type="button" disabled={working} aria-expanded={asked} on:click={choose}>{asked?'Close options':'Take over phone call'}</button>
    {:else}
      <button type="button" class="take" aria-disabled="true" aria-describedby="phone-calls-detail" on:click={()=>{asked=true;}}>Take over phone call</button>
    {/if}
  </div>
</section>

<style>
  .phone-calls{display:grid;grid-template-columns:auto minmax(0,1fr) auto;align-items:center;gap:12px 16px;margin-block-end:24px;padding-block:16px;padding-inline:24px;border:1px solid var(--v7-line);border-radius:var(--v7-radius-panel);background:var(--v7-surface)}
  .mark{display:grid;place-items:center;width:36px;height:36px;border:1px solid var(--v7-line);border-radius:var(--v7-radius-control);background:var(--v7-canvas);color:var(--v7-muted)}
  .live{border-color:var(--v7-mint-line)}
  .live .mark{border-color:var(--v7-mint-line);background:var(--v7-mint);color:var(--v7-brand-deep)}
  .copy{display:grid;gap:4px;min-width:0}
  h3,p{margin:0}
  h3{font-family:var(--v7-font-body);font-size:var(--v7-text-sm);font-weight:650;letter-spacing:0;color:var(--v7-ink)}
  p{max-width:68ch;font-size:var(--v7-text-xs);line-height:1.55;color:var(--v7-muted)}
  .asked{color:var(--v7-ink);font-weight:600}.asked:empty{display:none}
  .choices{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
  .actions{display:flex;flex-wrap:wrap;gap:8px;justify-content:flex-end}
  button,a{display:inline-flex;align-items:center;justify-content:center;min-height:44px;padding-block:8px;padding-inline:14px;border:1px solid var(--v7-control-line);border-radius:var(--v7-radius-control);background:var(--v7-surface);color:var(--v7-ink);font:inherit;font-size:var(--v7-text-sm);font-weight:600;text-decoration:none;cursor:pointer}
  .plain:hover:not(:disabled){background:var(--v7-soft);border-color:var(--v7-accent)}
  .take{border-color:var(--v7-line);background:var(--v7-canvas);color:var(--v7-muted);cursor:not-allowed}
  button:disabled{opacity:.6}
  :is(a,button):focus-visible{outline:3px solid var(--v7-focus);outline-offset:2px}
  @media(max-width:720px){.phone-calls{grid-template-columns:auto minmax(0,1fr);padding-inline:18px}.actions{grid-column:1/-1}.actions>*{flex:1 1 150px}}
</style>
