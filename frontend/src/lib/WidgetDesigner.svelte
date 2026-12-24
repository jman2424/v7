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

  type CustomizerTab = 'style' | 'colours' | 'identity';
  type BackdropMode = 'light' | 'soft' | 'dark';
  let activeTab: CustomizerTab = 'style';
  let backdrop: BackdropMode = 'soft';

  const colourFields: { key: ColourKey; label: string; hint: string; theme: 'accent' | 'background' | 'surface' | 'text' | 'bubble' }[] = [
    { key: 'accent_color', label: 'Brand accent', hint: 'Primary button & active states', theme: 'accent' },
    { key: 'background_color', label: 'Chat background', hint: 'Conversation canvas', theme: 'background' },
    { key: 'surface_color', label: 'Header & fields', hint: 'Top bar and input box', theme: 'surface' },
    { key: 'text_color', label: 'Message text', hint: 'Readable body copy', theme: 'text' },
    { key: 'bubble_color', label: 'Customer bubble', hint: 'Visitor message tint', theme: 'bubble' }
  ];

  $: theme = widgetTheme(widget, previewTheme);
  function hexLuminance(value: string): number {
    if (!/^#[0-9a-fA-F]{6}$/.test(value || '')) return 0.5;
    const r = parseInt(value.slice(1, 3), 16) / 255;
    const g = parseInt(value.slice(3, 5), 16) / 255;
    const b = parseInt(value.slice(5, 7), 16) / 255;
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  }
  $: baseScheme = hexLuminance(theme.surface) > 0.45 ? 'light' : 'dark';
  $: previewHostTheme = backdrop === 'dark' ? 'dark' : 'light';
  $: previewScheme = widget.dynamic_theme ? previewHostTheme : baseScheme;
  $: previewLauncherBg = (widget.dynamic_theme && previewHostTheme !== baseScheme)
    ? (previewHostTheme === 'dark' ? '#16201C' : '#FFFFFF')
    : theme.launcherBackground;
  $: previewLauncherText = (widget.dynamic_theme && previewHostTheme !== baseScheme)
    ? (previewHostTheme === 'dark' ? '#F1F6F3' : '#172B26')
    : theme.launcherText;
  $: previewBg = (widget.dynamic_theme && previewHostTheme !== baseScheme)
    ? (previewHostTheme === 'dark' ? '#0E1311' : '#F4F6F5')
    : theme.background;
  let previewFrame: HTMLIFrameElement | undefined;
  let previewReady = false;

  function sendPreview(current: Widget, currentBackdrop: BackdropMode = backdrop) {
    if (!previewReady || !previewFrame?.contentWindow) return;
    const {
      style, accent_color, background_color, surface_color, text_color, bubble_color,
      assistant_name, chat_title, greeting, avatar, company_logo_url, dynamic_theme
    } = current;
    previewFrame.contentWindow.postMessage({
      type: 'V7_WIDGET_PREVIEW',
      hostTheme: currentBackdrop === 'dark' ? 'dark' : 'light',
      appearance: {
        style, accent_color, background_color, surface_color, text_color, bubble_color,
        assistant_name, chat_title, greeting, avatar, company_logo_url,
        dynamic_theme: Boolean(dynamic_theme)
      }
    }, window.location.origin);
  }

  function previewMessage(event: MessageEvent) {
    if (event.origin !== window.location.origin || event.source !== previewFrame?.contentWindow
        || event.data?.type !== 'V7_WIDGET_PREVIEW_READY') return;
    previewReady = true;
    sendPreview(widget, backdrop);
  }

  onMount(() => {
    window.addEventListener('message', previewMessage);
    return () => window.removeEventListener('message', previewMessage);
  });

  $: if (tenant) previewReady = false;
  $: sendPreview(widget, backdrop);

  const asset = (url: string) => import.meta.env.DEV && url.startsWith('/') && !url.startsWith('//') ? '/api' + url : url;
  function setColour(key: ColourKey, value: string) { widget = { ...widget, [key]: value.toUpperCase() }; }
  function usePalette(palette: (typeof brandPalettes)[number]) { const { name, ...colours } = palette; widget = { ...widget, ...colours }; }
  function resetColours() { widget = { ...widget, accent_color: '#3EEA8C', background_color: '', surface_color: '', text_color: '', bubble_color: '' }; }
  function paletteMatches(palette: (typeof brandPalettes)[number]): boolean {
    return widget.accent_color?.toUpperCase() === palette.accent_color.toUpperCase()
      && (widget.background_color || '').toUpperCase() === (palette.background_color || '').toUpperCase();
  }
</script>

<section class="designer" aria-label="Widget appearance">
  <form on:submit|preventDefault={() => dispatch('save')}>
    <div class="studio-tabs" role="tablist" aria-label="Widget customization sections">
      <button type="button" role="tab" aria-selected={activeTab === 'style'} class:active={activeTab === 'style'} on:click={() => (activeTab = 'style')}>
        <svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/></svg>
        <span>Style &amp; layout</span>
      </button>
      <button type="button" role="tab" aria-selected={activeTab === 'colours'} class:active={activeTab === 'colours'} on:click={() => (activeTab = 'colours')}>
        <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9"/><circle cx="9.5" cy="9.5" r="1.3"/><circle cx="14.5" cy="9.5" r="1.3"/><circle cx="9" cy="14" r="1.3"/></svg>
        <span>Colours</span>
      </button>
      <button type="button" role="tab" aria-selected={activeTab === 'identity'} class:active={activeTab === 'identity'} on:click={() => (activeTab = 'identity')}>
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/></svg>
        <span>Identity &amp; copy</span>
      </button>
    </div>

    <fieldset disabled={!canEdit || saving}>
      <div class="settings">
        <section class="panel tab-pane" role="tabpanel" hidden={activeTab !== 'style'}>
            <header>
              <div>
                <h2>Choose a style</h2>
                <p>Pick a complete preset or choose one of ten layouts. Your preview updates live.</p>
              </div>
            </header>

            {#if appearancePresets.length}
              <div class="appearance-presets" aria-label="Complete appearance presets">
                {#each appearancePresets as preset}
                  {@const active = appearancePresetMatches(widget, preset)}
                  <button type="button" class="appearance-preset" class:chosen={active} aria-pressed={active} on:click={() => (widget = applyAppearancePreset(widget, preset))}>
                    <span class="preset-swatches" aria-hidden="true">
                      <i style:background={preset.settings.accent_color}></i>
                      <i style:background={preset.settings.surface_color}></i>
                      <i style:background={preset.settings.bubble_color}></i>
                    </span>
                    <span class="preset-copy">
                      <strong>{preset.name}</strong>
                      <small>{preset.description}</small>
                    </span>
                    <span class="preset-pill" class:applied={active}>{active ? 'Applied ✓' : 'Apply'}</span>
                  </button>
                {/each}
              </div>
            {/if}

            <label class="dynamic-mode-card" class:enabled={Boolean(widget.dynamic_theme)}>
              <div class="dynamic-mode-copy">
                <div class="dynamic-mode-heading">
                  <strong>Dynamic dark/light mode</strong>
                  <span class="dynamic-pill" class:on={Boolean(widget.dynamic_theme)}>
                    {widget.dynamic_theme ? 'On · Adapts to site & visitor' : 'Off · Fixed colours'}
                  </span>
                </div>
                <small>
                  Automatically adapt chat surfaces between light and dark to match your website’s theme toggle or each visitor’s system dark mode while keeping your brand accent and style.
                  {#if widget.dynamic_theme}Switch the preview backdrop between Light and Dark to test both.{/if}
                </small>
              </div>
              <span class="switch-control">
                <input
                  type="checkbox"
                  role="switch"
                  aria-label="Dynamic dark and light mode"
                  bind:checked={widget.dynamic_theme}
                />
                <span class="switch-track" aria-hidden="true"><span class="switch-thumb"></span></span>
              </span>
            </label>

            <div class="style-grid" role="radiogroup" aria-label="Widget layout styles">
              {#each widgetStyles as option}
                {@const selected = widget.style === option.id}
                <label class="style-option" class:selected>
                  <input class="sr-radio" type="radio" name="widget-style" value={option.id} bind:group={widget.style} />
                  <span
                    class="style-sample"
                    data-style={option.id}
                    style={'--sample-bg:' + option.palette.background + ';--sample-panel:' + option.palette.surface + ';--sample-field:' + option.palette.field + ';--sample-bubble:' + option.palette.bubble + ';--sample-accent:' + theme.accent + ';--sample-radius:' + Math.min(14, option.radius) + 'px'}
                    aria-hidden="true"
                  >
                    <span class="sample-head"></span>
                    <i class="sample-in"></i>
                    <b class="sample-out"></b>
                  </span>
                  <div class="style-meta">
                    <div>
                      <strong>{option.name}</strong>
                      <small>{option.description}</small>
                    </div>
                    {#if selected}
                      <span class="selected-mark" aria-hidden="true">✓</span>
                    {/if}
                  </div>
                </label>
              {/each}
            </div>
          </section>
        <section class="panel tab-pane" role="tabpanel" hidden={activeTab !== 'colours'}>
            <header>
              <div>
                <h2>Match your colours</h2>
                <p>Start with a curated brand palette or fine-tune any hex colour.</p>
              </div>
              <button type="button" class="text-button" on:click={resetColours}>Reset to style defaults</button>
            </header>

            <div class="palette-grid" aria-label="Starting colour palettes">
              {#each brandPalettes as palette}
                <button type="button" class="palette-btn" class:chosen={paletteMatches(palette)} on:click={() => usePalette(palette)}>
                  <span class="palette-colours" aria-hidden="true">
                    <i style:background={palette.accent_color}></i>
                    <i style:background={palette.background_color}></i>
                    <i style:background={palette.bubble_color}></i>
                  </span>
                  <span>{palette.name}</span>
                </button>
              {/each}
            </div>

            <div class="colour-grid">
              {#each colourFields as field}
                <div class="colour-field">
                  <div class="colour-label-row">
                    <label for={'colour-' + field.key}>{field.label}</label>
                    <small>{field.hint}</small>
                  </div>
                  <div class="colour-controls">
                    <input
                      type="color"
                      aria-label={field.label + ' picker'}
                      value={isHexColour(widget[field.key]) ? widget[field.key] : theme[field.theme]}
                      on:input={(event) => setColour(field.key, event.currentTarget.value)}
                    />
                    <input
                      id={'colour-' + field.key}
                      aria-label={field.label + ' hex'}
                      value={widget[field.key]}
                      on:input={(event) => setColour(field.key, event.currentTarget.value)}
                      placeholder={theme[field.theme].toUpperCase()}
                      pattern={'#[0-9A-Fa-f]{6}'}
                      maxlength="7"
                      required={field.key === 'accent_color'}
                      spellcheck="false"
                    />
                    <button
                      type="button"
                      class="reset-swatch"
                      aria-label={'Reset ' + field.label.toLowerCase()}
                      title={'Reset ' + field.label.toLowerCase()}
                      on:click={() => setColour(field.key, field.key === 'accent_color' ? '#3EEA8C' : '')}
                    >
                      <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 12a9 9 0 1 0 3-6.7L3 8m0-5v5h5"/></svg>
                    </button>
                  </div>
                </div>
              {/each}
            </div>
            <p class="note">Blank optional colours follow the style palette. Text automatically uses a readable dark or light colour when contrast is too low.</p>
          </section>
        <section class="panel tab-pane" role="tabpanel" hidden={activeTab !== 'identity'}>
            <header>
              <div>
                <h2>Make it your business</h2>
                <p>The assistant name, welcome message, and logos visitors see inside the widget.</p>
              </div>
            </header>
            <div class="identity-grid">
              <label>
                Assistant name
                <input bind:value={widget.assistant_name} maxlength="80" placeholder="e.g. Alex" required />
                <small>WhatsApp reply preview — {widget.assistant_name?.trim() && widget.assistant_name.trim() !== 'Sales Assistant' ? widget.assistant_name.trim() : 'AI assistant'} · AI-assisted reply</small>
                <small>WhatsApp manages your business profile. Customers may see their saved contact name.</small>
              </label>
              <label>
                Chat title
                <input bind:value={widget.chat_title} maxlength="80" required />
                <small>Short subtitle shown beneath the name.</small>
              </label>
              <label class="full">
                Welcome message
                <textarea bind:value={widget.greeting} maxlength="240" rows="3" required></textarea>
              </label>
              <label>
                Company logo URL
                <input bind:value={widget.company_logo_url} inputmode="url" placeholder="https://assets.yourcompany.com/logo.png" />
                <small>HTTPS image or V7 image path used in the header and launcher.</small>
              </label>
              <label>
                Assistant avatar URL
                <input bind:value={widget.avatar} inputmode="url" placeholder="https://assets.yourcompany.com/avatar.png" />
                <small>Optional. Leave blank to show your company logo once without duplication.</small>
              </label>
            </div>
          </section>
      </div>
    </fieldset>

    <footer class="save-bar" class:has-changes={dirty}>
      <div class="save-meta">
        <span class="save-dot" class:dirty aria-hidden="true"></span>
        <div>
          <strong>{dirty ? 'Unsaved changes' : 'Saved appearance'}</strong>
          <p class:error role={error ? 'alert' : 'status'}>
            {status || (canEdit ? 'Save to apply this appearance to new widget loads.' : 'Viewing access only. Ask your owner to edit widget settings.')}
          </p>
        </div>
      </div>
      <button class="primary" type="submit" disabled={!canEdit || saving}>{saving ? 'Saving…' : 'Save widget'}</button>
    </footer>
  </form>

  <aside class="preview-stage" aria-label="Widget appearance preview">
    <div class="preview-header">
      <div class="preview-caption">
        <strong>{theme.style.name}</strong>
        <span>{dirty ? 'Live unsaved preview' : ($businessLabel || tenant)}</span>
      </div>
      <div class="backdrop-switch" role="group" aria-label="Simulated website background">
        <button type="button" class:active={backdrop === 'light'} on:click={() => (backdrop = 'light')}>Light</button>
        <button type="button" class:active={backdrop === 'soft'} on:click={() => (backdrop = 'soft')}>Soft</button>
        <button type="button" class:active={backdrop === 'dark'} on:click={() => (backdrop = 'dark')}>Dark</button>
      </div>
    </div>

    <div class="stage-canvas" data-backdrop={backdrop}>
      <iframe
        class="widget-preview"
        title="Live preview of your chat widget"
        bind:this={previewFrame}
        src={asset('/chat_ui?tenant=' + encodeURIComponent(tenant) + '&embed=panel&preview=1')}
        style:color-scheme={previewScheme}
        style:background={previewBg}
        loading="lazy"
      ></iframe>

      <div
        class="launcher-preview"
        data-style={widget.style}
        style={'background:' + previewLauncherBg + ';color:' + previewLauncherText + ';border-radius:' + theme.launcherRadius + 'px;--launcher-accent:' + theme.accent}
      >
        {#if widget.company_logo_url}
          <img src={asset(widget.company_logo_url)} alt="" />
        {:else}
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" aria-hidden="true">
            <path d="M20 12a8 8 0 0 1-8 8H4l-2 2V12a8 8 0 1 1 18 0Z" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round" />
          </svg>
        {/if}
        <span>{widget.assistant_name || 'Chat with us'}</span>
      </div>
    </div>

    <div class="preview-foot">
      <p class="note">Preview updates instantly as you edit. Messages are disabled here — use Test for real answers.</p>
      <a href={'/chat_ui?tenant=' + encodeURIComponent(tenant)} target="_blank" rel="noopener noreferrer">Open live customer widget ↗</a>
    </div>
  </aside>
</section>

<style>
  .designer { display: grid; grid-template-columns: minmax(0, 1.45fr) minmax(340px, 1fr); gap: 22px; align-items: start; color: var(--v7-ink); min-width: 0; }
  form, fieldset, .settings { min-width: 0; }
  fieldset { margin: 0; padding: 0; border: 0; }
  form { display: grid; gap: 16px; }

  .studio-tabs { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 6px; padding: 6px; border: 1px solid var(--v7-line); border-radius: var(--v7-radius-panel); background: var(--v7-surface); }
  .studio-tabs button { display: inline-flex; align-items: center; justify-content: center; gap: 8px; min-height: 44px; padding-block: 8px; padding-inline: 12px; border: 1px solid transparent; border-radius: var(--v7-radius-control); background: transparent; color: var(--v7-muted); font-size: var(--v7-text-xs); font-weight: 600; transition: background-color .16s var(--v7-ease-out), color .16s var(--v7-ease-out), border-color .16s var(--v7-ease-out); }
  .studio-tabs button:hover { background: var(--v7-soft); color: var(--v7-ink); }
  .studio-tabs button.active { background: var(--v7-mint-soft); border-color: var(--v7-mint-line); color: var(--v7-on-mint); font-weight: 650; }
  .studio-tabs svg { width: 16px; height: 16px; flex: none; fill: none; stroke: currentColor; stroke-width: 1.8; stroke-linecap: round; stroke-linejoin: round; }

  .panel { padding-block: 22px; padding-inline: 24px; border: 1px solid var(--v7-line); border-radius: var(--v7-radius-panel); background: var(--v7-surface); min-width: 0; }
  @media (prefers-reduced-motion: no-preference) {
    .tab-pane { animation: pane-in .16s var(--v7-ease-out); }
  }
  @keyframes pane-in { from { opacity: 0; transform: translateY(4px); } to { opacity: 1; transform: translateY(0); } }

  header { display: flex; justify-content: space-between; align-items: flex-start; flex-wrap: wrap; gap: 12px; margin-block-end: 18px; }
  header > div { flex: 1 1 220px; min-width: 0; }
  h2 { margin-block: 0 5px; font-size: var(--v7-text-lg); letter-spacing: -.025em; }
  p { margin: 0; font-size: var(--v7-text-sm); line-height: 1.55; color: var(--v7-muted); }

  .appearance-presets { display: grid; gap: 10px; margin-block-end: 18px; }
  .appearance-preset { display: flex; align-items: center; gap: 14px; width: 100%; padding-block: 13px; padding-inline: 15px; text-align: start; border: 1px solid var(--v7-line); border-radius: var(--v7-radius-control); background: var(--v7-canvas); color: var(--v7-ink); transition: border-color .15s var(--v7-ease-out), background-color .15s var(--v7-ease-out); }
  .appearance-preset:hover:not(:disabled) { border-color: var(--v7-accent); background: var(--v7-tint); }
  .appearance-preset.chosen { border-color: var(--v7-accent); background: var(--v7-mint-soft); color: var(--v7-on-mint); }
  .preset-copy { flex: 1; min-width: 0; display: grid; gap: 2px; }
  .preset-copy strong { font-size: var(--v7-text-sm); font-weight: 650; }
  .preset-copy small { font-size: var(--v7-text-xs); color: var(--v7-muted); }
  .appearance-preset.chosen .preset-copy small { color: var(--v7-on-mint); opacity: .9; }
  .preset-swatches { display: flex; flex: none; border-radius: 6px; overflow: hidden; border: 1px solid var(--v7-line); }
  .preset-swatches i { width: 16px; height: 28px; display: block; }
  .preset-pill { font-size: var(--v7-text-xs); font-weight: 650; padding-block: 4px; padding-inline: 10px; border-radius: var(--v7-radius-pill); background: var(--v7-surface); border: 1px solid var(--v7-line); color: var(--v7-ink-soft); flex: none; }
  .preset-pill.applied { background: var(--v7-accent); border-color: var(--v7-accent); color: #ffffff; }

  .dynamic-mode-card { display: flex; align-items: center; justify-content: space-between; gap: 16px; margin-block-end: 18px; padding-block: 14px; padding-inline: 16px; border: 1px solid var(--v7-line); border-radius: var(--v7-radius-control); background: var(--v7-canvas); cursor: pointer; transition: border-color .15s var(--v7-ease-out), background-color .15s var(--v7-ease-out); }
  .dynamic-mode-card:hover { border-color: var(--v7-accent); }
  .dynamic-mode-card.enabled { border-color: var(--v7-accent); background: var(--v7-mint-soft); }
  .dynamic-mode-copy { display: grid; gap: 4px; min-width: 0; }
  .dynamic-mode-heading { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  .dynamic-mode-heading strong { font-size: var(--v7-text-sm); font-weight: 650; color: var(--v7-ink); }
  .dynamic-mode-copy small { font-size: var(--v7-text-xs); line-height: 1.5; color: var(--v7-muted); }
  .dynamic-mode-card.enabled .dynamic-mode-heading strong, .dynamic-mode-card.enabled .dynamic-mode-copy small { color: var(--v7-on-mint); }
  .dynamic-pill { font-size: var(--v7-text-xs); font-weight: 650; padding-block: 2px; padding-inline: 10px; border-radius: var(--v7-radius-pill); border: 1px solid var(--v7-line); background: var(--v7-surface); color: var(--v7-muted); }
  .dynamic-pill.on { border-color: var(--v7-accent); background: var(--v7-accent); color: #ffffff; }
  .switch-control { position: relative; display: inline-flex; flex: none; }
  .switch-control input { position: absolute; opacity: 0; width: 1px; height: 1px; }
  .switch-track { width: 46px; height: 26px; border-radius: var(--v7-radius-pill); background: var(--v7-control-line); padding: 3px; display: inline-flex; align-items: center; transition: background-color .18s var(--v7-ease-out); }
  .switch-thumb { width: 20px; height: 20px; border-radius: 50%; background: #ffffff; transition: transform .18s var(--v7-ease-out); }
  .switch-control input:checked + .switch-track { background: var(--v7-accent); }
  .switch-control input:checked + .switch-track .switch-thumb { transform: translateX(20px); }
  .switch-control input:focus-visible + .switch-track { outline: 3px solid var(--v7-focus); outline-offset: 2px; }

  .style-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(175px, 1fr)); gap: 12px; }
  .style-option { position: relative; display: grid; gap: 10px; padding: 12px; border: 1px solid var(--v7-line); border-radius: var(--v7-radius-control); background: var(--v7-canvas); cursor: pointer; transition: border-color .15s var(--v7-ease-out), background-color .15s var(--v7-ease-out); }
  .style-option:hover { border-color: var(--v7-accent); background: var(--v7-soft); }
  .style-option.selected { border-color: var(--v7-accent); background: var(--v7-mint-soft); }
  .sr-radio { position: absolute; opacity: 0; width: 1px; height: 1px; pointer-events: none; }
  .style-option:has(.sr-radio:focus-visible) { outline: 3px solid var(--v7-focus); outline-offset: 2px; }

  .style-sample { position: relative; display: block; height: 66px; background: var(--sample-bg); border: 1px solid var(--v7-control-line); border-radius: var(--sample-radius); overflow: hidden; }
  .sample-head { display: block; height: 18px; background: var(--sample-panel); }
  .sample-in, .sample-out { position: absolute; display: block; height: 10px; border-radius: 6px; }
  .sample-in { inset-block-start: 26px; inset-inline-start: 8px; width: 48%; background: var(--sample-field); }
  .sample-out { inset-block-end: 8px; inset-inline-end: 8px; width: 38%; background: var(--sample-accent); }
  .style-sample[data-style="bold"] .sample-head { background: var(--sample-accent); }
  .style-sample[data-style="editorial"] .sample-head { border-block-end: 2px solid #a89f8f; }
  .style-sample[data-style="daylight"] .sample-head { box-shadow: inset 0 2px 0 var(--sample-accent); }
  .style-sample[data-style="neon"] { border-color: var(--sample-accent); }
  .style-sample[data-style="minimal"] .sample-in { box-shadow: inset 2px 0 0 var(--sample-accent); border-radius: 2px; }

  .style-meta { display: flex; align-items: flex-start; justify-content: space-between; gap: 8px; }
  .style-meta > div { display: grid; gap: 2px; min-width: 0; }
  .style-meta strong { font-size: var(--v7-text-xs); font-weight: 650; color: var(--v7-ink); }
  .style-meta small { font-size: var(--v7-text-xs); line-height: 1.4; color: var(--v7-muted); }
  .style-option.selected .style-meta strong, .style-option.selected .style-meta small { color: var(--v7-on-mint); }
  .selected-mark { display: grid; place-items: center; width: 20px; height: 20px; border-radius: var(--v7-radius-pill); background: var(--v7-accent); color: #ffffff; font-size: var(--v7-text-xs); font-weight: 700; flex: none; }

  .palette-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 10px; margin-block-end: 20px; }
  .palette-btn { display: flex; align-items: center; gap: 10px; padding-block: 10px; padding-inline: 12px; min-height: 44px; border: 1px solid var(--v7-line); border-radius: var(--v7-radius-control); background: var(--v7-canvas); color: var(--v7-ink); font-size: var(--v7-text-xs); font-weight: 600; transition: border-color .15s var(--v7-ease-out), background-color .15s var(--v7-ease-out); }
  .palette-btn:hover:not(:disabled) { border-color: var(--v7-accent); background: var(--v7-tint); }
  .palette-btn.chosen { border-color: var(--v7-accent); background: var(--v7-mint-soft); color: var(--v7-on-mint); }
  .palette-colours { display: flex; flex: none; border-radius: 5px; overflow: hidden; border: 1px solid var(--v7-line); }
  .palette-colours i { width: 13px; height: 20px; display: block; }

  .colour-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px; }
  .colour-field { display: grid; gap: 7px; }
  .colour-label-row { display: grid; gap: 2px; }
  .colour-label-row label { font-size: var(--v7-text-xs); font-weight: 650; color: var(--v7-ink); }
  .colour-label-row small { font-weight: 400; color: var(--v7-muted); font-size: var(--v7-text-xs); }
  .colour-controls { display: flex; gap: 7px; align-items: center; min-width: 0; }
  .colour-controls input[type="color"] { width: 44px; height: 44px; flex: none; padding: 4px; border: 1px solid var(--v7-control-line); border-radius: var(--v7-radius-control); background: var(--v7-surface); cursor: pointer; }
  .colour-controls input:not([type="color"]) { flex: 1; min-width: 0; min-height: 44px; padding-block: 9px; padding-inline: 11px; border: 1px solid var(--v7-control-line); border-radius: var(--v7-radius-control); background: var(--v7-surface); color: var(--v7-ink); font-family: var(--v7-font-mono); font-size: var(--v7-text-xs); }
  .reset-swatch { display: grid; place-items: center; width: 44px; min-height: 44px; padding: 0; flex: none; border: 1px solid var(--v7-control-line); border-radius: var(--v7-radius-control); background: var(--v7-surface); color: var(--v7-muted); }
  .reset-swatch:hover:not(:disabled) { border-color: var(--v7-accent); color: var(--v7-link); background: var(--v7-tint); }
  .reset-swatch svg { width: 15px; height: 15px; fill: none; stroke: currentColor; stroke-width: 1.9; stroke-linecap: round; stroke-linejoin: round; }

  .identity-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px; }
  .identity-grid .full { grid-column: 1 / -1; }
  .identity-grid label { display: grid; gap: 7px; font-size: var(--v7-text-xs); font-weight: 600; color: var(--v7-ink); min-width: 0; }
  .identity-grid small { font-size: var(--v7-text-xs); line-height: 1.5; font-weight: 400; color: var(--v7-muted); }
  .identity-grid input, .identity-grid textarea { width: 100%; min-height: 44px; padding-block: 10px; padding-inline: 12px; border: 1px solid var(--v7-control-line); border-radius: var(--v7-radius-control); background: var(--v7-surface); color: var(--v7-ink); font: inherit; font-size: var(--v7-text-sm); }
  .identity-grid textarea { resize: vertical; line-height: 1.55; }

  .text-button { padding-block: 8px; padding-inline: 12px; min-height: 44px; border: 1px solid transparent; border-radius: var(--v7-radius-control); background: transparent; color: var(--v7-link); font-size: var(--v7-text-xs); font-weight: 650; }
  .text-button:hover:not(:disabled) { background: var(--v7-tint); }
  .note { margin-block-start: 16px; font-size: var(--v7-text-xs); color: var(--v7-muted); line-height: 1.6; }

  .save-bar { position: sticky; inset-block-end: 12px; z-index: 6; display: flex; justify-content: space-between; align-items: center; gap: 16px; padding-block: 14px; padding-inline: 18px; border: 1px solid var(--v7-line); border-radius: var(--v7-radius-panel); background: var(--v7-surface); box-shadow: var(--v7-shadow-raised); }
  .save-bar.has-changes { border-color: var(--v7-accent); }
  .save-meta { display: flex; align-items: center; gap: 12px; min-width: 0; }
  .save-dot { width: 9px; height: 9px; border-radius: 50%; background: var(--v7-accent); flex: none; }
  .save-dot.dirty { background: var(--v7-signal); }
  .save-meta strong { display: block; font-size: var(--v7-text-xs); font-weight: 650; color: var(--v7-ink); }
  .save-meta p { margin-block-start: 2px; font-size: var(--v7-text-xs); }
  .primary { flex: none; min-height: 44px; padding-block: 10px; padding-inline: 18px; border: 1px solid var(--v7-accent); border-radius: var(--v7-radius-control); background: var(--v7-accent); color: #ffffff; font-size: var(--v7-text-sm); font-weight: 650; transition: background-color .15s var(--v7-ease-out), transform .14s var(--v7-ease-out); }
  .primary:hover:not(:disabled) { background: color-mix(in srgb, var(--v7-accent) 84%, var(--v7-brand-deep)); border-color: color-mix(in srgb, var(--v7-accent) 84%, var(--v7-brand-deep)); transform: translateY(-1px); }
  .error { color: var(--v7-danger); }

  .preview-stage { position: sticky; inset-block-start: 20px; display: grid; gap: 14px; padding: 18px; border: 1px solid var(--v7-line); border-radius: var(--v7-radius-panel); background: var(--v7-surface); min-width: 0; }
  .preview-header { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; }
  .preview-caption { display: grid; gap: 2px; }
  .preview-caption strong { font-size: var(--v7-text-md); font-weight: 650; }
  .preview-caption span { font-size: var(--v7-text-xs); color: var(--v7-muted); }
  .backdrop-switch { display: inline-flex; padding: 3px; gap: 2px; border: 1px solid var(--v7-line); border-radius: var(--v7-radius-control); background: var(--v7-canvas); }
  .backdrop-switch button { min-height: 36px; padding-block: 4px; padding-inline: 12px; border: 0; border-radius: 6px; background: transparent; color: var(--v7-muted); font-size: var(--v7-text-xs); font-weight: 600; }
  .backdrop-switch button.active { background: var(--v7-mint-soft); color: var(--v7-on-mint); }

  .stage-canvas { padding: 16px; border-radius: var(--v7-radius-panel); border: 1px solid var(--v7-line); transition: background-color .2s var(--v7-ease-out); }
  .stage-canvas[data-backdrop="light"] { background: #ffffff; color-scheme: light; }
  .stage-canvas[data-backdrop="soft"] { background: #edf2e8; border-color: #d5e0d7; color-scheme: light; }
  .stage-canvas[data-backdrop="dark"] { background: #0c1210; border-color: #22322b; color-scheme: dark; }

  .widget-preview { display: block; width: 100%; height: min(520px, 64vh); border: 1px solid var(--v7-line); border-radius: var(--v7-radius-panel); box-shadow: var(--v7-shadow-raised); }
  .launcher-preview { display: flex; align-items: center; gap: 8px; width: fit-content; margin-block-start: 14px; margin-inline-start: auto; max-width: 100%; padding-block: 10px; padding-inline: 14px; font-size: var(--v7-text-xs); font-weight: 650; overflow-wrap: anywhere; box-shadow: var(--v7-shadow-raised); transition: transform .16s var(--v7-ease-out); }
  .launcher-preview:hover { transform: translateY(-1px); }
  .launcher-preview img { width: 22px; height: 22px; object-fit: contain; border-radius: 4px; }
  .launcher-preview:is([data-style="daylight"],[data-style="minimal"],[data-style="studio"],[data-style="soft"]) { border: 1px solid var(--launcher-accent); }
  .launcher-preview[data-style="editorial"] { font-family: Georgia, serif; border: 1px solid #c9bba5; }
  .launcher-preview[data-style="neon"] { border: 1px solid var(--launcher-accent); box-shadow: 0 0 12px var(--launcher-accent); }
  .launcher-preview[data-style="bold"] { border: 2px solid var(--launcher-accent); }

  .preview-foot { display: grid; gap: 6px; }
  .preview-foot .note { margin-block-start: 0; }
  .preview-foot a { display: inline-flex; align-items: center; min-height: 44px; width: fit-content; color: var(--v7-link); font-size: var(--v7-text-xs); font-weight: 650; text-decoration: none; }
  .preview-foot a:hover { text-decoration: underline; }

  :is(button, input, textarea, a):focus-visible { outline: 3px solid var(--v7-focus); outline-offset: 2px; }
  @media (max-width: 1100px) {
    .designer { grid-template-columns: 1fr; }
    .preview-stage { position: static; }
    .widget-preview { max-width: 420px; margin-inline: auto; }
  }
  @media (max-width: 640px) {
    .studio-tabs { grid-template-columns: 1fr; }
    .panel, .preview-stage { padding: 16px; }
    .identity-grid, .colour-grid, .palette-grid { grid-template-columns: 1fr; }
    .style-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
    .save-bar { flex-direction: column; align-items: stretch; }
    .primary { width: 100%; }
  }
</style>
