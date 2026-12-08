<script lang="ts">
  import { businessLabel } from './businessLabel';
  import { createEventDispatcher, onMount } from 'svelte';
  import { widgetStyles, brandPalettes, widgetTheme, isHexColour, appearancePresets, applyAppearancePreset, appearancePresetMatches } from './widgetAppearance';
  import type { Widget, ColourKey, PreviewTheme } from './widgetAppearance';
  export let widget: Widget;
  export let previewTheme: PreviewTheme = {};
  export let tenant: string;
  export let saving = false;
  export let canEdit = false;
  export let dirty = false;
  export let status = '';
  export let error = false;
  const dispatch = createEventDispatcher<{ save: void }>();
  const colourFields: { key: ColourKey; label: string; theme: 'accent' | 'background' | 'surface' | 'text' | 'bubble' }[] = [
    { key:'accent_color', label:'Brand accent', theme:'accent' }, { key:'background_color', label:'Chat background', theme:'background' },
    { key:'surface_color', label:'Header & fields', theme:'surface' }, { key:'text_color', label:'Message text', theme:'text' },
    { key:'bubble_color', label:'Customer bubble', theme:'bubble' }
  ];
  $: theme = widgetTheme(widget,previewTheme);
  // The preview is the real customer widget. Unsaved settings are sent to it so it
  // restyles immediately; it stores nothing and sends no messages.
  let previewFrame: HTMLIFrameElement | undefined;
  let previewReady = false;
  function sendPreview(current: Widget) {
    if (!previewReady || !previewFrame?.contentWindow) return;
    const { style, accent_color, background_color, surface_color, text_color, bubble_color,
            assistant_name, chat_title, greeting, avatar, company_logo_url } = current;
    previewFrame.contentWindow.postMessage({ type:'V7_WIDGET_PREVIEW', appearance:{ style, accent_color,
      background_color, surface_color, text_color, bubble_color, assistant_name, chat_title, greeting,
      avatar, company_logo_url } }, window.location.origin);
  }
  function previewMessage(event: MessageEvent) {
    if (event.origin !== window.location.origin || event.source !== previewFrame?.contentWindow
        || event.data?.type !== 'V7_WIDGET_PREVIEW_READY') return;
    previewReady = true; sendPreview(widget);
  }
  onMount(() => { window.addEventListener('message', previewMessage); return () => window.removeEventListener('message', previewMessage); });
  $: if (tenant) previewReady = false;
  $: sendPreview(widget);
  const asset = (url: string) => import.meta.env.DEV && url.startsWith('/') && !url.startsWith('//') ? '/api'+url : url;
  function setColour(key: ColourKey, value: string) { widget = { ...widget, [key]:value.toUpperCase() }; }
  function usePalette(palette: (typeof brandPalettes)[number]) { const { name, ...colours } = palette; widget = { ...widget, ...colours }; }
  function resetColours() { widget = { ...widget, accent_color:'#3EEA8C', background_color:'', surface_color:'', text_color:'', bubble_color:'' }; }
</script>

