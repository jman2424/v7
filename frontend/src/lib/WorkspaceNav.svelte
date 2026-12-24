<script lang="ts">
  import {onMount} from 'svelte';
  import PlatformLogo from './PlatformLogo.svelte';
  import NavigationIcon from './NavigationIcon.svelte';
  import {workspaceHref,type Workspace} from './workspaceArchitecture';
  import {t} from './i18n';
  export let items:Workspace[]=[];
  export let active='home';
  export let tenant:string;
  export let base:string;
  export let platform=false;
  export let administrator=false;
  export let collapsed=false;
  export let email='';
  export let onSignOut:()=>void;
  let moreOpen=false;
  let moreMenu:HTMLDetailsElement;
  let darkMode=false;
  function applyTheme(next:boolean){
    darkMode=next;
    document.documentElement.dataset.theme=next?'dark':'light';
    try{localStorage.setItem('v7.theme',next?'dark':'light');}catch{/* Storage is optional. */}
  }
  function toggleTheme(){applyTheme(!darkMode);}
  function closeMore(){moreOpen=false;if(moreMenu)moreMenu.open=false;}
  function toggleSidebar(){
    collapsed=!collapsed;
    try { localStorage.setItem('v7.sidebar.collapsed',String(collapsed)); } catch { /* Storage is optional. */ }
  }
  onMount(()=>{
    try {
      collapsed=localStorage.getItem('v7.sidebar.collapsed')==='true';
      const savedTheme=localStorage.getItem('v7.theme');
      if(savedTheme==='dark'||savedTheme==='light'){
        darkMode=savedTheme==='dark';
        document.documentElement.dataset.theme=savedTheme;
      }else{
        darkMode=matchMedia('(prefers-color-scheme: dark)').matches;
      }
    } catch { /* Keep defaults. */ }
    const desktop=matchMedia('(min-width:851px)');
    desktop.addEventListener('change',closeMore);
    const closeOutside=(event:PointerEvent)=>{if((moreOpen||moreMenu?.open)&&event.target instanceof Node&&!moreMenu?.contains(event.target))closeMore();};
    const escape=(event:KeyboardEvent)=>{if(event.key==='Escape'&&(moreOpen||moreMenu?.open)){closeMore();moreMenu?.querySelector('summary')?.focus();}};
    document.addEventListener('pointerdown',closeOutside);document.addEventListener('keydown',escape);
    return()=>{desktop.removeEventListener('change',closeMore);document.removeEventListener('pointerdown',closeOutside);document.removeEventListener('keydown',escape);};
  });
  const firstView=(workspace:Workspace)=>workspace.views.find(view=>!view.hidden)||workspace.views[0];
  const hrefFor=(item:Workspace)=>workspaceHref(base,platform?'platform':item.id,platform?item.id:firstView(item).id,tenant);
  $: primary=items.slice(0,4);
  $: more=items.slice(4);
  $: if(active)moreOpen=false;
</script>

