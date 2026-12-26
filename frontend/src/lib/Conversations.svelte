<script lang="ts">
  import {recordAnchor} from './workspaceSearch';
  import { t } from './i18n';
  import ChannelIcon from './ChannelIcon.svelte';
  import {channelName,mergeThreads,messageEvidence,shortTime,speakerName,threadPreview,threadStatus,threadTitle,transcriptGap,type InboxDetail,type InboxThread} from './conversationInbox';
  import { onMount, onDestroy, tick } from 'svelte';
  import LiveReply from './LiveReply.svelte';
  import {duration,stateLabel,takeoverClient,withLive,type LiveMessage,type Overview,type ShownMessage} from './takeover';

  export let tenant: string;
  import ChannelActivity from './ChannelActivity.svelte';
  export let activityAllowed = false;
  export let phoneHref = '';
  export let reviewHref = '';
  export let apiPrefix = '';
  export let csrf = '';
  type View = 'messages' | 'leads' | 'questions';
  export let initialView:View='messages';
  export let showViewSwitcher=true;
  type OpenThread = InboxDetail & {summary?:InboxThread};
  let query='',channel='',attention=false,selectedThread='',threadOpen=false;
  let threads:InboxThread[]=[], nextOffset:number|null=null, readable:string[]=['web','whatsapp'];
  let currentThread:OpenThread|undefined, threadBusy=false, threadError='', threadRequest:AbortController|undefined;
  let list:HTMLElement|undefined, threadHeading:HTMLElement|undefined;
  type Lead = { lead_id: string; name?: string; phone?: string; status?: string; updated_utc: string };
  type Question = { question: string; count: number };
  const views: { key: View; title: string }[] = [
    { key: 'messages', title: 'Messages' }, { key: 'leads', title: 'Leads' },
    { key: 'questions', title: 'Common questions' }
  ];
  let view: View = initialView;
  let minutes = initialView==='messages'?0:1440;
  let leads: Lead[] = [];
  let questions: Question[] = [];
  let busy = false;
  let error = '';
  let mounted = false;
  let controller: AbortController | undefined;
  let debounce:ReturnType<typeof setTimeout>;
  function schedule(company:string,selected:View,period:number,text:string,filter:string,_attention:boolean){
    clearTimeout(debounce);controller?.abort();controller=undefined;
    nextOffset=null;error='';threads=[];closeThread();busy=true;
    debounce=setTimeout(()=>refresh(company,selected,period,0,text,filter),text?220:0);
  }
  $: if(mounted)schedule(tenant,view,minutes,query,channel,attention);

  // Staff takeover. The overview says who has each chat; only an open chat is followed live.
  let overview:Overview|undefined, live:LiveMessage[]=[], shown:ShownMessage[]=[], liveKey='', allBusy=false, allProblem='';
  let overviewTimer:ReturnType<typeof setTimeout>, ticks=0, disposed=false;
  $: liveReference=currentThread&&['web','whatsapp'].includes(currentThread.channel)?currentThread.ref:'';
  $: if(liveKey!==tenant+liveReference){liveKey=tenant+liveReference;live=[];}
  // Search narrows the list, but a person replying still needs the whole live exchange.
  $: shown=currentThread?withLive(currentThread.messages,live):[];
  let bubbles:HTMLElement|undefined, lastSeen='', followed='', unseen=false;
  $: followLive(liveKey,live.at(-1)?.key,threadOpen);
  function atLatest(node:HTMLElement){
    return node.scrollHeight-node.scrollTop-node.clientHeight<40;
  }
  function jumpToLatest(){
    if(bubbles)bubbles.scrollTop=bubbles.scrollHeight;
    unseen=false;
  }
  async function followLive(key:string,last:string|undefined,open:boolean){
    const changed=key!==followed;
    if(changed){followed=key;lastSeen='';unseen=false;}
    if(!last||!bubbles||(!bubbles.clientHeight&&!open)||lastSeen===last)return;
    const first=!lastSeen;
    const pin=first ? !query&&!linkedMessage() : atLatest(bubbles);
    lastSeen=last;
    await tick();
    if(disposed||key!==liveKey||last!==lastSeen||!bubbles)return;
    if(pin)jumpToLatest();
    else unseen=!atLatest(bubbles);
  }
  async function loadOverview(){
    clearTimeout(overviewTimer);
    const company=tenant;
    if(view==='messages'&&!document.hidden){
      try{const data=await takeoverClient(apiPrefix,company,csrf)<Overview>('');if(company===tenant&&!disposed)overview=data;}
      catch{/* The inbox still works; the next check tries again. */}
      if(++ticks%(overview?.included&&overview.can_reply?2:8)===0)await newest(company);
    }
    if(!disposed)overviewTimer=setTimeout(loadOverview,8000);
  }
  const linkedMessage=()=>/^#record-conversations-(\d+)$/.exec(location.hash)?.[1]||'';
  const linkedThread=()=>/^#thread-([a-f0-9]{32})$/.exec(location.hash)?.[1]||'';
  async function read<T>(path:string,params:URLSearchParams,signal?:AbortSignal):Promise<T>{
    const response=await fetch(apiPrefix+'/admin/api/'+path+'?'+params,{credentials:'same-origin',cache:'no-store',signal});
    if(!response.ok)throw new Error(response.status===401?'Your session expired. Sign in again to view conversations.':response.status===403?'You do not have access to these conversations.':response.status===404?'This conversation is no longer available.':'Could not load conversations. Try refreshing.');
    return response.json();
  }
  function listParams(company:string,period:number,text:string,filter:string){
    const params=new URLSearchParams({tenant:company});
    if(period)params.set('minutes',String(period));else params.set('period','all');
    if(text.trim())params.set('q',text.trim());
    if(filter)params.set('channel',filter);
    if(attention)params.set('status','attention');
    return params;
  }
  /** Bring in new activity without clearing what the user is reading. */
  async function newest(company:string){
    if(busy||query||error)return;
    const filter=channel,period=minutes,only=attention;
    try{
      const data=await read<{threads:InboxThread[]}>('inbox',listParams(company,period,'',filter));
      if(disposed||busy||query||company!==tenant||filter!==channel||period!==minutes||only!==attention||view!=='messages')return;
      const before=currentThread?.summary, after=data.threads.find(item=>item.ref===selectedThread);
      threads=only?data.threads:mergeThreads(threads,data.threads);
      if(currentThread&&after&&(after.latest_utc!==before?.latest_utc||after.status!==before?.status))await openThread(after.ref,after,{quiet:true});
    }catch{/* Refresh remains available. */}
  }
  function closeThread(){threadRequest?.abort();threadRequest=undefined;currentThread=undefined;selectedThread='';threadOpen=false;threadBusy=false;threadError='';}
  async function openThread(ref:string,summary?:InboxThread,options:{quiet?:boolean;before?:number;show?:boolean}={}){
    threadRequest?.abort();
    const request=threadRequest=new AbortController(), company=tenant, same=currentThread?.ref===ref;
    selectedThread=ref;threadError='';
    if(options.show)threadOpen=true;
    if(!options.quiet&&!options.before)currentThread=undefined;
    threadBusy=!options.quiet;
    const params=new URLSearchParams({tenant:company});
    if(options.before)params.set('before',String(options.before));
    try{
      const detail=await read<InboxDetail>('inbox/'+ref,params,AbortSignal.any([request.signal,AbortSignal.timeout(20000)]));
      if(request!==threadRequest||disposed)return;
      const earlier=options.before&&same&&currentThread?currentThread.messages:[];
      // A quiet update keeps earlier pages the reader already opened.
      const first=detail.messages[0]?.id;
      const kept=options.quiet&&same&&currentThread&&first?currentThread.messages.filter(message=>message.id<first):[];
      currentThread={...detail,summary,messages:[...kept,...detail.messages,...earlier],next_before:kept.length?currentThread!.next_before:detail.next_before};
      if(!options.quiet&&!options.before){
        await tick();
        if(options.show)threadHeading?.focus({preventScroll:true});
        if(bubbles&&!query&&!linkedMessage())jumpToLatest();
      }
      if(linkedMessage()&&!options.quiet){await tick();document.getElementById(location.hash.slice(1))?.scrollIntoView({block:'center'});}
    }catch(failure){if(request===threadRequest&&!options.quiet)threadError=failure instanceof Error&&failure.name==='Error'?failure.message:'This conversation could not be loaded. Try again.';}
    finally{if(request===threadRequest)threadBusy=false;}
  }
  async function backToList(){
    threadOpen=false;await tick();
    list?.querySelector<HTMLElement>('[aria-current="true"]')?.focus();
  }
  function moveThrough(event:KeyboardEvent){
    if(!['ArrowDown','ArrowUp','Home','End'].includes(event.key)||!list)return;
    const rows=[...list.querySelectorAll<HTMLElement>('.thread')], at=rows.indexOf(document.activeElement as HTMLElement);
    if(at<0)return;
    event.preventDefault();
    rows[event.key==='Home'?0:event.key==='End'?rows.length-1:Math.min(rows.length-1,Math.max(0,at+(event.key==='ArrowDown'?1:-1)))].focus();
  }
  async function everyChat(action:'claim'|'release'){
    if(allBusy)return;allBusy=true;allProblem='';
    try{await takeoverClient(apiPrefix,tenant,csrf)('/all',{action});}
    catch(failure){allProblem=(failure as Error).message;}
    finally{allBusy=false;await loadOverview();}
  }
  const holderOf=(state:Overview|undefined,ref:string)=>{
    const hold=state?.chats[ref];
    return hold?.scope==='chat'?(hold.mine?'You are replying':hold.name+' is replying'):'';
  };

  onMount(() => {

    mounted=true;
    loadOverview();
  });
  onDestroy(() => { disposed=true;threadRequest?.abort();clearTimeout(overviewTimer);clearTimeout(debounce);controller?.abort(); controller = undefined; });

  function highlight(text:string,term:string){
    const needle=term.trim().toLowerCase(),index=needle?text.toLowerCase().indexOf(needle):-1;
    return index<0?[{text,match:false}]:[{text:text.slice(0,index),match:false},{text:text.slice(index,index+needle.length),match:true},{text:text.slice(index+needle.length),match:false}];
  }

  function dateLabel(value: string) {
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? 'Time unavailable' : date.toLocaleString();
  }

  async function refresh(company: string, selectedView: View, period: number, offset=0, search=query, filter=channel) {
    controller?.abort();
    const request = new AbortController();
    controller = request;
    const timeout = setTimeout(() => request.abort(), 20000);
    busy = true;
    error = '';
    if (!offset) {
      threads = [];
      leads = [];
      questions = [];
      nextOffset = null;closeThread();
    }
    try {
      if (selectedView === 'messages') {
        const params = listParams(company, period, search, filter);
        if (offset) params.set('offset', String(offset));
        const data = await read<{threads:InboxThread[];next_offset:number|null;channels:string[]}>('inbox', params, request.signal);
        if (controller !== request || request.signal.aborted) return;
        threads = offset ? mergeThreads(data.threads, threads) : data.threads;
        nextOffset = data.next_offset;
        readable = data.channels;
        if (!offset) await firstThread(company, request);
      } else {
        const params = new URLSearchParams({ tenant: company, minutes: String(period || 43200) });
        params.set(selectedView === 'leads' ? 'limit' : 'top', selectedView === 'leads' ? '50' : '20');
        const data = await read<unknown>(selectedView, params, request.signal);
        if (controller !== request || request.signal.aborted) return;
        if (selectedView === 'leads') leads = Array.isArray(data) ? data : [];
        else questions = Array.isArray(data) ? data : [];
      }
    } catch (failure) {
      if (controller === request) error = request.signal.aborted ? 'Loading timed out. Try refreshing.' : failure instanceof Error ? failure.message : 'Unable to load conversations.';
    } finally {
      clearTimeout(timeout);
      if (controller === request) { busy = false; controller = undefined; }
    }
  }
  /** A link can name one message or one conversation; otherwise show the newest. */
  async function firstThread(company:string,request:AbortController){
    let ref=query||channel||attention?'':linkedThread();
    const number=query||channel||attention?'':linkedMessage();
    if(number)ref=(await read<{ref:string}>('inbox/message/'+number,new URLSearchParams({tenant:company}),request.signal).catch(()=>({ref:''}))).ref;
    if(controller!==request)return;
    const chosen=ref||threads[0]?.ref;
    if(chosen)void openThread(chosen,threads.find(item=>item.ref===chosen),{show:Boolean(ref)});
  }
