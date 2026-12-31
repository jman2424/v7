<script lang="ts">
  import { businessLabel } from './businessLabel';
  import { t } from './i18n';
  import { onMount, onDestroy } from 'svelte';
  export let tenant: string;
  export let csrf = '';
  export let apiPrefix = '';
  export let platform = false;

  type Group = { label: string; count: number };
  type FileCheck = { exists: boolean; valid: boolean | null };
  let minutes = 10080;
  let mounted = false;
  let loading = false;
  let checking = false;
  let activityError = '';
  let healthError = '';
  let errors: Group[] = [];
  let fallbacks: Group[] = [];
  let totals: { errors: number; fallbacks: number } | null = null;
  let checks: [string, FileCheck][] | null = null;
  let activityController: AbortController | undefined;
  let healthController: AbortController | undefined;
  let schemaError = '';
  let schemaReady: {backend:string;ready:boolean;missing:string[];migrations:{id:string;ready:boolean;objects:{kind:string;name:string;present:boolean|null;status?:string}[]}[]}|null = null;
  let testEmailBusy = false;
  let testEmailResult = '';
  let testEmailError = '';

  async function get(path: string, signal: AbortSignal): Promise<unknown> {
    const response = await fetch(apiPrefix + path, { credentials: 'same-origin', signal, headers: { Accept: 'application/json' } });
    if (!response.ok) throw new Error('Request failed');
    return response.json();
  }

  function groups(value: unknown): Group[] {
    if (!Array.isArray(value) || !value.every(row => row && typeof row.label === 'string' && Number.isFinite(row.count) && row.count >= 0)) {
      throw new Error('Invalid activity response');
    }
    return value;
  }

  async function loadActivity(selectedTenant: string, period: number) {
    activityController?.abort();
    const controller = new AbortController();
    activityController = controller;
    const timeout = setTimeout(() => controller.abort(), 20000);
    loading = true; activityError = ''; totals = null; errors = []; fallbacks = [];
    const query = '?tenant=' + encodeURIComponent(selectedTenant) + '&minutes=' + period;
    try {
      const [errorRows, fallbackRows, kpis] = await Promise.all([
        get('/admin/api/errors' + query + '&top=50', controller.signal),
        get('/admin/api/fallbacks' + query + '&top=50', controller.signal),
        get('/admin/api/kpis' + query, controller.signal)
      ]);
      if (activityController !== controller || controller.signal.aborted) return;
      const parsedErrors = groups(errorRows), parsedFallbacks = groups(fallbackRows);
      if (!kpis || typeof kpis !== 'object' || !('errors' in kpis) || !('fallbacks' in kpis)
          || typeof kpis.errors !== 'number' || !Number.isFinite(kpis.errors) || kpis.errors < 0
          || typeof kpis.fallbacks !== 'number' || !Number.isFinite(kpis.fallbacks) || kpis.fallbacks < 0) throw new Error('Invalid totals');
      errors = parsedErrors; fallbacks = parsedFallbacks;
      totals = { errors: kpis.errors, fallbacks: kpis.fallbacks };
    } catch {
      if (activityController === controller) activityError = controller.signal.aborted ? 'Activity loading timed out. Refresh activity to try again.' : 'Activity could not be loaded. Retry, or sign in again if your session has expired.';
    } finally {
      clearTimeout(timeout);
      if (activityController === controller) { loading = false; activityController = undefined; }
      controller.abort();
    }
  }

  async function checkHealth(selectedTenant: string) {
    healthController?.abort();
    const controller = new AbortController();
    healthController = controller;
    const timeout = setTimeout(() => controller.abort(), 20000);
    checking = true; healthError = ''; checks = null;
    try {
      const payload = await get('/__diag/validate?tenant=' + encodeURIComponent(selectedTenant), controller.signal);
      if (healthController !== controller || controller.signal.aborted) return;
      if (!payload || typeof payload !== 'object' || !('validation' in payload)
          || !payload.validation || typeof payload.validation !== 'object' || !('files' in payload.validation)
          || !payload.validation.files || typeof payload.validation.files !== 'object' || Array.isArray(payload.validation.files)) throw new Error('Invalid health response');
      const entries = Object.entries(payload.validation.files);
      if (!entries.length || !entries.every(([, result]) => result && typeof result.exists === 'boolean'
          && (typeof result.valid === 'boolean' || result.valid === null))) throw new Error('Invalid checks');
      checks = entries.map(([name, result]) => [name, { exists: result.exists, valid: result.valid }]);
    } catch {
      if (healthController === controller) healthError = controller.signal.aborted ? 'Business data checking timed out. Run the data check again to retry.' : 'Business data checks could not be completed. Retry, or sign in again if your session has expired.';
    } finally {
      clearTimeout(timeout);
      if (healthController === controller) { checking = false; healthController = undefined; }
      controller.abort();
    }
  }

  async function loadSchema() {
    if (!platform) { schemaReady = null; schemaError = ''; return; }
    schemaError = '';
    try {
      const payload = await get('/admin/api/schema-readiness', new AbortController().signal);
      if (!payload || typeof payload !== 'object' || !('migrations' in payload) || !Array.isArray(payload.migrations)) throw new Error('Invalid schema response');
      schemaReady = payload as typeof schemaReady;
    } catch {
      schemaReady = null;
      schemaError = 'Schema readiness could not be loaded. Sign in again if your session has expired.';
    }
  }

  async function sendTestEmail() {
    if (!platform || testEmailBusy) return;
    testEmailBusy = true; testEmailResult = ''; testEmailError = '';
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 20000);
    try {
      const response = await fetch(apiPrefix + '/admin/api/platform/test-email', {
        method: 'POST', credentials: 'same-origin', signal: controller.signal,
        headers: { Accept: 'application/json', 'Content-Type': 'application/json', 'X-CSRF-Token': csrf },
        body: JSON.stringify({})
      });
      const payload = await response.json().catch(() => ({}));
      if (payload && payload.ok === true && payload.result === 'sent') {
        testEmailResult = 'Test email sent to your platform admin address.';
        return;
      }
      if (payload && payload.error === 'platform_admin_email_missing') {
        testEmailError = 'This platform admin account has no email address, so a test message cannot be sent.';
        return;
      }
      if (payload && payload.error === 'test_email_rate_limited') {
        testEmailError = 'Test email is limited to 3 sends per hour. Try again later.';
        return;
      }
      if (payload && typeof payload.error_class === 'string' && payload.error_class) {
        testEmailError = 'Test email failed: ' + payload.error_class;
        return;
      }
      testEmailError = 'Test email could not be sent. Sign in again if your session has expired.';
    } catch {
      testEmailError = controller.signal.aborted ? 'Test email timed out. Check your inbox before sending again.' : 'Test email could not be sent. Sign in again if your session has expired.';
    } finally {
      clearTimeout(timeout);
      testEmailBusy = false;
    }
  }

  onMount(() => { mounted = true; });
  onDestroy(() => { activityController?.abort(); healthController?.abort(); activityController = undefined; healthController = undefined; });
  $: if (mounted && tenant) loadActivity(tenant, minutes);
  $: if (mounted && tenant) checkHealth(tenant);
  $: if (mounted && platform) loadSchema();
