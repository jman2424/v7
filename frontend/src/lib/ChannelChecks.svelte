<script lang="ts">
  import {onDestroy} from 'svelte';
  import {scenarios,channelLabels,type Scenario,type TestChannel} from './testScenarios';
  export let tenant:string;
  export let csrf:string;
  export let apiPrefix='';
  export let channels:TestChannel[]=['chat'];
  export let answersHref='';
  type Result={key:string;scenario:Scenario;channel:TestChannel;state:'waiting'|'running'|'done'|'failed';reply:string;ms:number;outcome:string;rating:''|'good'|'fix'};
  let picked:Record<string,boolean>=Object.fromEntries(scenarios.map((row,index)=>[row.id,index<4]));
  let chosen:Record<string,boolean>={[channels[0]]:true};
  let own='';
  let results:Result[]=[];
  // Tests share the workspace's save allowance of 20 requests a minute.
  const most=20;
  let running=false,error='';
  let controller:AbortController|undefined;
  $: questions=[...scenarios.filter(row=>picked[row.id]),...(own.trim()?[{id:'own',label:'Your question',question:own.trim(),expect:'What you would say'}]:[])];
  $: selectedChannels=channels.filter(channel=>channels.length===1||chosen[channel]);
  $: total=questions.length*selectedChannels.length;
  $: finished=results.filter(row=>row.state==='done');
  $: average=finished.length?finished.reduce((sum,row)=>sum+row.ms,0)/finished.length:0;
  $: groups=questionGroups(results);
  onDestroy(()=>controller?.abort());

  function questionGroups(rows:Result[]) {
    return [...new Map(rows.map(row=>[row.scenario.id,row.scenario])).values()].map(scenario=>({scenario,rows:rows.filter(row=>row.scenario.id===scenario.id)}));
  }
  function seconds(ms:number){return (ms/1000).toFixed(1)+'s';}
  async function request(channel:TestChannel,message:string,token:string,signal:AbortSignal,tries=0):Promise<any> {
    const response=await fetch(`${apiPrefix}/admin/api/test-agent?tenant=${encodeURIComponent(tenant)}`,{method:'POST',credentials:'same-origin',signal,
      headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},body:JSON.stringify({message,preview:channel,conversation_token:token||undefined})});
    const data=await response.json().catch(()=>({}));
    if(response.ok)return data;
    // These affect every remaining question, so stop instead of repeating them.
    if(data.error==='tester_daily_limit')throw new Error('stop:You have used today’s 10 free test messages. They reset at midnight UTC.');
    if(response.status===429&&tries<8){
      await new Promise(done=>setTimeout(done,4000));
      if(!signal.aborted)return request(channel,message,token,signal,tries+1);
    }
    if(response.status===429)throw new Error('stop:Too many tests at once. Wait a minute, then run again.');
    if(response.status===401||response.status===403)throw new Error('stop:Your session or access has changed. Reload the page and sign in again.');
    throw new Error('No reply. Try this question again.');
  }
  function update(key:string,values:Partial<Result>){results=results.map(row=>row.key===key?{...row,...values}:row);}
  async function run() {
    if(running||!total||total>most)return;
    const current=new AbortController();controller=current;running=true;error='';
    results=questions.flatMap(scenario=>selectedChannels.map(channel=>({key:scenario.id+':'+channel,scenario,channel,state:'waiting' as const,reply:'',ms:0,outcome:'',rating:'' as const})));
    const queue=[...results];
    async function next() {
      while(queue.length&&!current.signal.aborted){
        const row=queue.shift()!;update(row.key,{state:'running'});
        try {
          // A call opens with the greeting, which uses no AI.
          const token=row.channel==='phone'?(await request('phone','start','',current.signal)).conversation_token:'';
          const started=performance.now();
          const data=await request(row.channel,row.scenario.question,token,current.signal);
          if(current.signal.aborted)return;
          update(row.key,{state:'done',reply:String(data.reply||'No reply was returned.'),ms:performance.now()-started,outcome:typeof data.outcome==='string'?data.outcome:''});
        } catch(failure) {
          if(current.signal.aborted)return;
          const text=failure instanceof Error?failure.message:'';
          if(text.startsWith('stop:')){error=text.slice(5);current.abort();results=results.filter(item=>item.state==='done');return;}
          update(row.key,{state:'failed',reply:'No reply. Try this question again.'});
        }
      }
    }
    // Two at a time keeps a run quick without crowding out real customers.
    await Promise.all([next(),next()]);
    if(controller===current)running=false;
  }
  function stop(){controller?.abort();running=false;results=results.filter(row=>row.state==='done'||row.state==='failed');}
</script>