</script>

{#snippet heading()}
    <div class="content-heading">
      <div><h2>{view === 'messages' ? 'Recent conversations' : view === 'leads' ? 'Latest leads' : 'Common questions'}</h2>
        <p class="hint">{view === 'messages' ? readable.includes('phone') ? 'Website, WhatsApp, phone and email in one place, latest activity first.' : 'Website and WhatsApp in one place, latest activity first. Phone and email are open to the business owner.' : view === 'leads' ? 'The most recent 50 leads across all dates. Manage follow-ups in Sales pipeline.' : 'The most frequent recorded questions in the selected period.'}</p></div>
      {#if !busy && !error}<span class="result-count">{view === 'messages' ? `${threads.length}${nextOffset===null?'':'+'} ${threads.length===1?'conversation':'conversations'}` : view === 'leads' ? `${leads.length} leads` : `${questions.length} questions`}</span>{/if}
    </div>
{/snippet}

<section class="surface" aria-label="Conversations and leads">
  <header>
    {#if showViewSwitcher}<nav aria-label="Conversation views">
      {#each views as item}
        <button type="button" class:active={view === item.key} aria-pressed={view === item.key} on:click={() => { view = item.key; if(view !== "messages" && !minutes) minutes = 1440; }}>{item.title}</button>
      {/each}
    </nav>{:else if view==='messages'}{@render heading()}{/if}
    <div class="tools">
      {#if view !== 'leads'}
        <label>Time period<select bind:value={minutes}>{#if view==='messages'}<option value={0}>All retained history</option>{/if}<option value={1440}>Last 24 hours</option><option value={10080}>Last 7 days</option><option value={43200}>Last 30 days</option></select></label>
      {/if}
      <button type="button" disabled={busy} on:click={() => refresh(tenant, view, minutes)}>{$t("Refresh")}</button>
      {#if view === 'leads'}
        <a href={apiPrefix + '/analytics/export.csv?tenant=' + encodeURIComponent(tenant)}>Export leads</a>
      {/if}
    </div>
  </header>
  <div class="content" aria-busy={busy}>
    {#if showViewSwitcher||view!=='messages'}{@render heading()}{/if}
    {#if error}<p class="error" role="alert">{error}</p>{/if}
    {#if view==='messages'}
      <div class="inbox-filters">
        <label>Search conversations<input type="search" bind:value={query} maxlength="150" placeholder="Name, message, contact or YYYY-MM-DD"/></label>
        <div class="channel-filters" role="group" aria-label="Filter conversations">
          {#each ['',...readable] as value}<button type="button" aria-pressed={channel===value} on:click={()=>channel=value}>{#if value}<ChannelIcon channel={value}/>{/if}{value?channelName(value):'All channels'}</button>{/each}
          <button type="button" class="attention-filter" aria-pressed={attention} on:click={()=>attention=!attention}>Needs attention</button>
        </div>
      </div>
    {/if}
    {#if view==='messages'&&overview}
      {#if overview.can_reply&&(overview.included||overview.all)}
        <div class="all-chats" class:active={overview.all}>
          <p role="status">{#if overview.all}<strong>{overview.all.mine?'You have':overview.all.name+' has'} taken over every web and WhatsApp chat.</strong> The AI returns in {duration(overview.all.seconds_left)} if nobody replies.{:else}<strong>The AI is answering customers.</strong> Take over one chat below, or all of them at once.{/if}</p>
          {#if overview.all}{#if overview.all.mine||overview.owner}<button type="button" disabled={allBusy} on:click={()=>everyChat('release')}>Hand all chats back to AI</button>{/if}
          {:else}<button type="button" disabled={allBusy} on:click={()=>everyChat('claim')}>Take over all chats</button>{/if}
        </div>
        {#if allProblem}<p class="error" role="alert">{allProblem}</p>{/if}
      {:else if overview.owner&&!overview.included}<p class="hint plan-note">On Business and Scale, you and your team can take over a web or WhatsApp chat from the AI and reply here.</p>{/if}
    {/if}
    {#if busy&&(view!=='messages'||threads.length)}<p class="loading" role="status">{view === 'messages' ? 'Loading more conversations…' : view === 'leads' ? 'Loading leads…' : 'Loading common questions…'}</p>{/if}
    {#if !busy || view === 'messages'}
    {#if !error && view === 'messages'}

      <div class="inbox" class:thread-open={threadOpen}>
        <!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
        <div class="thread-list" role="region" aria-label="Conversations, latest activity first" aria-busy={busy} bind:this={list} on:keydown={moveThrough}>
          {#each threads as thread (thread.ref)}
            {@const state=threadStatus(thread.status)}
            <button type="button" class="thread" class:selected={selectedThread===thread.ref} aria-current={selectedThread===thread.ref} on:click={()=>openThread(thread.ref,thread,{show:true})}>
              <span class="thread-icon"><ChannelIcon channel={thread.channel}/></span>
              <span class="thread-top"><span class="thread-channel">{channelName(thread.channel)}</span><time datetime={thread.latest_utc} title={dateLabel(thread.latest_utc)}>{shortTime(thread.latest_utc)}</time></span>
              <strong class="thread-title">{threadTitle(thread)}</strong>
              {#if threadPreview(thread)}<span class="thread-preview">{threadPreview(thread)}</span>{/if}
              <span class="thread-foot"><span class="thread-status" data-tone={state.tone}>{state.label}</span>{#if holderOf(overview,thread.ref)}<span class="thread-holder">{holderOf(overview,thread.ref)}</span>{/if}</span>
            </button>
          {:else}
            {#if busy}<p class="visually-hidden" role="status">Loading conversations…</p>{#each [1,2,3,4] as row (row)}<div class="skeleton" aria-hidden="true"><span></span><span></span><span></span></div>{/each}
            {:else}<div class="empty"><strong>{query||channel||attention?'No matching conversations':'No conversations yet'}</strong><p>{query||channel||attention?'Try another name, phrase or channel, or a longer time period.':minutes?'Choose a longer time period to find earlier conversations.':'When a customer writes or calls, the conversation appears here.'}</p></div>{/if}
          {/each}
          {#if nextOffset!==null}<button class="load-older" type="button" disabled={busy} on:click={() => refresh(tenant, view, minutes, nextOffset ?? 0)}>Load older conversations</button>{/if}
        </div>
        <div class="thread-content" role="region" aria-label="Selected conversation" aria-busy={threadBusy}>
          {#if selectedThread}<div class="thread-heading"><button type="button" class="back-to-inbox" on:click={backToList}>Back to conversations</button>
            {#if currentThread}<h3 tabindex="-1" bind:this={threadHeading}>{currentThread.summary?threadTitle(currentThread.summary):channelName(currentThread.channel)+' conversation'}</h3>
              <p><span class="heading-channel"><ChannelIcon channel={currentThread.channel}/>{channelName(currentThread.channel)}</span>{#if currentThread.summary}<span class="thread-status" data-tone={threadStatus(currentThread.summary.status).tone}>{threadStatus(currentThread.summary.status).label}</span>{#if currentThread.summary.contact&&currentThread.channel==='email'&&currentThread.summary.title}<span>{currentThread.summary.title}</span>{/if}{/if}</p>
            {:else if threadBusy}<p role="status">Loading conversation…</p>{/if}</div>{/if}
          {#if threadError}<div class="thread-placeholder"><p role="alert">{threadError}</p><button type="button" on:click={()=>openThread(selectedThread,threads.find(item=>item.ref===selectedThread),{show:threadOpen})}>Try again</button></div>
          {:else if currentThread}
            {#if !currentThread.has_transcript&&currentThread.channel==='phone'}
              {@const gap=transcriptGap(currentThread.status??currentThread.summary?.status)}
              <div class="transcript-gap"><strong>{gap.title}</strong><p>{gap.detail}</p>{#if phoneHref}<a href={phoneHref}>Open Phone activity</a>{/if}</div>
            {/if}
            {#if shown.length}<!-- svelte-ignore a11y_no_noninteractive_tabindex -->
            <div class="message-bubbles" role="group" aria-label="Messages" tabindex="0" bind:this={bubbles} on:scroll={()=>{if(bubbles&&atLatest(bubbles))unseen=false;}}>
              {#if currentThread.next_before}<button class="earlier" type="button" disabled={threadBusy} on:click={()=>openThread(selectedThread,currentThread?.summary,{before:currentThread?.next_before??undefined})}>{threadBusy?'Loading…':'Load earlier messages'}</button>{/if}
              {#each shown as message (message.key??message.id)}
                {@const note=currentThread.channel==='whatsapp'&&message.state?'':messageEvidence(message,currentThread.channel)}
                {#if message.event_type==='activity'}<p class="note" class:held={message.state?.startsWith('held_')}><span>{note}</span><time datetime={message.ts_utc}>{dateLabel(message.ts_utc)}</time></p>
                {:else}<article class="bubble" id={message.id>0?recordAnchor('conversations',message.id):undefined} class:staff={message.from_staff||message.speaker==='team'} class:agent={message.event_type==='msg_out'} class:draft={message.event_type==='draft'} class:activity={message.event_type==='navigation_click'}>
                  <div class="message-meta"><strong>{speakerName(message,currentThread.channel)}</strong><time datetime={message.ts_utc}>{dateLabel(message.ts_utc)}</time>{#if message.state&&currentThread.channel==='whatsapp'}<span class="send-state" class:bad={message.state==='failed'||message.state==='uncertain'}>{stateLabel[message.state]||''}</span>{/if}</div>
                  {#if message.text}<p>{#each highlight(message.text,query) as part}{#if part.match}<mark>{part.text}</mark>{:else}{part.text}{/if}{/each}</p>{/if}
                  {#if note}<small class="evidence">{note}</small>{/if}
                  {#if message.event_type==='navigation_click'}<small class="evidence">A click does not confirm a purchase or booking.</small>{/if}
                </article>{/if}
              {/each}
            </div>{/if}
            {#if unseen}<button class="latest" type="button" on:click={jumpToLatest}>Jump to latest message</button>{/if}
            {#if liveReference&&overview&&(overview.included||overview.chats[liveReference])}{#key tenant+liveReference}<LiveReply {tenant} {csrf} {apiPrefix} {overview} reference={liveReference} channel={currentThread.channel} bind:messages={live} on:changed={loadOverview}/>{/key}
            {:else if currentThread.summary?.attention&&reviewHref&&['phone','email'].includes(currentThread.channel)}<div class="thread-next"><p>Your team needs to follow this up.</p><a href={reviewHref} data-sveltekit-reload>Open approvals and follow-ups</a></div>{/if}
          {:else if !selectedThread}<div class="thread-placeholder"><strong>Your customer conversations, together</strong><p>Choose a conversation to read it here.</p></div>{/if}
        </div>
      </div>
      {#if activityAllowed}{#key tenant+':'+channel}<ChannelActivity {tenant} {apiPrefix} {channel} {phoneHref}/>{/key}{/if}
    {:else if !error && view === 'leads'}
      {#each leads as lead (lead.lead_id)}
        <article class="lead"><div><strong>{lead.name || lead.phone || 'Contact details not supplied'}</strong>{#if lead.name && lead.phone}<span>{lead.phone}</span>{/if}</div><span class="status">{lead.status || 'Open'}</span><time datetime={lead.updated_utc}>{dateLabel(lead.updated_utc)}</time></article>
      {:else}<div class="empty"><strong>No leads recorded yet</strong><p>Customers who share contact details will appear here.</p></div>{/each}
    {:else if !error}
      {#each questions as question}
        <div class="question"><span>{question.question}</span><strong>{question.count}</strong></div>
      {:else}<div class="empty"><strong>No questions recorded</strong><p>Try a longer time period to review earlier customer questions.</p></div>{/each}
    {/if}
    {/if}
  </div>
</section>

<style>
  .surface { min-width:0; background:var(--v7-surface,#fff); color:var(--v7-ink,var(--v7-ink)); border:1px solid var(--v7-line,var(--v7-line)); border-radius:var(--v7-radius-panel); box-shadow:var(--v7-card-shadow); overflow-wrap:anywhere; }
  header { display:flex; flex-wrap:wrap; justify-content:space-between; align-items:end; gap:16px; padding:18px 20px; border-bottom:1px solid var(--v7-line); }
  nav,.tools { display:flex; flex-wrap:wrap; align-items:end; gap:8px; max-width:100%; }
  button,a { display:inline-flex; align-items:center; justify-content:center; min-height:44px; padding:9px 12px; border:1px solid var(--v7-control-line,var(--v7-control-line)); border-radius:var(--v7-radius-control); color:var(--v7-ink); background:var(--v7-surface,#fff); font:inherit; font-size:var(--v7-text-sm); font-weight:600; text-decoration:none; }
  button { cursor:pointer; }
  button:hover:not(:disabled),a:hover { background:var(--v7-soft,var(--v7-tint)); border-color:var(--v7-accent,var(--v7-accent)); }
  nav button { border-color:transparent; color:var(--v7-muted); }
  nav button.active { color:var(--v7-link); background:var(--v7-soft,var(--v7-tint)); border-color:var(--v7-line); }
  button:disabled { opacity:.6; cursor:wait; }
  :is(button,a,select):focus-visible { outline:3px solid var(--v7-accent,var(--v7-accent)); outline-offset:3px; }
  label { display:grid; gap:6px; min-width:0; color:var(--v7-muted); font-size:var(--v7-text-xs); font-weight:600; }
  select { max-width:100%; min-width:0; min-height:44px; padding:8px 10px; border:1px solid var(--v7-control-line,var(--v7-control-line)); border-radius:var(--v7-radius-control); color:var(--v7-ink); background:var(--v7-surface,#fff); font:inherit; font-size:var(--v7-text-sm); }
  .content { padding:20px; }
  h2 { margin:0; font-size:var(--v7-text-xl); letter-spacing:-.025em; }
  .content-heading { display:flex; align-items:center; justify-content:space-between; flex-wrap:wrap; gap:12px; margin-bottom:20px; }
  header .content-heading { flex:1 1 320px; margin:0; }
  .content-heading .hint { margin:6px 0 0; }
  .result-count { color:var(--v7-muted); background:var(--v7-canvas,var(--v7-canvas)); border:1px solid var(--v7-line); border-radius:var(--v7-radius-control); padding:5px 8px; font-size:var(--v7-text-xs); font-weight:600; }
  .empty,.hint { color:var(--v7-muted); font-size:var(--v7-text-sm); line-height:1.6; }
  .empty { margin:0; padding:28px 20px; background:var(--v7-canvas,var(--v7-canvas)); border:1px dashed var(--v7-line); border-radius:var(--v7-radius-control); text-align:center; }
  .empty strong { color:var(--v7-ink); font-size:var(--v7-text-sm); }
  .empty p { margin:6px 0 0; }
  .all-chats { display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:12px; margin:0 0 20px; padding:12px 16px; border:1px solid var(--v7-line); border-radius:var(--v7-radius-control); background:var(--v7-canvas); font-size:var(--v7-text-sm); }
  .all-chats.active { border-color:var(--v7-accent); background:var(--v7-soft,var(--v7-tint)); }
  .all-chats p { flex:1 1 260px; margin:0; line-height:1.6; }
  .plan-note { margin:0 0 20px; }
  .latest { display:block; margin:8px auto; min-height:44px; padding:8px 16px; border:1px solid var(--v7-control-line); border-radius:var(--v7-radius-control); background:var(--v7-surface); color:var(--v7-link); font:inherit; cursor:pointer; }
  .thread-holder { color:var(--v7-link); font-size:var(--v7-text-xs); font-weight:600; }
  .send-state { color:var(--v7-muted); font-size:var(--v7-text-xs); }
  .send-state.bad { color:var(--v7-danger); font-weight:600; }
  .loading { margin:0 0 16px; padding:12px 14px; background:var(--v7-soft,var(--v7-tint)); border-radius:var(--v7-radius-control); font-size:var(--v7-text-sm); color:var(--v7-link); }
  .lead,.question { padding:16px 0; border-top:1px solid var(--v7-line); }
  .message-meta { display:flex; flex-wrap:wrap; align-items:center; gap:10px; font-size:var(--v7-text-sm); }
  .message-meta strong { color:var(--v7-ink); }
  time { color:var(--v7-muted); font-size:var(--v7-text-xs); }
  .message-meta time { margin-left:auto; }
  .lead { display:grid; grid-template-columns:minmax(0,1fr) auto auto; gap:16px; align-items:center; font-size:var(--v7-text-sm); }
  .lead>div { display:grid; gap:6px; min-width:0; }
  .lead>div>span { color:var(--v7-muted); font-size:var(--v7-text-sm); }
  .status { padding:5px 8px; background:var(--v7-canvas,var(--v7-canvas)); border:1px solid var(--v7-line); border-radius:var(--v7-radius-control); color:var(--v7-muted); font-size:var(--v7-text-xs); font-weight:600; }
  .question { display:flex; justify-content:space-between; gap:20px; line-height:1.6; font-size:var(--v7-text-sm); }
  .question strong { min-width:36px; align-self:start; padding:3px 7px; background:var(--v7-soft,var(--v7-tint)); border-radius:var(--v7-radius-control); color:var(--v7-link); text-align:center; font-size:var(--v7-text-xs); font-variant-numeric:tabular-nums; }
  .error { color:var(--v7-danger); padding:12px 14px; background:var(--v7-danger-soft); border-radius:var(--v7-radius-control); font-size:var(--v7-text-sm); }
  @media(max-width:720px) { .lead { grid-template-columns:minmax(0,1fr) auto; } .lead time { grid-column:1 / -1; } .message-meta time { width:100%; margin-left:0; } }
  @media(max-width:520px) { header,.content { padding:16px; } nav { width:100%; } nav button { flex:1 1 120px; } .tools { width:100%; } .tools label { flex:1; } }

 .inbox-filters{display:grid;gap:12px;margin:0 0 20px}
 .inbox-filters input{width:100%;min-height:44px;border:1px solid var(--v7-control-line);border-radius:var(--v7-radius-control);padding:10px 12px;background:var(--v7-surface);color:var(--v7-ink);font:inherit}
 .channel-filters{display:flex;flex-wrap:wrap;gap:8px}
 .channel-filters button{gap:8px;padding:8px 14px;color:var(--v7-ink-soft)}
 .channel-filters button[aria-pressed=true]{background:var(--v7-mint-soft);border-color:var(--v7-accent);color:var(--v7-on-mint)}
 .attention-filter{margin-inline-start:auto}
 .inbox{display:grid;grid-template-columns:minmax(260px,.85fr) minmax(0,1.6fr);border:1px solid var(--v7-line);border-radius:var(--v7-radius-panel);height:clamp(460px,72vh,760px);overflow:hidden;background:var(--v7-canvas)}
 .thread-list{min-height:0;background:var(--v7-surface);border-inline-end:1px solid var(--v7-line);overflow-y:auto;scrollbar-color:var(--v7-control-line) transparent}
 .thread{position:relative;width:100%;display:grid;grid-template-columns:36px minmax(0,1fr);gap:4px 12px;justify-content:stretch;text-align:start;border:0;border-radius:0;border-bottom:1px solid var(--v7-line);padding:14px 16px;font-weight:400;background:var(--v7-surface);transition:background-color .14s}
 .thread:hover:not(:disabled){background:var(--v7-canvas);border-color:var(--v7-line)}
 .thread.selected,.thread.selected:hover{background:var(--v7-mint-soft)}
 .thread:focus-visible{outline-offset:-3px}
 .thread>span,.thread>strong{grid-column:2;min-width:0}
 .thread>.thread-icon{grid-column:1;grid-row:1 / span 4;align-self:start;display:grid;place-items:center;width:36px;height:36px;border:1px solid var(--v7-line);border-radius:var(--v7-radius-control);background:var(--v7-canvas);color:var(--v7-link)}
 .thread.selected .thread-icon{background:var(--v7-surface);border-color:var(--v7-mint-line)}
 .thread-top{display:flex;justify-content:space-between;gap:12px;align-items:baseline;font-size:var(--v7-text-xs)}
 .thread-channel{color:var(--v7-link);font-weight:600}
 .thread-top time{flex:none;font-variant-numeric:tabular-nums}
 .thread-title{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:var(--v7-text-sm);font-weight:650}
 .thread-preview{display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:2;line-clamp:2;overflow:hidden;color:var(--v7-muted);font-size:var(--v7-text-xs);line-height:1.5}
 .thread-foot{display:flex;flex-wrap:wrap;align-items:center;gap:4px 10px;margin-top:4px}
 .thread-status{color:var(--v7-muted);font-size:var(--v7-text-xs);font-weight:600}
 .thread-status[data-tone=attention]{padding:2px 9px;border:1px solid var(--v7-warning-line);border-radius:var(--v7-radius-pill);background:var(--v7-warning-soft);color:var(--v7-warning-ink)}
 .thread-status[data-tone=danger]{padding:2px 9px;border:1px solid var(--v7-danger-line);border-radius:var(--v7-radius-pill);background:var(--v7-danger-soft);color:var(--v7-danger)}
 .skeleton{display:grid;gap:10px;padding:18px 16px;border-bottom:1px solid var(--v7-line)}
 .skeleton span{height:10px;border-radius:var(--v7-radius-pill);background:var(--v7-soft)}.skeleton span:first-child{width:35%}.skeleton span:last-child{width:70%}
 .thread-list .empty{margin:16px}
 .thread-content{min-width:0;min-height:0;display:flex;flex-direction:column}
 .thread-heading{flex:none;border-bottom:1px solid var(--v7-line);background:var(--v7-surface);padding:16px 20px}
 .thread-heading h3{margin:0 0 6px;font-size:var(--v7-text-md);font-weight:650;letter-spacing:-.01em}
 .thread-heading h3:focus{outline:none}
 .thread-heading p{display:flex;flex-wrap:wrap;align-items:center;gap:6px 14px;margin:0;font-size:var(--v7-text-xs);color:var(--v7-muted)}
 .heading-channel{display:inline-flex;align-items:center;gap:6px;color:var(--v7-link);font-weight:600}
 .message-bubbles{flex:1;min-height:0;display:flex;flex-direction:column;gap:16px;padding:20px;overflow-y:auto;scrollbar-color:var(--v7-control-line) transparent}
 .message-bubbles:focus-visible{outline:3px solid var(--v7-accent);outline-offset:-3px}
 .message-bubbles>*{flex:none}
 .bubble{align-self:flex-start;max-width:min(92%,68ch);padding:14px 16px;border:1px solid var(--v7-line);border-radius:14px 14px 14px 4px;background:var(--v7-surface)}
 .bubble.agent,.bubble.draft{align-self:flex-end;border-radius:14px 14px 4px 14px}
 .bubble.agent{background:var(--v7-tint);border-color:var(--v7-tint-line)}
 .bubble.staff{border-color:var(--v7-accent)}
 .bubble.draft{border:1px dashed var(--v7-control-line);background:none}
 .bubble.activity{background:none;border-style:dashed;align-self:center}
 .bubble p{white-space:pre-wrap;font-size:var(--v7-text-sm);line-height:1.65;margin:8px 0 0}
 .bubble .message-meta{gap:8px;font-size:var(--v7-text-xs)}
 .evidence{display:block;margin-top:8px;color:var(--v7-muted);font-size:var(--v7-text-xs);line-height:1.5}
 mark{background:var(--v7-mint);color:var(--v7-on-mint)}
 .note{align-self:center;display:flex;flex-wrap:wrap;justify-content:center;gap:4px 12px;margin:0;color:var(--v7-muted);font-size:var(--v7-text-xs);text-align:center}
 .note.held{padding:8px 14px;border:1px solid var(--v7-warning-line);border-radius:var(--v7-radius-control);background:var(--v7-warning-soft);color:var(--v7-warning-ink)}
 .note.held time{color:inherit}
 .earlier{align-self:center}
 .transcript-gap,.thread-next{padding:20px;font-size:var(--v7-text-sm);line-height:1.6}
 .transcript-gap{display:grid;justify-items:start;gap:8px}
 .transcript-gap p,.thread-next p{margin:0;max-width:60ch;color:var(--v7-muted)}
 .thread-next{flex:none;display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:12px;padding-block:14px;border-top:1px solid var(--v7-line);background:var(--v7-surface)}
 .thread-placeholder{flex:1;display:flex;flex-direction:column;justify-content:center;align-items:center;gap:8px;text-align:center;padding:30px;color:var(--v7-muted);font-size:var(--v7-text-sm)}
 .thread-placeholder strong{color:var(--v7-ink)}.thread-placeholder p{margin:0;line-height:1.6}
 .back-to-inbox{display:none}
 .load-older{display:flex;margin:16px auto}
 .visually-hidden{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%);white-space:nowrap}
 input:focus-visible{outline:3px solid var(--v7-accent);outline-offset:3px}
 @media(max-width:900px){.attention-filter{margin-inline-start:0}}
 @media(max-width:650px){.channel-filters{flex-wrap:nowrap;overflow-x:auto;margin-inline:-16px;padding:4px 16px}.channel-filters button{flex:none}.inbox{grid-template-columns:minmax(0,1fr);height:auto;min-height:360px}.thread-list{border:0;overflow:visible}.thread-content{display:none}.thread-open .thread-list{display:none}.thread-open .thread-content{display:flex}.message-bubbles{max-height:65vh;padding:16px}.back-to-inbox{display:inline-flex;margin-bottom:12px}.bubble{max-width:96%}.thread-heading{padding:14px 16px}}
 @media(prefers-reduced-motion:reduce){.thread{transition:none}}
</style>
