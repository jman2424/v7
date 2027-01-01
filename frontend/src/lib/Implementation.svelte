<script lang="ts">
  import { businessLabel } from './businessLabel';
  import { t } from './i18n';
  import { onMount, onDestroy } from 'svelte';
  import { base } from './consoleBase';
  import {sectionHref} from './workspaceArchitecture';
  import {websiteApproval} from './widgetInstallation';
  export let tenant: string;
  export let apiPrefix = '';
  export let savedSetup:Setup|null=null;
  export let embedded=false;
  export let profileWebsite = '';
  export let originText = '';
  export let canEditWidget = false;
  export let widgetSaving = false;
  type Setup = { widget: { allowed_origins: string[] }; embed: { snippet: string; iframe_snippet: string; chat_url: string } };
  type Connection = { meta_configured: boolean; twilio_configured: boolean; ai_configured: boolean };
  const views = [{id:'install',label:'1. Install'}, {id:'test',label:'2. Test & launch'}, {id:'channels',label:'3. More channels'}, {id:'help',label:'Troubleshooting'}];
  const guides: Record<string, {name: string; steps: string[]; url?: string}> = {
    lovable: {name:'Lovable',steps:['Ask Lovable to add the floating-widget script below once in the shared application layout, so it loads on every public page.', 'Include the exact script and tenant values below. Ask it to reuse the existing widget when routes change, rather than creating another widget on each page.', 'Approve your published domain above, publish the website and check chat on more than one page. Preview and published addresses need separate approval.']},
    html: {name:'Custom website / HTML', steps:['Open the shared page layout or site-wide footer in your website editor.', 'Paste the floating-widget script once, immediately before the closing body tag. For a framework, use its supported client-side script loader in the shared layout.', 'Publish the site and test on the actual website address. Do not add the script separately on every client-side navigation.']},
    wordpress: {name:'WordPress', steps:['Use your site’s approved header/footer code tool to add the floating-widget script to the site-wide footer. A developer can add it through a child theme instead.', 'For a chat panel on one page, choose Embedded panel below and use a Custom HTML block that permits iframes.', 'WordPress.com requires a plugin-enabled plan for JavaScript and iframe code. If your plan strips the code, use the Direct chat link option.'], url:'https://wordpress.com/support/code/'},
    shopify: {name:'Shopify', steps:['Duplicate your theme before changing its code. In Online Store → Themes, open Edit code for the theme you want to use.', 'In layout/theme.liquid, paste the floating-widget script once before the closing body tag, then save.', 'Preview, then publish the theme. This installs the widget on the storefront, not checkout. Recheck the installation after theme updates.'], url:'https://help.shopify.com/en/manual/online-store/themes/customizing-themes/edit-code/edit-theme-code'},
    wix: {name:'Wix', steps:['For a floating widget, open Custom Code in your site dashboard and add the script to all pages at Body – end. Custom-code availability depends on your site setup.', 'For an inline chat panel, use an HTML iframe embed and the Embedded panel code below. A normal text box will not run the code.', 'Publish and test the real website, not only the editor preview. Approve the exact published domain in Website widget settings.'], url:'https://support.wix.com/en/article/embedding-custom-code-on-your-site'},
    squarespace: {name:'Squarespace', steps:['Open your site’s Code Injection settings and paste the floating-widget script in the Footer field.', 'Save and open the published site outside the editor. Code Injection depends on your plan.', 'If script injection is unavailable, add a normal website button using the Direct chat link below.'], url:'https://support.squarespace.com/hc/en-us/articles/205815908-Using-code-injection'}
  };
  let view = 'install';
  let platform = 'html';
  let format = 'floating';
  let fetched: Setup | null = null;
  let connection: Connection | null = null;
  let busy = false;
  let error = '';
  let copyStatus = '';
  let quickCopyStatus = '';
  let website = '';
  let originResult = '';
  let controller: AbortController | undefined;
  // The embedded form gets the latest confirmed setup from its parent's save response.
  $: data = savedSetup ?? fetched;
  $: approval = websiteApproval(profileWebsite, originText, data?.widget.allowed_origins ?? []);
  $: if (approval.changed || widgetSaving) quickCopyStatus = '';
  $: code = data ? format === 'floating' ? data.embed.snippet : format === 'panel' ? data.embed.iframe_snippet : data.embed.chat_url : '';
  $: if (format) copyStatus = '';
  onMount(() => { if (!savedSetup) void refresh(); });
  onDestroy(() => controller?.abort());

  async function refresh() {
    controller?.abort();
    const request = new AbortController();
    controller = request;
    busy = true; error = ''; fetched = null; connection = null; originResult = ''; copyStatus = '';
    const timeout = setTimeout(() => request.abort(), 20000);
    try {
      const query = '?tenant=' + encodeURIComponent(tenant);
      const [widget, integrations] = await Promise.all([
        fetch(apiPrefix + '/admin/api/widget' + query, {credentials:'same-origin', signal:request.signal}),
        fetch(apiPrefix + '/admin/api/integrations' + query, {credentials:'same-origin', signal:request.signal})
      ]);
      if (!widget.ok || !integrations.ok) throw new Error(widget.status === 401 || integrations.status === 401 ? 'Your session expired. Sign in again.' : 'Could not load the saved setup. Try refreshing.');
      const [setup, status] = await Promise.all([widget.json(), integrations.json()]);
      if (controller === request && !request.signal.aborted) { fetched = setup; connection = status; }
    } catch (failure) {
      if (controller === request) error = request.signal.aborted ? 'Loading timed out. Try refreshing.' : failure instanceof Error ? failure.message : 'Unable to load setup.';
    } finally { clearTimeout(timeout); if (controller === request) busy = false; }
  }

  async function copy(quick = false) {
    const content = quick ? data?.embed.snippet : code;
    if (!content || (quick && (widgetSaving || approval.changed || !data?.widget.allowed_origins.length))) return;
    let message = '';
    try {
      await navigator.clipboard.writeText(content);
      message = quick ? 'Copied. Paste the script once in your website footer, publish and test the chat.' :
        format === 'link' ? 'Chat link copied.' : 'Installation code copied.';
    } catch {
      message = quick ? 'Copy is unavailable. Select the floating chat button code in step 3 and copy it manually.' :
        'Copy is unavailable in this browser. Select the text below and copy it manually.';
    }
    if (quick) quickCopyStatus = message;
    else copyStatus = message;
  }

  function checkOrigin() {
    try {
      const url = new URL(website.trim());
      if (!['https:', 'http:'].includes(url.protocol) || url.username || url.password) throw new Error();
      const approved = data?.widget.allowed_origins.some(origin => { try { return new URL(origin).origin === url.origin; } catch { return false; } });
      originResult = approved ? `${url.origin} is on this company’s approved list. Now test the widget on the published site.` : `${url.origin} needs approval. Add this exact address under Install and save your changes.`;
    } catch { originResult = 'Enter a full website address, for example https://www.yourcompany.com.'; }
  }
