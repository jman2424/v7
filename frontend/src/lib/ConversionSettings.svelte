<script lang="ts">
  import { t } from './i18n';
  import { onMount } from 'svelte';

  export let tenant: string;
  export let csrf: string;
  export let apiPrefix = '';
  export let canEdit = false;

  type Slot = { id: string; label: string; start_at: string };
  type Settings = { consultation: { enabled: boolean; slots: Slot[]; manage_bookings?: boolean }; quote: { enabled: boolean }; callback: { enabled: boolean }; team_support_url?: string; booking_url?: string };
  type Request = { reference: string; action: string; status: string; slot_label?: string; name: string; contact: string; details: string; created_at: string };
  let settings: Settings = { consultation: { enabled: false, slots: [] }, quote: { enabled: false }, callback: { enabled: false } };
  let requests: Request[] = [];
  let loading = true;
  let loaded = false;
  let busy = false;
  let status = '';
  let failed = false;
  const query = () => `?tenant=${encodeURIComponent(tenant)}`;

  async function load() {
    loading = true;
    failed = false;
    status = '';
    try {
      const [setup, history] = await Promise.all([
        fetch(`${apiPrefix}/admin/api/sales-actions${query()}`, { credentials: 'same-origin' }),
        fetch(`${apiPrefix}/admin/api/action-requests${query()}`, { credentials: 'same-origin' })
      ]);
      if (!setup.ok || !history.ok) throw new Error('Could not load customer action settings.');
      const saved = await setup.json() as Settings;
      settings = { ...saved, team_support_url: saved.team_support_url || '', booking_url: saved.booking_url || '' };
      requests = (await history.json() as { requests: Request[] }).requests || [];
      loaded = true;
    } catch (error) {
      loaded = false;
      failed = true;
      status = error instanceof Error ? error.message : 'Could not load customer action settings.';
    } finally {
      loading = false;
    }
  }

  function localTime(value: string): string {
    if (!value) return '';
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return '';
    const local = new Date(date.getTime() - date.getTimezoneOffset() * 60000);
    return local.toISOString().slice(0, 16);
  }

  function updateTime(slot: Slot, value: string) {
    const date = new Date(value);
    slot.start_at = value && !Number.isNaN(date.getTime()) ? date.toISOString() : '';
    settings = settings;
  }

  function addSlot() {
    settings.consultation.slots = [...settings.consultation.slots, {
      id: `slot_${Date.now()}`, label: '', start_at: ''
    }];
    settings = settings;
  }

  function removeSlot(id: string) {
    settings.consultation.slots = settings.consultation.slots.filter(slot => slot.id !== id);
    settings = settings;
  }

  async function save() {
    if (!canEdit || busy || !loaded) return;
    busy = true;
    failed = false;
    status = 'Saving customer actions…';
    try {
      const response = await fetch(`${apiPrefix}/admin/api/sales-actions${query()}`, {
        method: 'PUT', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf },
        body: JSON.stringify(settings)
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.error || 'Could not save customer actions.');
      settings = { ...data.settings, team_support_url: data.settings.team_support_url || '', booking_url: data.settings.booking_url || '' };
      status = 'Saved. Enabled actions are available in the customer widget.';
    } catch (error) {
      failed = true;
      status = error instanceof Error ? error.message : 'Could not save customer actions.';
    } finally {
      busy = false;
    }
  }

  onMount(load);
</script>