<section class="checks" aria-label="Quick check">
  <div class="setup">
    {#if channels.length>1}<fieldset><legend>Channels</legend><div class="chips">{#each channels as channel}<label class:on={chosen[channel]}><input type="checkbox" bind:checked={chosen[channel]} disabled={running}/>{channelLabels[channel]}</label>{/each}</div></fieldset>{/if}
    <fieldset><legend>Questions</legend><div class="chips">{#each scenarios as row}<label class:on={picked[row.id]} title={row.question}><input type="checkbox" bind:checked={picked[row.id]} disabled={running}/>{row.label}</label>{/each}</div></fieldset>
    <label class="own">Your own question<input bind:value={own} maxlength="500" placeholder="Something customers often ask" disabled={running}/></label>
    <div class="run">{#if running}<button type="button" on:click={stop}>Stop</button>{:else}<button type="button" class="go" disabled={!total||total>most} on:click={run}>Run {total} {total===1?'test':'tests'}</button>{/if}<span>{total>most?`Choose ${most} or fewer at a time.`:'Uses AI credit. Nothing reaches customers.'}</span></div>
    {#if error}<p class="error" role="alert">{error}</p>{/if}
  </div>
  {#if results.length}
    <p class="summary" role="status"><strong>{finished.length} of {results.length}</strong> answered{#if finished.length}{' · '}<strong>{seconds(average)}</strong> average{/if}{#if results.some(row=>row.rating==='fix')}{' · '}<strong>{results.filter(row=>row.rating==='fix').length}</strong> to fix{/if}</p>
    {#each groups as group (group.scenario.id)}
      <article><header><h4>{group.scenario.question}</h4><small>Look for: {group.scenario.expect}</small></header>
        <div class="answers">{#each group.rows as row (row.key)}<div class="answer" class:fix={row.rating==='fix'} aria-busy={row.state==='running'}>
          <div class="meta"><strong>{channelLabels[row.channel]}</strong>{#if row.state==='done'}<span>{seconds(row.ms)}</span>{#if row.outcome&&row.outcome!=='answer'}<span class="tag">{row.outcome}</span>{/if}{/if}</div>
          <p class:quiet={row.state!=='done'}>{row.state==='waiting'?'Waiting…':row.state==='running'?'Replying…':row.reply}</p>
          {#if row.state==='done'}<div class="rate"><button type="button" aria-pressed={row.rating==='good'} on:click={()=>update(row.key,{rating:row.rating==='good'?'':'good'})}>Good</button><button type="button" aria-pressed={row.rating==='fix'} on:click={()=>update(row.key,{rating:row.rating==='fix'?'':'fix'})}>Needs fixing</button>{#if row.rating==='fix'&&answersHref}<a href={answersHref}>Add the right answer</a>{/if}</div>{/if}
        </div>{/each}</div>
      </article>
    {/each}
  {/if}
</section>

<style>
  .checks{display:grid;gap:20px;padding:24px}.setup{display:grid;gap:18px}fieldset{border:0;padding:0;margin:0;min-width:0}legend,.own{font-size:var(--v7-text-sm);font-weight:600;color:var(--v7-ink)}legend{margin-bottom:8px}
  .chips{display:flex;flex-wrap:wrap;gap:8px}.chips label{display:inline-flex;align-items:center;gap:8px;min-height:44px;padding:6px 14px;border:1px solid var(--v7-control-line);border-radius:999px;font-size:var(--v7-text-sm);cursor:pointer;background:var(--v7-surface);color:var(--v7-ink)}.chips label.on{background:var(--v7-mint-soft);border-color:var(--v7-accent);color:var(--v7-on-mint);font-weight:600}.chips input{accent-color:var(--v7-accent);width:16px;height:16px}.chips label:focus-within{outline:3px solid var(--v7-focus);outline-offset:2px}
  .own{display:grid;gap:8px;max-width:520px}.own input{min-height:44px;padding:10px 12px;border:1px solid var(--v7-control-line);border-radius:var(--v7-radius-control);background:var(--v7-surface);color:var(--v7-ink);font:inherit;font-weight:400;min-width:0}
  button{min-height:44px;padding:10px 16px;border:1px solid var(--v7-control-line);border-radius:var(--v7-radius-control);background:var(--v7-surface);color:var(--v7-ink);font:inherit;font-size:var(--v7-text-sm);font-weight:600;cursor:pointer}button:disabled{opacity:.55;cursor:not-allowed}.go{background:var(--v7-accent);border-color:var(--v7-accent);color:#fff}.go:hover:not(:disabled){background:var(--v7-accent-hover)}button:focus-visible,input:focus-visible,a:focus-visible{outline:3px solid var(--v7-focus);outline-offset:3px}
  .run{display:flex;align-items:center;flex-wrap:wrap;gap:14px}.run span,small,.quiet{color:var(--v7-muted);font-size:var(--v7-text-sm)}.summary{margin:0;padding-top:18px;border-top:1px solid var(--v7-line);font-size:var(--v7-text-sm)}
  article{display:grid;gap:12px;padding-bottom:20px;border-bottom:1px solid var(--v7-line)}article:last-child{border:0;padding-bottom:0}h4{margin:0 0 4px;font-size:var(--v7-text-md);font-weight:600}.answers{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,240px),1fr));gap:16px}
  .answer{display:grid;gap:8px;align-content:start;padding:16px;border-radius:var(--v7-radius-control);background:var(--v7-canvas);min-width:0}.answer.fix{background:var(--v7-warning-soft)}.answer p{margin:0;white-space:pre-wrap;overflow-wrap:anywhere;line-height:1.6;font-size:var(--v7-text-sm);max-width:70ch}.meta{display:flex;flex-wrap:wrap;gap:8px;align-items:center;font-size:var(--v7-text-xs)}.meta span{color:var(--v7-muted);font-variant-numeric:tabular-nums}.meta .tag{padding:2px 8px;border-radius:999px;background:var(--v7-surface);color:var(--v7-ink-soft)}
  .rate{display:flex;flex-wrap:wrap;gap:8px;align-items:center}.rate button{font-size:var(--v7-text-xs);padding:6px 12px}.rate button[aria-pressed=true]{background:var(--v7-accent);border-color:var(--v7-accent);color:#fff}.rate a{color:var(--v7-link);font-size:var(--v7-text-sm);font-weight:600}.error{margin:0;color:var(--v7-danger);font-size:var(--v7-text-sm)}
  @media(max-width:600px){.checks{padding:18px}}
</style>
