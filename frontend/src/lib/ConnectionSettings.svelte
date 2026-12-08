<script lang="ts">
  import { t } from './i18n';
  import { onMount, onDestroy } from 'svelte';
  export let csrf: string;
  export let apiPrefix = '';
  type ConnectionRow = {
    connection_id: string;
    client_id: string;
    scopes: string[];
    created_at?: number | null;
    expires_at?: number | null;
  };
  type Settings = {
    configured: boolean;
    owner_access: boolean;
    clients: string[];
    connected_clients: string[];
    connections?: ConnectionRow[];
    mcp_url: string;
    api_url: string;
    authorization_url: string;
    token_url: string;
    discovery_url?: string;
    protected_resource_url?: string;
    configuration_issues?: string[];
  };
  const issueLabels: Record<string, string> = {
    mcp_not_configured: 'Set MCP_PUBLIC_URL on the server to your public HTTPS site address.',
    mcp_invalid_public_url: 'Correct MCP_PUBLIC_URL so it is a bare https:// origin with no path.',
    mcp_https_configuration_required: 'Match MCP_PUBLIC_URL to BASE_URL and enable secure session cookies.',
    mcp_no_oauth_clients: 'Register at least one OAuth client in MCP_OAUTH_CLIENTS with its exact callback URL.',
    mcp_invalid_oauth_configuration: 'Check MCP_OAUTH_CLIENTS JSON syntax and HTTPS callback URIs.',
  };
  let settings: Settings | null = null;
  let error = '';
  let status = '';
  let copiedKey = '';
  let busy = false;
  let revokingId = '';
  let confirmRevoke = false;
  let activeGuide: 'claude' | 'codex' | 'rest' = 'claude';
  const controller = new AbortController();
  onMount(() => { void load(); });
  onDestroy(() => controller.abort());

  async function load() {
    error = '';
    try {
      const response = await fetch(apiPrefix + '/auth/mcp/connections', { credentials: 'same-origin', signal: controller.signal });
      if (response.status === 401) throw new Error('Sign in again to view connection settings.');
      if (response.status === 403) throw new Error('This account cannot view integration settings.');
      if (!response.ok) throw new Error('Could not load connection settings. Try again.');
      settings = await response.json();
    } catch (failure) {
      if (!controller.signal.aborted) error = failure instanceof Error ? failure.message : 'Could not load connections.';
    }
  }

  async function copy(value: string, key = '') {
    try {
      await navigator.clipboard.writeText(value);
      copiedKey = key;
      status = 'Copied to clipboard.';
    } catch {
      status = 'Select the text and copy it manually.';
    }
  }

  async function revoke(connectionId?: string) {
    busy = true;
    revokingId = connectionId || 'all';
    error = '';
    status = '';
    try {
      const payload = connectionId ? { connection_id: connectionId } : {};
      const response = await fetch(apiPrefix + '/auth/mcp/revoke', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf },
        body: JSON.stringify(payload),
        signal: controller.signal,
      });
      if (!response.ok) throw new Error('Could not revoke connections. Refresh and try again.');
      confirmRevoke = false;
      status = connectionId ? 'Connection revoked.' : 'All MCP and API connections have been revoked.';
      await load();
    } catch (failure) {
      if (!controller.signal.aborted) error = failure instanceof Error ? failure.message : 'Could not revoke connections.';
    } finally {
      busy = false;
      revokingId = '';
    }
  }

  function formatDate(unix?: number | null): string {
    if (!unix) return '—';
    try { return new Date(unix * 1000).toLocaleString(); }
    catch { return '—'; }
  }

  $: setupIssues = (settings?.configuration_issues ?? []).map(
    (code) => issueLabels[code] ?? 'Ask the platform operator to check the integration settings.'
  );
  $: primaryClient = settings?.clients?.[0] || 'your-client-id';
  $: mcpJsonSnippet = settings?.mcp_url
    ? JSON.stringify({
        mcpServers: {
          'vertex-seven': {
            url: settings.mcp_url,
            transport: 'streamable-http',
            auth: {
              type: 'oauth2',
              clientId: primaryClient,
              scope: 'business:read',
            },
          },
        },
      }, null, 2)
    : '';
  $: codexSnippet = settings?.mcp_url
    ? `codex mcp add vertex-seven --url "${settings.mcp_url}"`
    : '';
  $: restCurlExample = settings?.api_url
    ? `curl --fail-with-body "${settings.api_url}/health" \\\n  -H "Authorization: Bearer YOUR_ACCESS_TOKEN"`
    : '';
  $: activeConnections = settings?.connections ?? [];