</script>

<section class="health-workspace" aria-label="Errors and business health">
  <div class="heading">
    <div><h2>{$t("Errors & health")}</h2><p>Recorded failures and saved business data for {$businessLabel || tenant}.</p></div>
    <div class="controls"><label>Activity period<select bind:value={minutes}><option value={1440}>Last 24 hours</option><option value={10080}>Last 7 days</option><option value={43200}>Last 30 days</option></select></label>
      <button type="button" disabled={loading} on:click={() => loadActivity(tenant, minutes)}>{loading ? 'Loading…' : 'Refresh activity'}</button></div>
  </div>
  {#if loading}<p class="loading" role="status">Loading recorded activity…</p>{/if}
  {#if activityError}<p class="failure" role="alert">{activityError}</p>{/if}
  <div class="metrics"><article class="panel"><h3>Recorded errors</h3><strong>{totals ? totals.errors.toLocaleString() : '—'}</strong></article>
    <article class="panel"><h3>Fallback replies</h3><strong>{totals ? totals.fallbacks.toLocaleString() : '—'}</strong><p>Replies where the agent needed more help.</p></article></div>
  {#if totals}
    <div class="breakdowns">
      {#each [{ title: 'Errors by cause', rows: errors }, { title: 'Fallbacks by topic', rows: fallbacks }] as group}
        <article class="panel"><h3>{group.title}</h3>
          {#if group.rows.length}<ul>{#each group.rows as row}<li><span>{row.label}</span><strong>{row.count.toLocaleString()}</strong></li>{/each}</ul><p>Up to 50 groups for the selected period.</p>
          {:else}<p class="empty">{group.title === 'Errors by cause' ? 'No errors recorded in this period.' : 'No fallback replies recorded in this period.'}</p>{/if}
        </article>
      {/each}
    </div>
  {/if}
  <article class="panel" aria-labelledby="business-health-title">
    <div class="heading"><div><h3 id="business-health-title">Business data checks</h3><p>Check saved files without leaving your workspace.</p></div>
      <button type="button" disabled={checking} on:click={() => checkHealth(tenant)}>{checking ? 'Checking…' : 'Run data check'}</button></div>
    {#if checking}<p class="loading" role="status">Checking this company's saved data…</p>{/if}
    {#if healthError}<p class="failure" role="alert">{healthError}</p>{/if}
    {#if checks}
      <p class="check-summary" role="status">{checks.filter(([, result]) => result.exists && result.valid === true).length} files passed · {checks.filter(([, result]) => result.valid === false).length} need attention · {checks.filter(([, result]) => !result.exists).length} not configured.</p>
      <!-- svelte-ignore a11y_no_noninteractive_tabindex (Keyboard users need to scroll the table horizontally on small screens.) -->
      <div class="table-wrap" role="region" aria-label="Business data check results" tabindex="0"><table><caption>Current business data</caption><thead><tr><th scope="col">File</th><th scope="col">Result</th><th scope="col">Next step</th></tr></thead>
        <tbody>{#each checks as [name, result]}<tr><th scope="row">{name}</th><td><span class="check-result" class:passed={result.exists && result.valid === true} class:attention={result.exists && result.valid === false}>{!result.exists ? 'Not configured' : result.valid === true ? 'Passed' : result.valid === false ? 'Needs attention' : 'Not checked'}</span></td><td>{!result.exists ? 'Add this information if your business uses it.' : result.valid === false ? 'Review the saved format with your platform operator.' : result.valid === true ? 'No action required.' : 'No schema check is available.'}</td></tr>{/each}</tbody>
      </table></div>
    {/if}
    <p class="note">These checks cover stored business data. They do not verify live WhatsApp delivery or external provider availability.</p>
  </article>
  {#if platform}
    <article class="panel" aria-labelledby="test-email-title">
      <div class="heading"><div><h3 id="test-email-title">Test email</h3><p>Platform administrators only. Sends one fixed message to the signed-in admin’s own address.</p></div>
        <button type="button" disabled={testEmailBusy} on:click={sendTestEmail}>{testEmailBusy ? 'Sending…' : 'Send test email'}</button></div>
      {#if testEmailResult}<p class="check-summary" role="status">{testEmailResult}</p>{/if}
      {#if testEmailError}<p class="failure" role="alert">{testEmailError}</p>{/if}
    </article>
    <article class="panel" aria-labelledby="schema-readiness-title">
      <div class="heading"><div><h3 id="schema-readiness-title">Later schema readiness</h3><p>Platform administrators only. Missing objects do not stop the service from starting.</p></div>
        <button type="button" on:click={loadSchema}>Refresh schema check</button></div>
      {#if schemaError}<p class="failure" role="alert">{schemaError}</p>{/if}
      {#if schemaReady}
        <p class="check-summary" role="status">{schemaReady.ready ? 'All later schema objects are present.' : schemaReady.missing.length + ' later schema objects are missing.'} Backend: {schemaReady.backend}.</p>
        <div class="table-wrap" role="region" aria-label="Later migration objects" tabindex="0"><table><caption>Later migrations</caption><thead><tr><th scope="col">Migration</th><th scope="col">Object</th><th scope="col">Status</th></tr></thead>
          <tbody>{#each schemaReady.migrations as migration}{#each migration.objects as object}<tr><th scope="row">{migration.id}</th><td>{object.kind}: {object.name}</td><td>{object.present === null ? 'Not applicable' : object.present ? 'Present' : 'Missing'}</td></tr>{/each}{/each}</tbody>
        </table></div>
      {/if}
    </article>
  {/if}
</section>

<style>
  .health-workspace { display:grid; gap:20px; min-width:0; color:var(--v7-ink,var(--v7-ink)); }
  .heading { display:flex; align-items:end; justify-content:space-between; gap:16px; flex-wrap:wrap; }
  h2,h3 { margin:0 0 8px; color:var(--v7-ink); letter-spacing:-.02em; }
  h2 { font-size:var(--v7-text-xl); }
  h3 { font-size:var(--v7-text-md); }
  p { color:var(--v7-muted,var(--v7-muted)); font-size:var(--v7-text-sm); line-height:1.65; margin:8px 0; }
  .controls { display:flex; gap:12px; align-items:end; flex-wrap:wrap; }
  label { display:grid; gap:6px; font-size:var(--v7-text-xs); font-weight:600; color:var(--v7-muted); }
  select,button { font:inherit; font-size:var(--v7-text-sm); padding:10px 14px; border:1px solid var(--v7-control-line,var(--v7-control-line)); border-radius:var(--v7-radius-control); background:var(--v7-surface,#fff); color:var(--v7-ink); min-height:44px; }
  button { cursor:pointer; font-weight:600; }
  button:hover:not(:disabled) { background:var(--v7-soft,var(--v7-tint)); border-color:var(--v7-accent,var(--v7-accent)); }
  button:disabled { opacity:.65; cursor:wait; }
  :focus-visible { outline:3px solid var(--v7-accent,var(--v7-accent)); outline-offset:3px; }
  .metrics,.breakdowns { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:16px; }
  .panel { background:var(--v7-surface,#fff); border:1px solid var(--v7-line,var(--v7-line)); border-radius:var(--v7-radius-panel); padding:20px; min-width:0; }
  .metrics h3 { color:var(--v7-muted); font-size:var(--v7-text-xs); font-weight:600; letter-spacing:0; }
  .metrics strong { font-size:var(--v7-text-figure); display:block; margin-top:12px; letter-spacing:-.035em; font-variant-numeric:tabular-nums; }
  .metrics p { margin-bottom:0; font-size:var(--v7-text-xs); }
  .panel ul { list-style:none; padding:0; margin:16px 0; }
  .panel li { display:flex; align-items:baseline; justify-content:space-between; gap:20px; padding:12px 0; border-bottom:1px solid var(--v7-line); font-size:var(--v7-text-sm); }
  .panel li:last-child { border-bottom:0; }
  .panel li span { overflow-wrap:anywhere; }
  .panel li strong { font-variant-numeric:tabular-nums; }
  .table-wrap { overflow-x:auto; border:1px solid var(--v7-line); border-radius:var(--v7-radius-control); margin-top:16px; }
  table { width:100%; border-collapse:collapse; text-align:left; }
  caption { text-align:left; padding:12px; font-size:var(--v7-text-xs); color:var(--v7-muted); border-bottom:1px solid var(--v7-line); }
  th,td { padding:12px; border-bottom:1px solid var(--v7-line); vertical-align:top; font-size:var(--v7-text-sm); overflow-wrap:anywhere; line-height:1.55; }
  thead th { background:var(--v7-canvas,var(--v7-canvas)); color:var(--v7-muted); font-size:var(--v7-text-xs); font-weight:600; }
  tbody th { font-weight:500; }
  tbody tr:last-child :is(th,td) { border-bottom:0; }
  tbody tr:hover { background:var(--v7-canvas,var(--v7-canvas)); }
  .failure { color:var(--v7-danger); background:var(--v7-danger-soft); padding:12px 14px; border-radius:var(--v7-radius-control); border:1px solid var(--v7-danger-line); }
  .note { font-size:var(--v7-text-xs); margin-top:18px; }
  .loading,.empty { padding:12px 14px; background:var(--v7-canvas,var(--v7-canvas)); border-radius:var(--v7-radius-control); font-size:var(--v7-text-sm); }
  .loading { margin:0; color:var(--v7-link); background:var(--v7-soft,var(--v7-tint)); }
  .empty { border:1px dashed var(--v7-line); margin-top:16px; }
  .check-summary { margin-top:20px; font-size:var(--v7-text-xs); font-weight:600; }
  .check-result { display:inline-block; padding:5px 8px; border-radius:var(--v7-radius-control); background:var(--v7-canvas,var(--v7-canvas)); color:var(--v7-muted); font-size:var(--v7-text-xs); font-weight:600; white-space:nowrap; }
  .check-result.passed { background:var(--v7-soft,var(--v7-tint)); color:var(--v7-link); }
  .check-result.attention { background:var(--v7-warning-soft); color:var(--v7-warning-ink); }
  @media(max-width:700px) { .metrics,.breakdowns { grid-template-columns:1fr; } .panel { padding:16px; } .controls { width:100%; } .controls label { flex:1 1 160px; } .controls select { width:100%; } th,td { min-width:110px; } }
</style>