<section class="actions" aria-labelledby="customer-actions-heading">
  <header><div><h2 id="customer-actions-heading">Customer next steps</h2><p>Enable only the actions this business can fulfil. Confirmed consultation times are reserved once; requests without a selected time still need staff follow-up.</p></div></header>
  {#if loading}<p class="notice" role="status">Loading customer actions…</p>
  {:else}
    <form on:submit|preventDefault={save}>
      <fieldset disabled={!canEdit || busy || !loaded}>
      <label class="toggle"><input type="checkbox" bind:checked={settings.consultation.enabled} />Book consultations</label>
      <label class="toggle"><input type="checkbox" bind:checked={settings.consultation.manage_bookings} />Allow customers to change or cancel V7 appointments before they start</label>
      <p>Enable this only when it matches your cancellation policy. It applies to V7 appointment slots and does not change external calendars, take payments or issue refunds.</p>
      {#if settings.consultation.enabled}
        <div class="slots"><div class="slot-heading"><h3>Available time slots</h3><button type="button" on:click={addSlot}>Add time</button></div>
          <p>Times use your computer's local time zone. A slot confirms only after the customer submits it successfully.</p>
          {#each settings.consultation.slots as slot (slot.id)}
            <div class="slot"><label>Label<input bind:value={slot.label} maxlength="120" placeholder="Introductory consultation" required /></label>
              <label>Start time<input type="datetime-local" value={localTime(slot.start_at)} on:change={(event) => updateTime(slot, event.currentTarget.value)} required /></label>
              <button type="button" on:click={() => removeSlot(slot.id)} aria-label={`Remove ${slot.label || 'time slot'}`}>{$t("Remove")}</button></div>
          {/each}
        </div>
      {/if}
      <label class="toggle"><input type="checkbox" bind:checked={settings.quote.enabled} />Request quotes</label>
      <label class="toggle"><input type="checkbox" bind:checked={settings.callback.enabled} />Request callbacks</label>
      <div class="slots"><label>Booking page link
        <input type="url" bind:value={settings.booking_url} placeholder="https://your-business.example/book" maxlength="1024" />
      </label><p>Paste the booking page you already use, such as Fresha, Calendly or your own site. The widget shows a Book here button, and the assistant can point customers to that page. Opening it does not create a V7 appointment or change an external calendar. Leave it blank to hide the button.</p></div>
      <div class="slots"><label>Team support link
        <input type="url" bind:value={settings.team_support_url} placeholder="https://your-business.example/support" maxlength="1024" />
      </label><p>Use your public support page or live chat link. Visitors can open it to reach your team when the assistant cannot help. V7 does not send the conversation to that website. Leave it blank to hide the link. Enable callbacks if your team can review and return them.</p></div>
      <div class="footer"><button type="submit" disabled={busy}>{busy ? 'Saving…' : 'Save next steps'}</button><span class:error={failed} role="status">{status}</span></div>
      </fieldset>
      {#if !canEdit}<p>You have viewing access. Ask your owner to update customer next steps.</p>{/if}
    </form>
    <div class="requests"><div class="slot-heading"><h3>Recent customer requests</h3><button type="button" on:click={load}>{$t("Refresh")}</button></div>
      {#each requests as item}<article><strong>{item.action} · {item.status}</strong><span>{item.name} · {item.contact}</span>{#if item.slot_label}<span>{item.slot_label}</span>{/if}{#if item.details}<p>{item.details}</p>{/if}<small>{new Date(item.created_at).toLocaleString()} · {item.reference}</small></article>
      {:else}<p>No requests recorded yet.</p>{/each}
    </div>
  {/if}
</section>

<style>
  .actions { border:1px solid var(--v7-line); border-radius:var(--v7-radius-panel); background:var(--v7-surface);box-shadow:var(--v7-card-shadow, 0 8px 28px #203b3008);}
  header, form, .requests { padding:24px; }
  header { border-bottom:1px solid var(--v7-line); }
  h2, h3, p { margin:0; }
  h2 { margin-bottom:8px; font-size:var(--v7-text-xl); } h3 { font-size:var(--v7-text-md); }
  p, small { color:var(--v7-muted); font-size:var(--v7-text-sm); line-height:1.5; }
  form { display:grid; gap:15px; }
  fieldset {display:grid;gap:15px;border:0;padding:0;margin:0;min-width:0}
  .toggle { display:flex; align-items:center; gap:9px; font-weight:700; }
  .toggle input { width:17px; height:17px; accent-color:var(--v7-accent); }
  .slots { display:grid; gap:12px; padding:16px; border:1px solid var(--v7-line); border-radius:var(--v7-radius-panel);background:var(--v7-soft, var(--v7-tint));}
  .slot-heading, .footer { display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:12px; }
  .slot { display:grid; grid-template-columns:minmax(120px,1fr) minmax(170px,1fr) auto; align-items:end; gap:10px; }
  .slot label, .slots > label { display:grid; gap:5px; font-size:var(--v7-text-sm); font-weight:700; color:var(--v7-ink); }
  .slot input, .slots input { width:100%; min-height:44px; padding:10px; border:1px solid var(--v7-control-line); border-radius:var(--v7-radius-panel); background:var(--v7-surface); color:var(--v7-ink); }
  button { min-height:44px; padding:7px 12px; border:1px solid var(--v7-control-line); border-radius:var(--v7-radius-panel); color:var(--v7-ink); background:var(--v7-surface); font-weight:700; cursor:pointer; }
  button[type=submit] { color:#fff; background:var(--v7-accent); border-color:var(--v7-accent); }
  button:disabled { opacity:.55; cursor:default; }
  button:focus-visible, input:focus-visible { outline:3px solid var(--v7-focus); outline-offset:2px; }
  .error { color:var(--v7-danger); }
  .requests { border-top:1px solid var(--v7-line); }
  .requests article { display:grid; gap:7px; padding:16px 0; border-bottom:1px solid var(--v7-line); font-size:var(--v7-text-sm); overflow-wrap:anywhere;line-height:1.6;}
  .requests article strong { text-transform:capitalize; }
  .requests article p { color:var(--v7-ink); }
  @media (max-width:650px) { .slot { grid-template-columns:1fr; } }
</style>