<section class="designer" aria-label="Widget appearance">
  <form on:submit|preventDefault={() => dispatch('save')}>
    <fieldset disabled={!canEdit || saving}>
      <div class="settings">
        <section class="panel">
          <header><div><span class="eyebrow">Brand identity</span><h2>Make it your business</h2><p>The name, welcome message and images customers see.</p></div></header>
          <div class="identity-grid">
            <label>Assistant name<input bind:value={widget.assistant_name} maxlength="80" placeholder="e.g. Alex" required /></label>
            <label>Chat title<input bind:value={widget.chat_title} maxlength="80" required /><small>A short description below the name.</small></label>
            <label class="full">Welcome message<textarea bind:value={widget.greeting} maxlength="240" rows="3" required></textarea></label>
            <label>Company logo URL<input bind:value={widget.company_logo_url} inputmode="url" placeholder="https://assets.yourcompany.com/logo.png" /><small>HTTPS image or a V7 image path. Used in the header and launcher.</small></label>
            <label>Assistant avatar URL<input bind:value={widget.avatar} inputmode="url" placeholder="https://assets.yourcompany.com/avatar.png" /><small>Leave blank for the default assistant icon.</small></label>
          </div>
        </section>
        <section class="panel">
          <header><div><span class="eyebrow">Layout & character</span><h2>Choose a style</h2><p>Ten layouts, from simple business chat to a distinctive brand experience.</p></div></header>
          <div class="appearance-presets" aria-label="Complete appearance presets">
            {#each appearancePresets as preset}
              <button type="button" class="appearance-preset" class:chosen={appearancePresetMatches(widget,preset)} aria-pressed={appearancePresetMatches(widget,preset)} on:click={() => widget = applyAppearancePreset(widget,preset)}>
                <span class="preset-swatches" aria-hidden="true"><i style:background={preset.settings.accent_color}></i><i style:background={preset.settings.surface_color}></i><i style:background={preset.settings.bubble_color}></i></span>
                <span><strong>{preset.name}</strong><small>{preset.description}</small></span>
                <span class="preset-action" aria-hidden="true">{appearancePresetMatches(widget,preset) ? 'Applied' : 'Apply design'}</span>
              </button>
            {/each}
          </div>
          <div class="style-grid">
            {#each widgetStyles as option}
              <label class="style-option" class:selected={widget.style === option.id}>
                <input type="radio" name="widget-style" value={option.id} bind:group={widget.style} />
                <span class="style-sample" data-style={option.id} style={'--sample-bg:'+option.palette.background+';--sample-panel:'+option.palette.surface+';--sample-field:'+option.palette.field+';--sample-bubble:'+option.palette.bubble+';--sample-accent:'+theme.accent+';--sample-radius:'+Math.min(14,option.radius)+'px'} aria-hidden="true"><span></span><i></i><b></b></span>
                <strong>{option.name}</strong><small>{option.description}</small>
              </label>
            {/each}
          </div>
        </section>
        <section class="panel">
          <header><div><span class="eyebrow">Brand palette</span><h2>Match your colours</h2><p>Start with a palette or use any six-digit hex colour.</p></div><button type="button" class="text-button" on:click={resetColours}>Use style defaults</button></header>
          <div class="palette-grid" aria-label="Starting colour palettes">
            {#each brandPalettes as palette}<button type="button" on:click={() => usePalette(palette)}><span class="palette-colours" aria-hidden="true"><i style:background={palette.accent_color}></i><i style:background={palette.background_color}></i><i style:background={palette.bubble_color}></i></span>{palette.name}</button>{/each}
          </div>
          <div class="colour-grid">
            {#each colourFields as field}
              <div class="colour-field">
                <label for={'colour-'+field.key}>{field.label}</label>
                <div class="colour-controls">
                  <input type="color" aria-label={field.label+' picker'} value={isHexColour(widget[field.key]) ? widget[field.key] : theme[field.theme]} on:input={(event) => setColour(field.key,event.currentTarget.value)} />
                  <input id={'colour-'+field.key} aria-label={field.label+' hex'} value={widget[field.key]} on:input={(event) => setColour(field.key,event.currentTarget.value)} placeholder={theme[field.theme].toUpperCase()} pattern={'#[0-9A-Fa-f]{6}'} maxlength="7" required={field.key === 'accent_color'} spellcheck="false" />
                  <button type="button" aria-label={'Reset '+field.label.toLowerCase()} title={'Reset '+field.label.toLowerCase()} on:click={() => setColour(field.key,field.key === 'accent_color' ? '#3EEA8C' : '')}>↺</button>
                </div>
              </div>
            {/each}
          </div>
          <p class="note">Blank optional colours use the style palette. Colours stay when you switch layouts. Text uses a readable dark or light alternative where your chosen colour has insufficient contrast.</p>
        </section>
      </div>
    </fieldset>
    <footer><div><strong>{dirty ? 'Unsaved changes' : 'Saved appearance'}</strong><p class:error role={error ? 'alert' : 'status'}>{status || (canEdit ? 'Save to apply this appearance to new widget loads.' : 'You have viewing access. Ask your owner to change widget settings.')}</p></div><button class="primary" type="submit" disabled={!canEdit || saving}>{saving ? 'Saving…' : 'Save widget'}</button></footer>
  </form>
  <aside class="preview-stage" aria-label="Widget appearance preview">
    <div class="preview-caption"><span class="eyebrow">Appearance preview</span><strong>{theme.style.name}</strong><span>{dirty ? 'Unsaved preview' : ($businessLabel || tenant)}</span></div>
    <iframe class="widget-preview" title="Live preview of your chat widget" bind:this={previewFrame}
      src={asset('/chat_ui?tenant='+encodeURIComponent(tenant)+'&embed=panel&preview=1')} loading="lazy"></iframe>
    <div class="launcher-preview" data-style={widget.style} style={'background:'+theme.launcherBackground+';color:'+theme.launcherText+';border-radius:'+theme.launcherRadius+'px;--launcher-accent:'+theme.accent}>{#if widget.company_logo_url}<img src={asset(widget.company_logo_url)} alt="" />{:else}<svg width="18" height="18" viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M20 12a8 8 0 0 1-8 8H4l-2 2V12a8 8 0 1 1 18 0Z" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"/></svg>{/if}<span>{widget.assistant_name || 'Chat with us'}</span></div>
    <p class="note">This is your real chat widget with the settings on this page, including changes you have not saved yet. It does not send messages here; use Test conversation to check real answers.</p>
    <a href={'/chat_ui?tenant='+encodeURIComponent(tenant)} target="_blank" rel="noopener noreferrer">Open saved customer widget ↗</a>
  </aside>
</section>

<style>
  .designer {display:grid;grid-template-columns:minmax(0,1.7fr) minmax(300px,1fr);gap:20px;align-items:start;color:var(--v7-ink,var(--v7-ink));min-width:0}
  form,fieldset,.settings {min-width:0} fieldset {margin:0;padding:0;border:0} .settings {display:grid;gap:18px}
  .panel {padding:22px;border:1px solid var(--v7-line,var(--v7-line));border-radius:var(--v7-radius-panel);background:var(--v7-surface);min-width:0}
  header {display:flex;justify-content:space-between;align-items:start;flex-wrap:wrap;gap:12px;margin-bottom:20px}
  header>div {flex:1 1 210px;min-width:0} h2 {margin:4px 0 6px;font-size:var(--v7-text-lg);letter-spacing:-.025em} p {margin:0;font-size:var(--v7-text-xs);line-height:1.6;color:var(--v7-muted,var(--v7-muted))}
  .eyebrow {font-size:var(--v7-text-xs);letter-spacing:.1em;text-transform:uppercase;color:var(--v7-accent,var(--v7-accent));font-weight:700}
  .identity-grid {display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:18px 14px} .full {grid-column:1/-1}
  label {display:grid;gap:7px;font-size:var(--v7-text-xs);font-weight:600;min-width:0} small {font-size:var(--v7-text-xs);line-height:1.5;font-weight:400;color:var(--v7-muted,var(--v7-muted))}
  input,textarea,button {box-sizing:border-box;font:inherit;max-width:100%;min-width:0;border:1px solid var(--v7-control-line,var(--v7-control-line));border-radius:var(--v7-radius-control);background:var(--v7-surface);color:var(--v7-ink,var(--v7-ink));font-size:var(--v7-text-xs)}
  input,textarea {width:100%;padding:10px 12px} input,button {min-height:44px} textarea {resize:vertical;line-height:1.6}
  button {cursor:pointer;padding:10px 14px;font-weight:600} button:hover:not(:disabled){border-color:var(--v7-accent,var(--v7-accent));background:var(--v7-soft,var(--v7-tint))} button:disabled {opacity:.6;cursor:default}
  :is(button,input,textarea,a):focus-visible {outline:3px solid var(--v7-focus,#81baa1);outline-offset:3px}
  .appearance-presets {margin-bottom:16px}.appearance-preset {display:flex;align-items:center;gap:12px;width:100%;padding:14px;text-align:start;background:#f7faf8}.appearance-preset.chosen {border-color:var(--v7-accent,var(--v7-accent))}.appearance-preset>span:nth-child(2) {flex:1;min-width:0}.appearance-preset strong,.appearance-preset small {display:block}.appearance-preset small {margin-top:4px}.preset-swatches {display:flex;flex:none}.preset-swatches i {width:18px;height:28px;border:1px solid #27332f20}.preset-swatches i:first-child {border-radius:5px 0 0 5px}.preset-swatches i:last-child {border-radius:0 5px 5px 0}.preset-action {font-size:var(--v7-text-xs);color:var(--v7-accent,var(--v7-accent));flex:none}
  .style-grid {display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:9px}.style-option {position:relative;padding:9px;border:1px solid var(--v7-line,var(--v7-line));border-radius:var(--v7-radius-control);gap:6px;cursor:pointer}
  .style-option.selected {border-color:var(--v7-accent,var(--v7-accent));box-shadow:0 0 0 1px var(--v7-accent,var(--v7-accent))}
  .style-option input {position:absolute;width:14px;height:14px;min-height:0;top:13px;right:13px;margin:0;accent-color:var(--v7-accent,var(--v7-accent))}.style-option strong {font-size:var(--v7-text-xs)}.style-option small {font-size:var(--v7-text-xs)}
  .style-sample {position:relative;display:block;height:60px;background:var(--sample-bg);border:1px solid #64716d44;border-radius:var(--sample-radius);overflow:hidden}.style-sample>span {display:block;height:18px;background:var(--sample-panel)}
  .style-sample i,.style-sample b {position:absolute;display:block;height:9px;border-radius:var(--v7-radius-control)}.style-sample i {top:26px;left:7px;width:45%;background:var(--sample-field)}.style-sample b {bottom:7px;right:7px;width:33%;background:var(--sample-accent)}
  .style-sample[data-style="bold"]>span {background:var(--sample-accent)}.style-sample[data-style="editorial"]>span {border-bottom:2px solid #a89f8f}.style-sample[data-style="daylight"]>span {box-shadow:inset 0 2px 0 var(--sample-accent)}.style-sample[data-style="neon"] {border-color:var(--sample-accent)}.style-sample[data-style="minimal"] i {box-shadow:inset 2px 0 0 var(--sample-accent);border-radius:2px}
  .palette-grid {display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px;margin-bottom:20px}.palette-grid button {display:flex;align-items:center;gap:8px;font-size:var(--v7-text-xs);padding:8px}
  .palette-colours {display:flex;flex:none}.palette-colours i {width:13px;height:20px;border:1px solid #172b2612}.palette-colours i:first-child {border-radius:4px 0 0 4px}.palette-colours i:last-child {border-radius:0 4px 4px 0}
  .colour-grid {display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px}.colour-field>label {margin-bottom:7px}.colour-controls {display:flex;gap:6px;min-width:0}.colour-controls input[type="color"] {width:44px;flex:none;padding:4px;cursor:pointer}.colour-controls input:not([type="color"]) {font-family:ui-monospace,monospace;flex:1;width:70px}.colour-controls button {width:34px;flex:none;padding:8px;font-size:var(--v7-text-lg)}
  .text-button {padding:6px 0;border:0;background:transparent;color:var(--v7-accent,var(--v7-accent));font-size:var(--v7-text-xs)}.note {margin-top:16px;font-size:var(--v7-text-xs)}
  footer {display:flex;justify-content:space-between;align-items:center;gap:18px;padding:18px 0}footer strong {font-size:var(--v7-text-xs)}footer p {margin-top:5px;font-size:var(--v7-text-xs)}.primary {flex:none;background:var(--v7-accent,var(--v7-accent));border-color:var(--v7-accent,var(--v7-accent));color:#fff}.primary:hover:not(:disabled){background:var(--v7-accent-hover,var(--v7-accent-hover));color:#fff}.error {color:var(--v7-danger)}
  .preview-stage {position:sticky;top:20px;padding:22px;border:1px solid var(--v7-line,var(--v7-line));border-radius:var(--v7-radius-panel);background:var(--v7-surface);box-shadow:var(--v7-card-shadow);min-width:0}.preview-caption {display:grid;gap:6px;margin-bottom:20px}.preview-caption strong {font-size:var(--v7-text-md)}.preview-caption>span:last-child {font-size:var(--v7-text-xs);color:var(--v7-muted,var(--v7-muted))}
  .widget-preview {display:block;width:100%;height:min(560px,70vh);border:1px solid var(--v7-line);border-radius:var(--v7-radius-panel);background:var(--v7-surface);box-shadow:var(--v7-card-shadow)}
  .launcher-preview {display:flex;align-items:center;gap:8px;width:fit-content;margin:16px 0 0 auto;max-width:100%;padding:10px 14px;border-radius:var(--v7-radius-panel);font-size:var(--v7-text-xs);font-weight:600;overflow-wrap:anywhere}
  .preview-stage a {display:inline-flex;align-items:center;min-height:44px;margin-top:8px;color:var(--v7-accent,var(--v7-accent));font-size:var(--v7-text-xs);text-underline-offset:3px}
  .launcher-preview img {width:24px;height:24px;object-fit:contain}.launcher-preview:is([data-style="daylight"],[data-style="minimal"],[data-style="studio"],[data-style="soft"]) {border:1px solid var(--launcher-accent)}.launcher-preview[data-style="editorial"] {font-family:Georgia,serif;border:1px solid #c9bba5}.launcher-preview[data-style="neon"] {border:1px solid var(--launcher-accent);box-shadow:0 0 12px var(--launcher-accent)}.launcher-preview[data-style="bold"] {border:2px solid var(--launcher-accent);box-shadow:4px 4px 0 #0f172a33}
  @media(max-width:1250px){.style-grid {grid-template-columns:repeat(3,minmax(0,1fr))}}@media(max-width:1050px){.designer {grid-template-columns:1fr}.preview-stage {position:static}.widget-preview {max-width:400px;margin:auto}.launcher-preview {margin-right:auto}.preview-stage>.note {max-width:440px}.style-grid {grid-template-columns:repeat(5,minmax(0,1fr))}}
  @media(max-width:600px){.panel,.preview-stage {padding:16px}.identity-grid,.colour-grid {grid-template-columns:1fr}.style-grid {grid-template-columns:repeat(2,minmax(0,1fr))}.palette-grid {grid-template-columns:repeat(2,minmax(0,1fr))}footer {align-items:start;flex-direction:column}.primary {width:100%}}
</style>