<aside class="primary-sidebar" class:collapsed aria-label={platform?'Platform administration':'Business workspace'}>
  <a class="brand" href={workspaceHref(base,platform?'platform':'home','overview',tenant)} aria-label="Vertex Seven home"><PlatformLogo horizontal={!collapsed} size={collapsed?32:166}/></a>
  {#if administrator}
    <a class="workspace-switch" aria-label={$t(platform?'Open business workspace':'Platform administration')} href={workspaceHref(base,platform?'home':'platform','overview',tenant)}><svg class="glyph" viewBox="0 0 24 24" aria-hidden="true"><path d="M7 7h13l-3-3 M17 17H4l3 3"/></svg><span>{platform?$t('Open business workspace'):$t('Platform administration')}</span></a>
  {/if}
  <nav aria-label={platform?'Platform navigation':'Main workspace navigation'}>
    <p class="nav-caption">{platform?$t('Administration'):$t('Your workspace')}</p>
    {#each items as item}
      <a class:active={active===item.id} aria-label={$t(item.label)} aria-current={active===item.id?'page':undefined} title={$t(item.label)} href={hrefFor(item)} data-sveltekit-reload={item.id==='channels'||undefined}><NavigationIcon section={item.icon}/><span>{$t(item.label)}</span></a>
    {/each}
  </nav>
  <div class="sidebar-bottom">
    <button class="collapse-control" type="button" aria-pressed={darkMode} on:click={toggleTheme} aria-label={darkMode?'Switch to light mode':'Switch to dark mode'} title={darkMode?'Switch to light mode':'Switch to dark mode'}>{#if darkMode}<svg class="glyph" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2 M12 20v2 M4.9 4.9l1.4 1.4 M17.7 17.7l1.4 1.4 M2 12h2 M20 12h2 M4.9 19.1l1.4-1.4 M17.7 6.3l1.4-1.4"/></svg>{:else}<svg class="glyph" viewBox="0 0 24 24" aria-hidden="true"><path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8Z"/></svg>{/if}<span>{darkMode?$t('Light mode'):$t('Dark mode')}</span></button>
    <button class="collapse-control" type="button" aria-expanded={!collapsed} on:click={toggleSidebar} aria-label={collapsed?'Expand navigation':'Collapse navigation'} title={collapsed?'Expand navigation':'Collapse navigation'}><svg class="glyph" class:flipped={collapsed} viewBox="0 0 24 24" aria-hidden="true"><path d="M14 6l-6 6 6 6 M20 4v16"/></svg><span>{$t('Collapse navigation')}</span></button>
    <div class="account-strip"><span class="avatar" aria-hidden="true">{email.charAt(0).toUpperCase()||'V'}</span><div><strong>{platform?$t('Platform operator'):$t('Your account')}</strong><small>{email}</small></div><button on:click={onSignOut} aria-label={$t('Sign out')} title={$t('Sign out')}><svg class="glyph" viewBox="0 0 24 24" aria-hidden="true"><path d="M15 4h4v16h-4 M10 8l4 4-4 4 M14 12H4"/></svg></button></div>
  </div>
</aside>

<nav class="mobile-navigation" aria-label={platform?'Mobile administration':'Mobile workspace navigation'}>
  {#each primary as item}
    <a class:active={active===item.id} aria-current={active===item.id?'page':undefined} href={hrefFor(item)} data-sveltekit-reload={item.id==='channels'||undefined}><NavigationIcon section={item.icon}/><span>{$t(item.id==='customers'?'Customers':item.label)}</span></a>
  {/each}
    <details class="mobile-more" bind:this={moreMenu} bind:open={moreOpen}>
      <summary class:active={more.some(item=>item.id===active)}><svg class="glyph" viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12h.01 M12 12h.01 M19 12h.01"/></svg><span>{$t('More')}</span></summary>
      <div class="more-menu" role="group" aria-label="More workspaces">
        {#each more as item}<a class:active={active===item.id} aria-current={active===item.id?'page':undefined} href={hrefFor(item)} data-sveltekit-reload={item.id==='channels'||undefined} on:click={closeMore}><NavigationIcon section={item.icon}/><span>{$t(item.label)}</span></a>{/each}
        <div class="more-divider" aria-hidden="true"></div>
        {#if administrator}<a href={workspaceHref(base,platform?'home':'platform','overview',tenant)} on:click={closeMore}><svg class="glyph" viewBox="0 0 24 24" aria-hidden="true"><path d="M7 7h13l-3-3 M17 17H4l3 3"/></svg><span>{$t(platform?'Business workspace':'Platform administration')}</span></a>{/if}
        <button type="button" on:click={()=>{toggleTheme();closeMore();}}>{#if darkMode}<svg class="glyph" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2 M12 20v2 M4.9 4.9l1.4 1.4 M17.7 17.7l1.4 1.4 M2 12h2 M20 12h2 M4.9 19.1l1.4-1.4 M17.7 6.3l1.4-1.4"/></svg>{:else}<svg class="glyph" viewBox="0 0 24 24" aria-hidden="true"><path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8Z"/></svg>{/if}<span>{darkMode?$t('Light mode'):$t('Dark mode')}</span></button>
        <button type="button" on:click={onSignOut}><svg class="glyph" viewBox="0 0 24 24" aria-hidden="true"><path d="M15 4h4v16h-4 M10 8l4 4-4 4 M14 12H4"/></svg><span>{$t('Sign out')}</span></button>
      </div>
    </details>
</nav>

<style>
  .glyph{width:18px;height:18px;flex:none;fill:none;stroke:currentColor;stroke-width:1.75;stroke-linecap:round;stroke-linejoin:round;transition:transform .2s var(--v7-ease-out)}
  .glyph.flipped{transform:scaleX(-1)}

  .primary-sidebar{position:sticky;inset-block-start:0;height:100dvh;min-height:0;display:flex;flex-direction:column;padding-block:20px 14px;padding-inline:14px;background:var(--v7-brand);color:var(--v7-on-brand);border-inline-end:1px solid var(--v7-brand-deep);min-width:0;z-index:20}
  .primary-sidebar>nav{flex:1;min-height:0;overflow-y:auto;align-content:start;overscroll-behavior:contain;color-scheme:dark;scrollbar-width:thin;scrollbar-color:var(--v7-brand-line) transparent}
  .primary-sidebar>.brand,.primary-sidebar>.workspace-switch,.sidebar-bottom{flex-shrink:0}
  @media(forced-colors:active){.primary-sidebar>nav{scrollbar-color:auto;scrollbar-width:auto}}

  .brand{display:flex;align-items:center;min-height:46px;align-self:flex-start;padding-block:8px;padding-inline:10px;margin-block:0 20px;margin-inline:2px;border-radius:var(--v7-radius-control);background:var(--v7-logo-surface,#ffffff);text-decoration:none;transition:transform .16s var(--v7-ease-out)}
  .brand:hover{transform:translateY(-1px)}

  .workspace-switch{display:flex;align-items:center;gap:10px;min-height:44px;padding-block:10px;padding-inline:12px;margin-block:0 18px;border:1px solid var(--v7-brand-line);border-radius:var(--v7-radius-control);background:var(--v7-brand-deep);color:var(--v7-on-brand);font-size:var(--v7-text-xs);font-weight:600;line-height:1.4;text-decoration:none;transition:background-color .15s var(--v7-ease-out),border-color .15s var(--v7-ease-out)}
  .workspace-switch:hover{background:var(--v7-brand-line);border-color:var(--v7-mint)}

  .nav-caption{margin-block:0 8px;margin-inline:12px;color:var(--v7-on-brand-muted);font-size:var(--v7-text-xs);font-weight:600}
  nav{display:grid;gap:4px}
  nav>a{display:flex;align-items:center;gap:12px;min-height:44px;padding-block:10px;padding-inline:12px;border-radius:var(--v7-radius-control);color:var(--v7-on-brand-muted);text-decoration:none;font-weight:500;font-size:var(--v7-text-sm);white-space:nowrap;position:relative;transition:background-color .15s var(--v7-ease-out),color .15s var(--v7-ease-out)}
  nav>a:hover{background:var(--v7-brand-line);color:var(--v7-on-brand)}
  nav>a.active{background:var(--v7-mint);color:var(--v7-brand-deep);font-weight:650}

  .sidebar-bottom{margin-block-start:auto;padding-block-start:14px;border-block-start:1px solid var(--v7-brand-line);display:grid;gap:4px}
  .collapse-control{display:flex;align-items:center;gap:12px;width:100%;min-height:44px;padding-block:10px;padding-inline:12px;border:0;border-radius:var(--v7-radius-control);background:none;color:var(--v7-on-brand-muted);font:inherit;font-size:var(--v7-text-xs);font-weight:500;text-align:start;transition:background-color .15s var(--v7-ease-out),color .15s var(--v7-ease-out)}
  .collapse-control:hover{background:var(--v7-brand-line);color:var(--v7-on-brand)}

  .account-strip{border-block-start:1px solid var(--v7-brand-line);padding-block:12px 2px;padding-inline:4px;margin-block-start:6px;display:flex;align-items:center;gap:10px;min-width:0}
  .avatar{width:34px;height:34px;border-radius:50%;display:grid;place-items:center;background:var(--v7-brand-deep);border:1px solid var(--v7-brand-line);color:var(--v7-mint);font-weight:650;font-size:var(--v7-text-xs);flex:none}
  .account-strip>div{min-width:0;display:grid;gap:2px}
  .account-strip strong{font-size:var(--v7-text-xs);font-weight:600;color:var(--v7-on-brand)}
  .account-strip small{max-width:128px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:var(--v7-text-xs);color:var(--v7-on-brand-muted)}
  .account-strip button{margin-inline-start:auto;display:grid;place-items:center;min-width:44px;min-height:44px;border:0;border-radius:var(--v7-radius-control);background:none;color:var(--v7-on-brand-muted);font:inherit;transition:background-color .15s var(--v7-ease-out),color .15s var(--v7-ease-out)}
  .account-strip button:hover{background:var(--v7-brand-line);color:var(--v7-on-brand)}

  .collapsed{padding-inline:10px}
  .collapsed .brand{padding:7px;margin-inline:auto}
  .collapsed :is(nav>a>span,.nav-caption,.workspace-switch>span,.collapse-control>span,.account-strip>div,.account-strip .avatar){display:none}
  .collapsed :is(nav>a,.workspace-switch,.collapse-control,.account-strip){justify-content:center;padding-inline:0}
  .collapsed .account-strip button{margin:0}

  .primary-sidebar :is(a,button):focus-visible{outline:3px solid var(--v7-mint);outline-offset:2px}
  .mobile-navigation{display:none}

  @media(max-width:850px){
    .primary-sidebar{display:none}
    .mobile-navigation{position:fixed;inset-block-end:0;inset-inline:0;display:flex;align-items:stretch;justify-content:space-around;padding-block:6px max(6px,env(safe-area-inset-bottom));padding-inline:8px;background:color-mix(in srgb,var(--v7-surface) 96%,transparent);border-block-start:1px solid var(--v7-line);z-index:60;gap:4px;backdrop-filter:blur(12px)}
    .mobile-navigation>a,.mobile-more>summary{position:relative;display:flex;flex:1;min-width:0;flex-direction:column;align-items:center;justify-content:center;gap:4px;color:var(--v7-muted);font-size:var(--v7-text-xs);font-weight:600;min-height:48px;padding-block:6px;padding-inline:4px;border-radius:var(--v7-radius-control);text-decoration:none;white-space:nowrap;list-style:none;cursor:pointer;transition:background-color .15s var(--v7-ease-out),color .15s var(--v7-ease-out)}
    .mobile-navigation>a.active,.mobile-more>summary.active{color:var(--v7-on-mint);background:var(--v7-mint-soft)}
    .mobile-navigation>a:focus-visible,.mobile-more>summary:focus-visible,.more-menu :is(a,button):focus-visible{outline:3px solid var(--v7-focus);outline-offset:2px}
    .mobile-more{flex:1;min-width:0}
    .mobile-more>summary::-webkit-details-marker{display:none}
    .mobile-more>summary .glyph{stroke-width:2.75}
    .more-menu{position:absolute;inset-block-end:calc(100% + 8px);inset-inline-end:12px;width:min(276px,calc(100vw - 24px));padding:8px;background:var(--v7-surface);border:1px solid var(--v7-line);border-radius:var(--v7-radius-panel);box-shadow:var(--v7-elevation-menu);display:grid;gap:2px}
    .more-divider{height:1px;background:var(--v7-line);margin-block:6px}
    .more-menu a,.more-menu button{display:flex;align-items:center;gap:12px;padding-block:10px;padding-inline:12px;min-height:44px;color:var(--v7-ink);text-decoration:none;background:none;border:0;border-radius:var(--v7-radius-control);font:inherit;font-size:var(--v7-text-sm);font-weight:500;text-align:start;transition:background-color .14s var(--v7-ease-out),color .14s var(--v7-ease-out)}
    .more-menu a.active{background:var(--v7-mint-soft);color:var(--v7-on-mint);font-weight:650}
    .more-menu a:hover,.more-menu button:hover{background:var(--v7-soft)}
  }
  @media(prefers-reduced-motion:reduce){.glyph,.brand,.workspace-switch,nav>a,.collapse-control,.account-strip button,.mobile-navigation>a,.mobile-more>summary,.more-menu a,.more-menu button{transition:none}.brand:hover{transform:none}}
</style>
