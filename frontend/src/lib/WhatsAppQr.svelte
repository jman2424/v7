<script lang="ts">
  import { businessLabel } from './businessLabel';
  import { onDestroy } from 'svelte';
  export let tenant: string;
  export let csrf: string;
  export let apiPrefix = '';
  export let whatsappSenders:string[]=[];
  let chosenSender='';
  let phone = '';
  let message = '';
  let busy = false;
  let error = '';
  let copied = '';
  let result: {link:string;image:string} | null = null;
  let generatedFor = '';
  $: if (result && generatedFor !== JSON.stringify([phone,message])) clearResult();
  $: if (chosenSender && !whatsappSenders.includes(chosenSender)) {
    chosenSender=''; phone=''; clearResult();
  }
  let controller: AbortController | undefined;
  onDestroy(() => controller?.abort());
  function clearResult() { result = null; copied = ''; error = ''; }
  function useSender(number:string) {
    if (busy || !whatsappSenders.includes(number)) return;
    clearResult(); chosenSender=number; phone=number;
  }
  async function generate() {
    if (busy) return;
    const requestedFor = JSON.stringify([phone,message]);
    clearResult(); busy = true;
    controller = new AbortController();
    const timer = setTimeout(() => controller?.abort(), 16000);
    try {
      const response = await fetch(apiPrefix+'/admin/api/whatsapp-qr?tenant='+encodeURIComponent(tenant), {
        method:'POST', credentials:'same-origin', signal:controller.signal,
        headers:{'Content-Type':'application/json','X-CSRF-Token':csrf}, body:JSON.stringify({phone,message})
      });
      const data = await response.json();
      if (!response.ok) throw new Error(response.status === 401 ? 'Your session expired. Sign in again.' : response.status === 403 ? 'Access denied or your session needs refreshing. Reload this page and try again.' : data.error || 'Could not generate the QR code.');
      if (requestedFor !== JSON.stringify([phone,message])) {
        error = 'The number or message changed while creating the code. Create it again with the current details.';
      } else {
        generatedFor = requestedFor;
        result = data;
      }
    } catch (failure) {
      error = controller.signal.aborted ? 'Generation timed out. Try again.' : failure instanceof Error ? failure.message : 'Could not generate the QR code.';
    } finally { clearTimeout(timer); busy = false; }
  }
  async function copyLink() {
    if (!result) return;
    try { await navigator.clipboard.writeText(result.link); copied = 'WhatsApp link copied.'; }
    catch { copied = 'Select the link below and copy it manually.'; }
  }
</script>

<section class="qr-page" aria-label="WhatsApp links and QR codes" id="whatsapp-share">
  <article class="panel">
    <h2>WhatsApp link &amp; QR code</h2>
    <p>Customers scan it to message {$businessLabel || tenant}. A QR code opens a chat. It does not activate the assistant.</p>
    <form on:submit|preventDefault={generate}>
      {#if whatsappSenders.length}
        <div class="senders" role="group" aria-label="Assigned Twilio numbers">
          {#each whatsappSenders as number}
            <button class="secondary" type="button" disabled={busy} aria-pressed={chosenSender===number} on:click={()=>useSender(number)}>Use <bdi>{number}</bdi></button>
          {/each}
        </div>
      {/if}
      <label>WhatsApp number<input type="tel" bind:value={phone} on:input={()=>{chosenSender='';clearResult();}} placeholder="+44 7700 900123" autocomplete="tel" maxlength="40" required disabled={busy} /><small>Include the country code, for example +44. For Meta, enter the customer-facing number. Keep the phone number ID for setup.</small></label>
      <label>Suggested first message (optional)<textarea bind:value={message} on:input={clearResult} maxlength="160" rows="3" placeholder="Hi, I would like to find out more." disabled={busy}></textarea><small>{message.length}/160</small></label>
      <button type="submit" disabled={busy}>{busy ? 'Creating…' : 'Create QR code'}</button>
    </form>
    {#if error}<p class="error" role="alert">{error}</p>{/if}
  </article>
  {#if result}
    <article class="panel result" aria-label="Generated WhatsApp QR code">
      <h2>Ready to download</h2>
      <img src={result.image} alt={'QR code opening WhatsApp for '+phone} width="320" height="320" />
      <div class="actions"><a class="button" href={result.image} download={`${tenant}-whatsapp-qr.svg`}>Download QR (SVG)</a><button class="secondary" on:click={copyLink}>Copy WhatsApp link</button>{#if result.link.startsWith('https://wa.me/')}<a href={result.link} target="_blank" rel="noopener noreferrer">Open chat</a>{/if}</div>
      <label>WhatsApp destination<input readonly value={result.link} /></label>
      {#if copied}<p role="status">{copied}</p>{/if}
      <p>Scan it yourself before you print it. A new number needs a new code.</p>
    </article>
  {/if}
</section>

<style>
  .qr-page {display:grid;gap:20px;min-width:0;overflow-wrap:anywhere}
  .qr-page {scroll-margin-top:28px}
  .panel {padding:24px;background:var(--v7-surface);border:1px solid var(--v7-line);border-radius:var(--v7-radius, 18px);min-width:0;box-shadow:var(--v7-card-shadow, 0 8px 28px #203b3008);}
  h2 {margin:0;font-size:var(--v7-text-xl)} p {color:var(--v7-muted);line-height:1.6}
  form,label {display:grid;gap:8px} form {gap:20px} label {font-size:var(--v7-text-sm);font-weight:600;min-width:0}
  input,textarea {box-sizing:border-box;width:100%;min-width:0;padding:12px;border:1px solid var(--v7-control-line, var(--v7-control-line));border-radius:var(--v7-radius-panel);font:inherit;color:var(--v7-ink);background:var(--v7-surface)}
  textarea {resize:vertical} small {font-size:var(--v7-text-sm);font-weight:400;color:var(--v7-muted);line-height:1.5}
  button,.button {display:inline-block;justify-self:start;min-height:44px;box-sizing:border-box;padding:12px 16px;border:1px solid var(--v7-accent);border-radius:var(--v7-radius-panel);background:var(--v7-accent);color:white;font:600 14px system-ui;cursor:pointer;text-decoration:none}
  button:disabled {opacity:.6;cursor:wait} .secondary {background:var(--v7-surface);color:var(--v7-link)} a {color:var(--v7-link)}
  .actions {display:flex;flex-wrap:wrap;align-items:center;gap:16px;margin:16px 0}
  .senders {display:flex;flex-wrap:wrap;gap:8px}.senders [aria-pressed=true]{background:var(--v7-mint-soft);border-color:var(--v7-accent)}
  .result img {display:block;width:min(320px,100%);height:auto;margin:20px auto;background:#ffffff;padding:12px;border:1px solid var(--v7-line);border-radius:var(--v7-radius-panel);}
  .error {color:var(--v7-danger)} :is(button,a,input,textarea):focus-visible {outline:3px solid var(--v7-focus);outline-offset:3px}
  @media(max-width:600px) {.panel{padding:16px}}
</style>
