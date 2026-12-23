<script lang="ts">
  import AgentTest from './AgentTest.svelte';
  import ChannelChecks from './ChannelChecks.svelte';
  import {channelLabels,type TestChannel} from './testScenarios';
  export let tenant:string;
  export let csrf:string;
  export let apiPrefix='';
  export let channels:TestChannel[]=['chat'];
  export let answersHref='';
  let mode:'talk'|'checks'='talk';
  let checksOpened=false;
  let channel:TestChannel=channels[0];
</script>

{#if channels.length}
<section class="tester" aria-label="Test your assistant">
  <header>
    <div class="modes" role="group" aria-label="How to test">
      <button type="button" aria-pressed={mode==='talk'} on:click={()=>mode='talk'}>Have a conversation</button>
      <button type="button" aria-pressed={mode==='checks'} on:click={()=>{mode='checks';checksOpened=true;}}>Run a quick check</button>
    </div>
    {#if mode==='talk'&&channels.length>1}<div class="channels" role="group" aria-label="Channel to test">{#each channels as item}<button type="button" aria-pressed={channel===item} on:click={()=>channel=item}>{channelLabels[item]}</button>{/each}</div>{/if}
  </header>
  <div hidden={mode!=='talk'}>{#key channel}<AgentTest {tenant} {csrf} {apiPrefix} {channel}/>{/key}</div>
  {#if checksOpened}<div hidden={mode!=='checks'}><ChannelChecks {tenant} {csrf} {apiPrefix} {channels} {answersHref}/></div>{/if}
</section>
{/if}

<style>
  .tester{border:1px solid var(--v7-line);border-radius:var(--v7-radius-panel);background:var(--v7-surface);overflow:hidden;min-width:0}header{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:12px;padding:12px 16px;border-bottom:1px solid var(--v7-line)}
  .modes,.channels{display:flex;flex-wrap:wrap;gap:4px}button{min-height:44px;padding:8px 14px;border:1px solid transparent;border-radius:var(--v7-radius-control);background:none;color:var(--v7-muted);font:inherit;font-size:var(--v7-text-sm);font-weight:600;cursor:pointer}button:hover{color:var(--v7-ink);background:var(--v7-soft)}button[aria-pressed=true]{background:var(--v7-mint-soft);color:var(--v7-on-mint)}button:focus-visible{outline:3px solid var(--v7-focus);outline-offset:2px}
</style>