</script>

<section class="implementation" aria-label="Implementation guide">
  <div class="intro"><div><p class="eyebrow">Website setup</p><h2>Connect your agent to your website</h2><p>Set up chat for <strong>{$businessLabel || tenant}</strong>, then check the experience before sharing it with customers.</p></div>{#if !savedSetup}<button on:click={refresh} disabled={busy}>Refresh setup</button>{/if}</div>
  {#if !embedded}<nav aria-label="Implementation steps">{#each views as item}<button class:active={view === item.id} aria-pressed={view === item.id} on:click={() => view = item.id}>{item.label}</button>{/each}</nav>{/if}
  {#if busy}<p class="loading" role="status"><span class="loading-indicator" aria-hidden="true"></span>Loading saved setup…</p>{/if}
  {#if error}<p class="error" role="alert">{error}</p>{/if}
  {#if data}
  <div class="steps" class:embedded>
    {#if view === 'install'||embedded}
      <article class="panel" class:wide={embedded} class:compact={embedded}><div class="panel-heading"><span class="step-number" aria-hidden="true">01</span><h3>Start with your business information</h3></div><p>Add your products or services, prices, FAQs and contact details before launch. The agent uses the saved information for this company; website installation does not automatically import your website or shop inventory.</p><div class="links"><a href={sectionHref(base,'profile',tenant)}>{$t("Business profile")}</a><a href={sectionHref(base,'catalog',tenant)}>Products &amp; services</a><a href={sectionHref(base,'agent',tenant)}>{$t("Agent playbook")}</a></div></article>
      {#if embedded}
        <article class="panel">
          <div class="panel-heading"><span class="step-number" aria-hidden="true">02</span><h3>Approve your websites</h3></div>
          <p>Only approved addresses can show your chat. Add addresses with and without “www” separately if you use both.</p>
          {#if canEditWidget && approval.canAdd}
            <div class="suggestion">
              <span>{$t('Business profile')}</span>
              <code>{approval.origin}</code>
              <button type="button" disabled={widgetSaving} on:click={() => originText = approval.proposed}>Add to list</button>
            </div>
          {/if}
          <slot name="approve" />
          {#if canEditWidget && approval.changed}
            <p class="hint" role="status">Review the list and save to update which websites can show the chat.</p>
          {:else if data.widget.allowed_origins.length && data.embed.snippet}
            <div class="quick-copy">
              <span>{data.widget.allowed_origins.length === 1 ? '1 website approved' : data.widget.allowed_origins.length+' websites approved'}</span>
              <button class="primary" type="button" disabled={widgetSaving} on:click={() => copy(true)}>Copy floating widget code</button>
            </div>
            {#if quickCopyStatus}<p class="result" role="status">{quickCopyStatus}</p>{/if}
          {/if}
        </article>
        <div class="slot-cell"><slot name="settings" /></div>
      {:else}<article class="panel"><div class="heading"><div class="panel-heading"><span class="step-number" aria-hidden="true">02</span><h3>Approve your website</h3></div><a href={sectionHref(base,'implementation',tenant)} data-sveltekit-reload>Open website installation</a></div><p>Approve each exact website address that will host the chat. Addresses with and without “www” are different; include both if customers use both.</p>
        <div class="origins">{#each data.widget.allowed_origins as origin}<code>{origin}</code>{:else}<p class="notice">No websites approved yet. Add your website before installing an embedded chat.</p>{/each}</div>
        <form on:submit|preventDefault={checkOrigin}><label for="setup-site">Check a website address<input id="setup-site" type="url" bind:value={website} placeholder="https://www.yourcompany.com" required /></label><button type="submit">Check approval</button></form>
        <p class="hint">This checks the saved domain list only. It does not scan or verify installation on your website.</p>{#if originResult}<p class="result" role="status">{originResult}</p>{/if}
      </article>{/if}
      <article class="panel wide"><div class="panel-heading"><span class="step-number" aria-hidden="true">03</span><h3>Add the chat</h3></div><div class="chat-columns"><div><label class="platform-picker">Website platform<select bind:value={platform}>{#each Object.entries(guides) as [key, guide]}<option value={key}>{guide.name}</option>{/each}</select></label>
        <ol>{#each guides[platform].steps as step}<li>{step}</li>{/each}</ol>
        {#if guides[platform].url}<a href={guides[platform].url} target="_blank" rel="noreferrer">Official {guides[platform].name} instructions ↗</a>{/if}</div>
        <div><div class="code-tools"><label>Installation type<select bind:value={format}><option value="floating">Floating chat button</option><option value="panel">Embedded panel</option><option value="link">Direct chat link</option></select></label><button class="primary" type="button" disabled={!code} on:click={() => copy()}>{format === 'link' ? 'Copy link' : 'Copy code'}</button></div>
        <label>{format === 'link' ? 'Public customer chat link' : 'Company installation code'}<textarea readonly value={code} rows={format === 'panel' ? 5 : 3} spellcheck="false"></textarea></label>
        {#if copyStatus}<p class="result" role="status">{copyStatus}</p>{/if}
        <p class="hint">{format === 'floating' ? 'Adds a floating button. Install it once per page.' : format === 'panel' ? 'Place this in an HTML area where the chat should appear. Adjust the height to fit your page.' : 'Use this as the destination of a website button, or share it with customers. No script installation is needed.'} The code contains a public company identifier, never an API key.</p></div></div>
      </article>
    {/if}
    {#if view === 'test'||embedded}
      <article class="panel"><div class="panel-heading"><span class="step-number" aria-hidden="true">{embedded?'04':'01'}</span><h3>Test the agent’s answers</h3></div><p>Use Website widget → Test conversation for private setup conversations. These do not create sales leads, but AI calls still appear in API usage.</p><ul><li>Ask about a product or service, then ask a follow-up price question.</li><li>Check your hours, locations, policies and delivery conditions where relevant.</li><li>Ask something you have not configured. The agent should ask for clarification or offer human help rather than invent details.</li><li>Try typing and speech in a supported browser.</li></ul><a class="primary" href={sectionHref(base,'test',tenant)} data-sveltekit-reload>Open Test conversation</a></article>
      <article class="panel"><div class="panel-heading"><span class="step-number" aria-hidden="true">{embedded?'05':'02'}</span><h3>Check the published website</h3></div><ol><li>Open your published website on desktop and mobile. Check that the chat fits without covering essential controls.</li><li>Open and close the widget, send a sample message and check the company name and reply.</li><li>Confirm the expected conversation appears in Conversations. Public chat tests count as customer activity.</li><li>Verify your human contact path. A quote or booking request is not a confirmed booking or payment unless you have connected that workflow.</li></ol><div class="links"><a href={data.embed.chat_url} target="_blank" rel="noreferrer">Open public chat ↗</a><a href={sectionHref(base,'conversations',tenant)}>{$t("Conversations")}</a><a href={sectionHref(base,'faqs',tenant)}>Update answers</a></div></article>
    {/if}
    {#if view === 'channels'&&!embedded && connection}
      <article class="panel"><h3>Website and AI</h3><p>Website installation is independent of WhatsApp. {connection.ai_configured ? 'An AI provider key is configured; use Test agent to verify responses.' : 'An AI provider key is not configured. Saved-data responses can still work; ask the platform operator to enable AI planning when needed.'}</p><p class="hint">Configuration status is not a live provider connection test.</p><a href={sectionHref(base,'integrations',tenant)}>Open integration settings</a></article>
      <article class="panel"><h3>WhatsApp setup</h3><p>Follow the guided setup for your business number, Meta or Twilio connection, costs and first message test. Every plan includes website chat and WhatsApp. Phone numbers are not included; number rental, purchase and provider messaging fees are separate from V7. Paid AI processing uses AI credit. Current paid plans include monthly AI credit, and extra credit can be bought if you need more.</p><p>{connection.meta_configured ? 'Meta credentials are configured locally for this company.' : connection.twilio_configured ? 'Twilio credentials are configured locally for this company.' : 'WhatsApp is awaiting setup. You can launch website chat first.'}</p><a class="primary" href={sectionHref(base,'whatsapp-qr',tenant)}>Open WhatsApp setup</a><p class="hint">Provider credentials stay on the server. The guided setup also creates customer chat links and QR codes after your number is ready.</p></article>
      <article class="panel"><h3>Bookings, payments and live inventory</h3><p>The agent can explain saved information and collect enquiries. Automatic bookings, payments and inventory updates need their own connected systems and validation. Adding the widget does not enable these integrations by itself.</p></article>
    {/if}
    {#if view==='help'||embedded}
      <article class="panel wide"><h3>Common setup problems</h3><div class="questions">
        <details><summary>The chat does not appear</summary><p>Check that the code is on the published site, not only in the editor. Use a code-injection area that allows scripts, then clear your site cache. If scripts are unavailable, use a Direct chat link. Some website builders restrict custom code by plan.</p></details>
        <details><summary>The frame is blocked or says Forbidden</summary><p>Check the exact website origin, including https, www and any subdomain. Add it in Website widget settings and save. Your website’s security policy must also allow the V7 host for scripts and frames; ask your developer to add that host without disabling the policy.</p></details>
        <details><summary>The agent uses the wrong company or old information</summary><p>Copy fresh installation code while the correct company is selected. Save your business changes, start a new Test agent conversation and reload the widget. Widget branding may be cached for up to five minutes. Each company needs its own code.</p></details>
        <details><summary>The microphone does not work</summary><p>Use HTTPS and a browser that supports dictation, then allow microphone access when you choose to speak. Embedded speech also depends on the host website’s permissions policy. Typing remains available.</p></details>
        <details><summary>Replies are slow or fail</summary><p>Check Errors &amp; health and retry once. The platform operator should check provider configuration, limits and hosting. A sleeping free hosting instance may take time to start.</p></details>
        <details><summary>There are two chat buttons</summary><p>Remove the extra installation from your theme or code tool. Install one floating widget per company per page. An inline panel and a floating widget are separate installations.</p></details>
        <details><summary>How do I remove the widget?</summary><p>Remove the script or iframe from the website and republish. Remove an unused website from Approved website origins as well. This does not delete the company’s saved conversations.</p></details>
        </div><div class="links"><a href={sectionHref(base,'website',tenant)} data-sveltekit-reload>Website widget settings</a><a href={sectionHref(base,'errors',tenant)}>{$t("Errors & health")}</a></div>
      </article>
    {/if}
  </div>
  {/if}
</section>

<style>
  .implementation { display:grid; gap:20px; min-width:0; color:var(--v7-ink, var(--v7-ink)); overflow-wrap:anywhere; }
  .intro, .heading, .panel-heading, .code-tools, form, .links, nav { display:flex; flex-wrap:wrap; align-items:center; gap:12px; }
  .intro, .heading { justify-content:space-between; }
  .intro > div { flex:1 1 320px; min-width:0; }
  .intro p { margin-bottom:0; }
  .intro .eyebrow { margin:0 0 8px; color:var(--v7-link); font-size:var(--v7-text-xs); font-weight:700; text-transform:uppercase; letter-spacing:.08em; }
  h2, h3 { margin:0; color:var(--v7-ink, var(--v7-ink)); font-weight:650; }
  h2 { font-size:var(--v7-text-xl); letter-spacing:-.025em; }
  h3 { font-size:var(--v7-text-lg); letter-spacing:-.015em; }
  p, li { font-size:var(--v7-text-sm); line-height:1.7; color:var(--v7-muted, var(--v7-muted)); }
  p { margin:12px 0; }
  .steps { display:grid; gap:20px; min-width:0; }
  .steps.embedded { grid-template-columns:repeat(2,minmax(0,1fr)); align-items:stretch; }
  .steps.embedded .wide { grid-column:1 / -1; }
  .steps.embedded .panel { display:flex; flex-direction:column; }
  .steps.embedded .compact { display:grid; grid-template-columns:minmax(0,1fr) auto; column-gap:32px; align-items:center; }
  .steps.embedded .compact > .links { grid-column:2; grid-row:1 / span 2; margin:0; }
  .steps.embedded .compact > p { margin-bottom:0; }
  .steps.embedded .questions { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); column-gap:32px; align-items:start; margin-top:8px; }
  .steps.embedded .questions details:first-of-type { margin-top:0; }
  .slot-cell { display:grid; min-width:0; }
  .slot-cell > :global(*) { margin:0; }
  .slot-cell > :global(.limit) { padding:24px; }
  .steps.embedded .panel > .primary { align-self:flex-start; }
  .chat-columns { display:grid; grid-template-columns:minmax(0,1fr) minmax(0,1.15fr); gap:12px 32px; align-items:start; }
  .chat-columns .code-tools { margin-top:20px; padding-top:0; border-top:0; }
  .panel { min-width:0; padding:24px; border:1px solid var(--v7-line, var(--v7-line)); background:var(--v7-surface, #fff); border-radius:var(--v7-radius-panel); }
  .panel > p:last-child { margin-bottom:0; }
  .panel-heading { flex-wrap:nowrap; gap:12px; }
  .step-number { display:grid; place-items:center; flex-shrink:0; width:32px; height:32px; border-radius:var(--v7-radius-pill); background:var(--v7-mint-soft); border:1px solid var(--v7-mint-line); color:var(--v7-on-mint); font-size:var(--v7-text-xs); font-weight:700; font-variant-numeric:tabular-nums; }
  button, select, input, textarea { box-sizing:border-box; max-width:100%; border:1px solid var(--v7-control-line); border-radius:var(--v7-radius-control); background:var(--v7-surface); color:var(--v7-ink); padding-block:10px; padding-inline:12px; font:inherit; font-size:var(--v7-text-sm); }
  button, select, input { min-height:44px; }
  button { cursor:pointer; font-weight:600; }
  button:disabled { opacity:.58; cursor:default; }
  button:hover:not(:disabled) { background:var(--v7-soft); border-color:var(--v7-accent); }
  button.active, .primary { background:var(--v7-accent); border-color:var(--v7-accent); color:#fff; }
  button.active:hover:not(:disabled), .primary:hover:not(:disabled) { background:color-mix(in srgb,var(--v7-accent) 84%,var(--v7-brand-deep)); border-color:color-mix(in srgb,var(--v7-accent) 84%,var(--v7-brand-deep)); }
  a { color:var(--v7-link); font-size:var(--v7-text-sm); font-weight:500; text-underline-offset:.2em; }
  .primary { display:inline-flex; align-items:center; justify-content:center; min-height:44px; padding-block:10px; padding-inline:16px; border:1px solid var(--v7-accent); border-radius:var(--v7-radius-control); font-weight:600; text-decoration:none; }
  label { display:grid; gap:8px; font-size:var(--v7-text-sm); font-weight:600; min-width:0; }
  form { align-items:end; padding:16px; border:1px solid var(--v7-line); border-radius:var(--v7-radius-control); background:var(--v7-canvas); }
  form label { flex:1 1 260px; }
  .platform-picker { max-width:380px; margin-block-start:20px; }
  textarea { width:100%; min-width:0; font-family:var(--v7-font-mono); font-size:var(--v7-text-xs); resize:vertical; overflow-wrap:anywhere; background:var(--v7-canvas); line-height:1.75; padding:14px; }
  .code-tools { align-items:end; margin-block:24px 16px; padding-block-start:20px; border-block-start:1px solid var(--v7-line); }
  .code-tools label { flex:1 1 220px; }
  .origins { display:flex; gap:8px; flex-wrap:wrap; margin-block:18px; }
  .suggestion, .quick-copy { display:flex; align-items:center; flex-wrap:wrap; gap:8px; font-size:var(--v7-text-sm); }
  .suggestion { margin-bottom:16px; }
  .suggestion code { min-width:0; }
  .quick-copy { margin-top:16px; justify-content:space-between; }
  code { max-width:100%; border:1px solid var(--v7-line); background:var(--v7-canvas); padding-block:7px; padding-inline:10px; border-radius:var(--v7-radius-control); font-size:var(--v7-text-xs); color:var(--v7-ink); }
  .hint { font-size:var(--v7-text-xs); }
  .notice { width:100%; margin:0; padding-block:12px; padding-inline:14px; border:1px solid var(--v7-line); border-radius:var(--v7-radius-control); background:var(--v7-canvas); font-size:var(--v7-text-sm); }
  .result { padding-block:12px; padding-inline:14px; border:1px solid var(--v7-mint-line); border-radius:var(--v7-radius-control); background:var(--v7-mint-soft); font-size:var(--v7-text-sm); font-weight:500; color:var(--v7-on-mint); }
  .error { padding:14px 16px; margin:0; border:1px solid var(--v7-danger-line); border-radius:var(--v7-radius-control); background:var(--v7-danger-soft); color:var(--v7-danger); font-size:var(--v7-text-sm); }
  .loading { display:flex; align-items:center; gap:10px; padding:18px; margin:0; border:1px solid var(--v7-line, var(--v7-line)); border-radius:var(--v7-radius-panel); background:var(--v7-surface, #fff); font-size:var(--v7-text-sm); }
  .loading-indicator { width:14px; height:14px; border:2px solid var(--v7-tint-line); border-top-color:var(--v7-accent, var(--v7-accent)); border-radius:50%; animation:setup-spin .8s linear infinite; }
  ol, ul { margin:16px 0; padding-inline-start:22px; }
  li { padding:5px 0 5px 6px; }
  li::marker { color:var(--v7-link); font-size:var(--v7-text-xs); font-weight:600; }
  details { border-bottom:1px solid var(--v7-line, var(--v7-line)); padding:4px 0; }
  details:first-of-type { margin-top:16px; }
  summary { min-height:44px; padding:12px 0; cursor:pointer; font-size:var(--v7-text-sm); font-weight:600; line-height:1.6; }
  details p { margin:0 0 16px; max-width:84ch; }
  .links { margin-top:18px; gap:8px; }
  .links a, .heading > a { display:inline-flex; align-items:center; min-height:40px; padding:8px 12px; border:1px solid var(--v7-line, var(--v7-line)); border-radius:var(--v7-radius-control); background:var(--v7-surface, #fff); text-decoration:none; }
  .links a:hover, .heading > a:hover { background:var(--v7-soft, var(--v7-tint)); border-color:var(--v7-tint-line); }
  nav { padding:6px; background:var(--v7-surface, #fff); border:1px solid var(--v7-line, var(--v7-line)); border-radius:var(--v7-radius-panel); gap:6px; }
  nav button { flex:1 1 auto; }
  nav button:not(.active) { border-color:transparent; background:transparent; color:var(--v7-muted, var(--v7-muted)); }
  nav button:not(.active):hover { background:var(--v7-canvas, var(--v7-canvas)); color:var(--v7-ink, var(--v7-ink)); }
  :is(button, a, input, textarea, select, summary):focus-visible { outline:3px solid var(--v7-focus); outline-offset:3px; }
  @keyframes setup-spin { to { transform:rotate(360deg); } }
  @media (prefers-reduced-motion:reduce) { .loading-indicator { animation:none; } }
  @media (max-width:1180px) { .steps.embedded, .chat-columns, .steps.embedded .questions { grid-template-columns:minmax(0,1fr); } .steps.embedded .compact { display:flex; } .steps.embedded .compact > .links { margin-top:18px; } .chat-columns .code-tools { margin-top:8px; padding-top:20px; border-top:1px solid var(--v7-line, var(--v7-line)); } }
  @media (max-width:600px) { .implementation { gap:16px; } .panel { padding:18px; } .intro > button { width:100%; } nav button { flex:1 1 130px; } form { padding:12px; } form > button { width:100%; } .code-tools > button { width:100%; } .platform-picker { max-width:none; } }
</style>