</script>

<section class="connections" aria-label="MCP and REST API connections">
  {#if error}<p role="alert">{error}</p><button type="button" on:click={load}>Retry</button>{/if}
  {#if settings}
    <div class="heading">
      <div>
        <h2>MCP &amp; REST API connections</h2>
        <p class="subtitle">Connect AI assistants and custom apps to your workspace using OAuth 2.1 with S256 PKCE.</p>
      </div>
      <span class="status-pill" class:ready={settings.configured}>
        <span class="dot" aria-hidden="true"></span>
        {settings.configured ? 'Ready for OAuth' : 'Server setup required'}
      </span>
    </div>

    {#if setupIssues.length}
      <div class="setup-checklist" role="note">
        <strong>Finish server setup to enable OAuth</strong>
        <ul aria-label="Connection setup steps">
          {#each setupIssues as issue}<li>{issue}</li>{/each}
        </ul>
      </div>
    {:else if !settings.configured}
      <div class="setup-checklist" role="note">
        <p>Ask the platform operator to configure <code>MCP_PUBLIC_URL</code> and register your app’s exact callback URL in <code>MCP_OAUTH_CLIENTS</code>.</p>
      </div>
    {/if}

    {#if !settings.owner_access}
      <p class="notice-line">Connections must be authorized from a business owner account. This account can view setup details only.</p>
    {/if}

    <div class="cards">
      <article>
        <header class="card-heading">
          <h3>MCP connection</h3>
          <span class="pill" class:live={settings.configured}>{settings.configured ? 'Active' : 'Needs setup'}</span>
        </header>
        <p>Give Claude, ChatGPT, Codex, or Cursor live access to your stats, catalogue, offers, bookings, health, and errors.</p>
        <label>
          MCP server URL
          <input readonly dir="ltr" value={settings.mcp_url} placeholder="Available after MCP_PUBLIC_URL is set" />
        </label>
        <div class="row-actions">
          <button type="button" disabled={!settings.mcp_url} on:click={() => copy(settings!.mcp_url, 'mcp')}>
            {copiedKey === 'mcp' ? 'Copied ✓' : 'Copy MCP URL'}
          </button>
        </div>
      </article>

      <article>
        <header class="card-heading">
          <h3>REST API connection</h3>
          <span class="pill" class:live={settings.configured}>{settings.configured ? 'Active' : 'Needs setup'}</span>
        </header>
        <p>Use the same OAuth access token for direct HTTP requests to <code>/health</code>, <code>/statistics</code>, <code>/catalog</code>, <code>/offerings</code>, and more.</p>
        <label>
          API base URL
          <input readonly dir="ltr" value={settings.api_url} placeholder="Available after MCP_PUBLIC_URL is set" />
        </label>
        <div class="row-actions">
          <button type="button" disabled={!settings.api_url} on:click={() => copy(settings!.api_url, 'api')}>
            {copiedKey === 'api' ? 'Copied ✓' : 'Copy API URL'}
          </button>
          <a class="link-btn" href={apiPrefix + '/api/v1/openapi.json'} target="_blank" rel="noopener noreferrer">OpenAPI spec ↗</a>
        </div>
      </article>
    </div>

    <div class="interactive-guide">
      <div class="guide-head">
        <div>
          <h3>Interactive connection guide</h3>
          <p>Pick your client to copy the exact configuration and follow the OAuth steps.</p>
        </div>
        <div class="tabs" role="tablist" aria-label="Client setup guide">
          <button type="button" role="tab" aria-selected={activeGuide === 'claude'} class:active={activeGuide === 'claude'} on:click={() => (activeGuide = 'claude')}>Claude / ChatGPT</button>
          <button type="button" role="tab" aria-selected={activeGuide === 'codex'} class:active={activeGuide === 'codex'} on:click={() => (activeGuide = 'codex')}>Codex / Cursor</button>
          <button type="button" role="tab" aria-selected={activeGuide === 'rest'} class:active={activeGuide === 'rest'} on:click={() => (activeGuide = 'rest')}>REST API / curl</button>
        </div>
      </div>

      {#if activeGuide === 'claude'}
        <ol class="steps">
          <li>Add a remote MCP server in your app and paste your <strong>MCP server URL</strong> above.</li>
          <li>Select <strong>OAuth</strong> authentication using client ID <code>{primaryClient}</code> and scope <code>business:read</code> (add <code>business:write</code> if updates are needed).</li>
          <li>Sign in as the <strong>business owner</strong> when prompted and approve the requested scopes.</li>
          <li>Verify the connection by asking the assistant to list your business catalogue or check agent health.</li>
        </ol>
        {#if mcpJsonSnippet}
          <label>
            MCP client config snippet
            <textarea readonly dir="ltr" value={mcpJsonSnippet} rows="9"></textarea>
          </label>
          <button type="button" on:click={() => copy(mcpJsonSnippet, 'claude-json')}>
            {copiedKey === 'claude-json' ? 'Config copied ✓' : 'Copy JSON snippet'}
          </button>
        {/if}
      {:else if activeGuide === 'codex'}
        <ol class="steps">
          <li>Ensure <code>vertex-codex</code> is registered in <code>MCP_OAUTH_CLIENTS</code> with its loopback callback path (<code>http://127.0.0.1/callback/…</code>).</li>
          <li>Register the remote MCP server in Codex CLI or Cursor MCP settings using your MCP server URL.</li>
          <li>Complete the browser OAuth flow as the business owner and confirm your workspace appears in <code>get_business_overview</code>.</li>
        </ol>
        {#if codexSnippet}
          <label>
            Codex CLI command
            <input readonly dir="ltr" value={codexSnippet} />
          </label>
          <button type="button" on:click={() => copy(codexSnippet, 'codex-cmd')}>
            {copiedKey === 'codex-cmd' ? 'Command copied ✓' : 'Copy command'}
          </button>
        {/if}
      {:else}
        <ol class="steps">
          <li>Use Authorization Code flow with <strong>S256 PKCE</strong> against the Authorization &amp; Token endpoints below, setting <code>resource</code> to your MCP server URL.</li>
          <li>Request <code>business:read</code> (or <code>business:read business:write</code> for edits — writes also require the latest document revision).</li>
          <li>Send the resulting Bearer token in the <code>Authorization</code> header. Tokens expire after 15 minutes and refresh tokens rotate on use (60 req/min limit).</li>
        </ol>
        {#if restCurlExample}
          <label>
            Test request
            <textarea readonly dir="ltr" value={restCurlExample} rows="3"></textarea>
          </label>
          <button type="button" on:click={() => copy(restCurlExample, 'curl')}>
            {copiedKey === 'curl' ? 'Copied ✓' : 'Copy curl command'}
          </button>
        {/if}
      {/if}
    </div>

    <details>
      <summary>OAuth endpoints &amp; registered clients</summary>
      <div class="oauth-grid">
        <div>
          <label>Authorization endpoint<input readonly dir="ltr" value={settings.authorization_url} /></label>
          <button type="button" disabled={!settings.authorization_url} on:click={() => copy(settings!.authorization_url, 'auth')}>
            {copiedKey === 'auth' ? 'Copied ✓' : 'Copy'}
          </button>
        </div>
        <div>
          <label>Token endpoint<input readonly dir="ltr" value={settings.token_url} /></label>
          <button type="button" disabled={!settings.token_url} on:click={() => copy(settings!.token_url, 'token')}>
            {copiedKey === 'token' ? 'Copied ✓' : 'Copy'}
          </button>
        </div>
        {#if settings.discovery_url}
          <div>
            <label>OAuth discovery metadata<input readonly dir="ltr" value={settings.discovery_url} /></label>
            <button type="button" on:click={() => copy(settings!.discovery_url || '', 'disc')}>
              {copiedKey === 'disc' ? 'Copied ✓' : 'Copy'}
            </button>
          </div>
        {/if}
      </div>
      <p><strong>Registered client IDs:</strong> {settings.clients.length ? settings.clients.join(', ') : 'None configured'}</p>
      <p>Scopes: <code>business:read</code> and optional <code>business:write</code>. Keep access tokens, refresh tokens, and client secrets in your app’s protected storage.</p>
    </details>

    {#if settings.owner_access}
      <div class="active-section">
        <div class="active-head">
          <div>
            <h3>Your connected apps</h3>
            <p>Revoking disconnects an app from both MCP and the REST API immediately.</p>
          </div>
          {#if activeConnections.length || settings.connected_clients.length}
            {#if confirmRevoke}
              <div class="row-actions">
                <button type="button" class="danger-btn" disabled={busy} on:click={() => revoke()}>
                  {busy && revokingId === 'all' ? 'Revoking…' : 'Confirm revoke all'}
                </button>
                <button type="button" disabled={busy} on:click={() => (confirmRevoke = false)}>{$t('Cancel')}</button>
              </div>
            {:else}
              <button type="button" class="danger-btn" disabled={busy} on:click={() => (confirmRevoke = true)}>Revoke all connections</button>
            {/if}
          {/if}
        </div>

        {#if activeConnections.length}
          <ul class="conn-list">
            {#each activeConnections as conn}
              <li>
                <div>
                  <strong>{conn.client_id}</strong>
                  <span class="scope-tags">{#each conn.scopes as scope}<code>{scope}</code>{/each}</span>
                  <small>Expires {formatDate(conn.expires_at)}</small>
                </div>
                <button type="button" disabled={busy} on:click={() => revoke(conn.connection_id)}>
                  {busy && revokingId === conn.connection_id ? 'Revoking…' : 'Revoke'}
                </button>
              </li>
            {/each}
          </ul>
        {:else}
          <p>{settings.connected_clients.length ? settings.connected_clients.join(', ') : 'No active authorized apps.'}</p>
        {/if}
      </div>
    {/if}
  {:else if !error}
    <p>Loading connection settings…</p>
  {/if}
  {#if status}<p role="status" class="status-msg">{status}</p>{/if}
</section>

<style>
  .connections { grid-column: 1 / -1; background: var(--v7-surface); border: 1px solid var(--v7-line); border-radius: var(--v7-radius-panel); padding: 24px; min-width: 0; color: var(--v7-ink); }
  .heading { display: flex; justify-content: space-between; gap: 16px; align-items: flex-start; flex-wrap: wrap; margin-bottom: 16px; }
  h2 { margin: 0 0 6px; font-size: var(--v7-text-xl); letter-spacing: -.025em; }
  h3 { margin: 0; font-size: var(--v7-text-lg); letter-spacing: -.02em; }
  .subtitle { margin: 0; font-size: var(--v7-text-sm); color: var(--v7-muted); }
  .status-pill { display: inline-flex; align-items: center; gap: 8px; padding: 6px 12px; border-radius: 999px; border: 1px solid var(--v7-line); background: var(--v7-canvas); font-size: var(--v7-text-xs); font-weight: 600; }
  .status-pill .dot { width: 8px; height: 8px; border-radius: 50%; background: var(--v7-signal, #d9822b); }
  .status-pill.ready { background: var(--v7-tint); border-color: var(--v7-mint-line, var(--v7-line)); color: var(--v7-accent); }
  .status-pill.ready .dot { background: var(--v7-accent); }
  .setup-checklist { padding: 14px 16px; margin-bottom: 16px; border-radius: var(--v7-radius-control); border: 1px solid #e6c67c; background: #fff9ec; color: #5c3d00; font-size: var(--v7-text-sm); }
  .setup-checklist ul { margin: 8px 0 0; padding-inline-start: 20px; }
  .notice-line { padding: 10px 14px; border-radius: var(--v7-radius-control); background: var(--v7-canvas); border: 1px solid var(--v7-line); font-size: var(--v7-text-sm); color: var(--v7-muted); }
  .cards { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px; margin: 18px 0; }
  article { padding: 20px; border: 1px solid var(--v7-line); border-radius: var(--v7-radius-panel); min-width: 0; background: var(--v7-canvas); display: flex; flex-direction: column; gap: 10px; }
  .card-heading { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 8px; }
  .pill { font-size: 12px; font-weight: 600; padding: 3px 9px; border-radius: 999px; background: var(--v7-soft); color: var(--v7-muted); }
  .pill.live { background: var(--v7-tint); color: var(--v7-accent); }
  p, li { line-height: 1.6; color: var(--v7-muted); font-size: var(--v7-text-sm); margin: 0; }
  label { display: block; font-weight: 600; font-size: var(--v7-text-xs); color: var(--v7-ink); margin: 8px 0 6px; }
  input, textarea { display: block; width: 100%; box-sizing: border-box; margin-top: 6px; padding: 10px 12px; border: 1px solid var(--v7-control-line); border-radius: var(--v7-radius-control); background: var(--v7-surface); font: 13px monospace; color: var(--v7-ink); min-height: 44px; line-height: 1.55; }
  .row-actions { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-top: auto; }
  button, .link-btn { cursor: pointer; display: inline-flex; align-items: center; justify-content: center; padding: 9px 14px; border: 1px solid var(--v7-control-line); border-radius: var(--v7-radius-control); background: var(--v7-surface); color: var(--v7-accent); min-height: 44px; font-weight: 600; font-size: var(--v7-text-xs); text-decoration: none; }
  button:hover:not(:disabled), .link-btn:hover { background: var(--v7-tint); border-color: var(--v7-accent); }
  button:disabled { opacity: .5; cursor: default; }
  .danger-btn { color: var(--v7-danger, #a52424); border-color: #d9a39b; }
  .danger-btn:hover:not(:disabled) { background: var(--v7-danger-soft, #fdf2f2); border-color: var(--v7-danger, #a52424); }
  .interactive-guide { padding: 20px; border: 1px solid var(--v7-line); border-radius: var(--v7-radius-panel); background: var(--v7-canvas); margin-bottom: 18px; display: grid; gap: 14px; }
  .guide-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 14px; flex-wrap: wrap; }
  .tabs { display: flex; gap: 6px; flex-wrap: wrap; }
  .tabs button.active { background: var(--v7-accent); color: #fff; border-color: var(--v7-accent); }
  .steps { margin: 0; padding-inline-start: 20px; display: grid; gap: 6px; }
  details { padding: 16px 0; border-top: 1px solid var(--v7-line); }
  summary { cursor: pointer; font-weight: 600; font-size: var(--v7-text-sm); min-height: 36px; }
  .oauth-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 12px; margin: 12px 0; }
  .active-section { padding-top: 16px; border-top: 1px solid var(--v7-line); display: grid; gap: 12px; }
  .active-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; flex-wrap: wrap; }
  .conn-list { list-style: none; padding: 0; margin: 0; display: grid; gap: 8px; }
  .conn-list li { display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap; padding: 12px 14px; border: 1px solid var(--v7-line); border-radius: var(--v7-radius-control); background: var(--v7-canvas); }
  .conn-list li > div { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
  .scope-tags { display: inline-flex; gap: 6px; flex-wrap: wrap; }
  .scope-tags code { padding: 2px 7px; border-radius: 6px; background: var(--v7-tint); color: var(--v7-accent); font-size: 12px; }
  .conn-list small { color: var(--v7-muted); font-size: var(--v7-text-xs); }
  .status-msg { margin-top: 12px; color: var(--v7-accent); font-weight: 600; }
  code { overflow-wrap: anywhere; }
  [role=alert] { color: var(--v7-danger, #a52424); }
  :is(button, input, textarea, summary, a):focus-visible { outline: 3px solid var(--v7-focus); outline-offset: 3px; }
  @media (max-width: 720px) { .cards { grid-template-columns: 1fr; } .connections { padding: 16px; } }
</style>
