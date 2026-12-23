<script lang="ts">
  import { onMount, onDestroy, tick } from 'svelte';
  import { t, language } from './i18n';

  export let tenant: string;
  export let csrf: string;
  export let apiPrefix = '';
  export let channel: 'chat' | 'whatsapp' | 'phone' | 'email' = 'chat';
  export let phonePreview = false;
  phonePreview ||= channel === 'phone';
  let ended = false;
  let callLanguage = 'en-GB';
  type Message = { id: number; from: 'You' | 'Agent'; text: string; links?: {label:string;url:string;clicked?:boolean}[]; seconds?: string; outcome?: string; source?: string; html?: string; warning?: string };
  type Recognition = {
    lang: string; interimResults: boolean;
    start(): void; abort(): void; stop(): void;
    onstart: (() => void) | null; onend: (() => void) | null;
    onerror: ((event: { error: string }) => void) | null;
    onresult: ((event: { results: { [index: number]: { [index: number]: { transcript: string } } } }) => void) | null;
  };
  let draft = '';
  let messages: Message[] = [];
  const initialQuestions = ['What products or services can you help with?', 'How can I get a quote or make a booking?', 'What are your opening hours?'];
  let suggestions = initialQuestions;
  let token = '';
  let busy = false;
  let error = '';
  let voiceStatus = '';
  let readAloud = false;
  let canReadAloud = false;
  let canDictate = false;
  let listening = false;
  let dictationStarting = false;
  let speechConstructor: (new () => Recognition) | undefined;
  let recognition: Recognition | undefined;
  let dictationTimer: number | undefined;
  let speakingMessageId: number | null = null;
  let speechGeneration = 0;
  let nextMessageId = 0;
  let disposed = false;
  let controller: AbortController | undefined;
  let transcript: HTMLDivElement;
  let composer: HTMLTextAreaElement;

  onMount(() => {
    canReadAloud = 'speechSynthesis' in window && typeof SpeechSynthesisUtterance === 'function';
    if (phonePreview) readAloud = canReadAloud;
    const speechWindow = window as unknown as { SpeechRecognition?: new () => Recognition; webkitSpeechRecognition?: new () => Recognition };
    speechConstructor = speechWindow.SpeechRecognition || speechWindow.webkitSpeechRecognition;
    const policy = (document as unknown as { featurePolicy?: { allowsFeature(name: string): boolean } }).featurePolicy;
    canDictate = Boolean(speechConstructor && window.isSecureContext && policy?.allowsFeature('microphone') !== false);
    if (!canDictate) {
      voiceStatus = 'Microphone dictation is unavailable in this browser. You can still type your questions.';
    }
    const cancelVoice = () => { cancelDictation(); stopPlayback(); };
    const onVisibilityChange = () => { if (document.hidden) cancelVoice(); };
    window.addEventListener('pagehide', cancelVoice);
    document.addEventListener('visibilitychange', onVisibilityChange);
    return () => {
      window.removeEventListener('pagehide', cancelVoice);
      document.removeEventListener('visibilitychange', onVisibilityChange);
    };
  });
  onDestroy(() => {
    disposed = true;
    controller?.abort();
    controller = undefined;
    cancelDictation();
    stopPlayback();
  });

  function cancelDictation() {
    const activeRecognition = recognition;
    recognition = undefined;
    listening = false;
    dictationStarting = false;
    if (['Listening…', 'Starting microphone…', 'Finishing dictation…'].includes(voiceStatus)) voiceStatus = '';
    if (dictationTimer !== undefined) window.clearTimeout(dictationTimer);
    dictationTimer = undefined;
    if (activeRecognition) {
      activeRecognition.onstart = null;
      activeRecognition.onend = null;
      activeRecognition.onerror = null;
      activeRecognition.onresult = null;
      activeRecognition.abort();
    }
  }

  function stopPlayback() {
    speechGeneration++;
    speakingMessageId = null;
    if (canReadAloud) window.speechSynthesis.cancel();
    if (voiceStatus === 'Reading reply aloud…') voiceStatus = '';
  }

  function listenToReply(message: Message) {
    if (!canReadAloud || disposed) return;
    if (speakingMessageId === message.id) { stopPlayback(); voiceStatus = 'Audio stopped.'; return; }
    cancelDictation();
    stopPlayback();
    const generation = speechGeneration;
    const speech = new SpeechSynthesisUtterance(message.text);
    speech.lang = phonePreview ? callLanguage : document.documentElement.lang || 'en-GB';
    speakingMessageId = message.id;
    voiceStatus = 'Reading reply aloud…';
    speech.onend = () => {
      if (disposed || generation !== speechGeneration) return;
      speakingMessageId = null;
      if (voiceStatus === 'Reading reply aloud…') voiceStatus = '';
    };
    speech.onerror = event => {
      if (disposed || generation !== speechGeneration) return;
      speakingMessageId = null;
      if (event.error !== 'canceled' && event.error !== 'interrupted') voiceStatus = 'Audio could not play. The reply is shown in the conversation.';
    };
    try { window.speechSynthesis.speak(speech); }
    catch {
      speakingMessageId = null;
      voiceStatus = 'Audio could not play. The reply is shown in the conversation.';
    }
  }

  function finishDictation() {
    window.clearTimeout(dictationTimer);
    dictationTimer = undefined;
    if (!recognition) return;
    voiceStatus = 'Finishing dictation…';
    recognition.stop();
  }

  function dictate() {
    if (listening) { finishDictation(); return; }
    if (!canDictate || !speechConstructor || busy || dictationStarting || disposed) return;
    stopPlayback();
    try {
      const activeRecognition = new speechConstructor();
      recognition = activeRecognition;
      activeRecognition.lang = phonePreview ? callLanguage : document.documentElement.lang || 'en-GB';
      activeRecognition.interimResults = false;
      dictationStarting = true;
      voiceStatus = 'Starting microphone…';
      activeRecognition.onstart = () => {
        if (recognition !== activeRecognition || disposed) return;
        listening = true; dictationStarting = false; voiceStatus = 'Listening…';
        dictationTimer = window.setTimeout(finishDictation, 30000);
      };
      activeRecognition.onresult = event => {
        if (recognition !== activeRecognition || busy || disposed) return;
        const text = event.results[0]?.[0]?.transcript;
        if (typeof text === 'string') {
          draft = (draft + ' ' + text).trim().slice(0, 4000);
          voiceStatus = 'Review the text, then press Send.';
        }
      };
      activeRecognition.onerror = event => {
        if (recognition !== activeRecognition || disposed) return;
        const messages: Record<string, string> = {
          'not-allowed': 'Microphone permission was denied. Allow microphone access in your browser settings, or type instead.',
          'service-not-allowed': 'Your browser speech service is unavailable. You can type instead.',
          'audio-capture': 'No microphone was found. Check your device, or type instead.',
          'no-speech': 'No speech was detected. Try again, or type your question.'
        };
        voiceStatus = messages[event.error] || 'Dictation could not finish. Please try again or type.';
      };
      activeRecognition.onend = () => {
        if (recognition !== activeRecognition || disposed) return;
        window.clearTimeout(dictationTimer); dictationTimer = undefined;
        recognition = undefined; listening = false; dictationStarting = false;
        if (['Listening…', 'Starting microphone…', 'Finishing dictation…'].includes(voiceStatus)) voiceStatus = 'Review the text, then press Send.';
      };
      activeRecognition.start();
    } catch {
      cancelDictation();
      voiceStatus = 'Microphone could not start. Try again or type your question.';
    }
  }

  function markLinkClicked(messageId: number, url: string) {
    messages = messages.map(message => message.id === messageId
      ? {...message, links: message.links?.map(link => link.url === url ? {...link, clicked: true} : link)} : message);
  }

  function restart() {
    controller?.abort();
    controller = undefined;
    cancelDictation();
    stopPlayback();
    ended = false; token = ''; messages = []; draft = ''; error = ''; busy = false;
    if (canDictate) voiceStatus = '';
    suggestions = initialQuestions;
    composer?.focus();
  }

  function press(key: string) { draft = key; void send(); }

  async function send() {
    const starting = phonePreview && !token;
    const text = starting ? 'start' : draft.trim();
    const startedAt = Date.now();
    if (busy || !text || text.length > 4000) return;
    cancelDictation();
    stopPlayback();
    const replySpeechGeneration = speechGeneration;
    const request = new AbortController();
    controller = request;
    busy = true; error = ''; draft = '';
    if (!starting) messages = [...messages, { id: ++nextMessageId, from: 'You', text }];
    await tick();
    if (request.signal.aborted || controller !== request || disposed) return;
    transcript.scrollTop = transcript.scrollHeight;
    let timedOut = false;
    const timeout = window.setTimeout(() => { timedOut = true; request.abort(); }, 45000);
    try {
      const response = await fetch(apiPrefix + '/admin/api/test-agent?tenant=' + encodeURIComponent(tenant), {
        method: 'POST', credentials: 'same-origin', signal: request.signal,
        headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf },
        body: JSON.stringify({ message: text, preview: phonePreview ? 'phone' : channel, conversation_token: token || undefined })
      });
      const data = await response.json().catch(() => ({}));
      if (request.signal.aborted || controller !== request || disposed) return;
      if (!response.ok) {
        if (response.status === 401 || data.error === 'csrf_failed') throw new Error('Your session expired. Reload this page and sign in again.');
        if (['test_conversation_expired', 'invalid_test_conversation'].includes(data.error)) { token = ''; throw new Error('This test conversation expired. Start a new conversation and try again.'); }
        if (data.error === 'tester_daily_limit') throw new Error('You’ve used today’s 10 free test messages. The allowance resets at 00:00 UTC. Paid accounts are exempt.');
        if (response.status === 429) throw new Error('Too many requests. Wait a moment, then try again.');
        throw new Error('The agent could not complete this test. Try again or start a new conversation.');
      }
      token = data.conversation_token;
      if (phonePreview && typeof data.language === 'string') callLanguage = data.language;
      ended = phonePreview && data.ended === true;
      const reply = data.reply ? String(data.reply) : $t('No reply was returned.');
      const links = Array.isArray(data.actions) ? data.actions.filter((item: unknown): item is {type:string;label:string;url:string} => {
        if (!item || typeof item !== 'object') return false;
        const value = item as {type?:unknown;label?:unknown;url?:unknown};
        if (value.type !== 'navigate' || typeof value.label !== 'string' || typeof value.url !== 'string') return false;
        try { const url = new URL(value.url); return url.protocol === 'https:' && !url.username && !url.password; } catch { return false; }
      }).slice(0,3) : [];
      const message: Message = { id: ++nextMessageId, from: 'Agent', text: reply, links,
        seconds: starting ? '' : ((Date.now() - startedAt) / 1000).toFixed(1),
        outcome: typeof data.outcome === 'string' && data.outcome !== 'answer' ? data.outcome : '',
        source: typeof data.source === 'string' ? data.source : '',
        html: typeof data.html === 'string' ? data.html : '',
        warning: typeof data.warning === 'string' ? data.warning : '' };
      messages = [...messages, message];
      if (Array.isArray(data.agent?.suggested_replies)) suggestions = data.agent.suggested_replies.filter((item: unknown): item is string => typeof item === 'string').slice(0, 3);
      if (readAloud && canReadAloud && speechGeneration === replySpeechGeneration && !document.hidden) listenToReply(message);
      await tick();
      transcript.scrollTop = transcript.scrollHeight;
    } catch (failure) {
      if (controller === request && !disposed && (!request.signal.aborted || timedOut)) {
        const safeErrors = ['Your session expired. Reload this page and sign in again.', 'This test conversation expired. Start a new conversation and try again.', 'You’ve used today’s 10 free test messages. The allowance resets at 00:00 UTC. Paid accounts are exempt.', 'Too many requests. Wait a moment, then try again.', 'The agent could not complete this test. Try again or start a new conversation.'];
        error = timedOut ? 'The test took too long. Try again or start a new conversation.' : failure instanceof Error && safeErrors.includes(failure.message) ? failure.message : 'The test could not complete.';
        draft = text;
      }
    } finally {
      window.clearTimeout(timeout);
      if (controller === request && !disposed) { busy = false; await tick(); composer?.focus(); }
    }
  }
</script>

<section class="test-card" lang={$language} dir={$language==='ar'?'rtl':'ltr'} aria-label={$t("Agent testing")}>
  <div class="transcript" class:blank={!messages.length && !busy} bind:this={transcript} role="log" aria-label={$t("Test conversation")} aria-live="polite" aria-busy={busy}>
    {#each messages as message (message.id)}<article class:customer={message.from === 'You'}><strong>{$t(message.from)}</strong><p>{message.text}</p>{#if message.links?.length}<div class="navigation-links">{#each message.links as link}<a href={link.url} target="_blank" rel="noopener noreferrer" aria-label={link.clicked ? link.label + " — Clicked" : link.label} on:click={() => markLinkClicked(message.id, link.url)}>{link.label}{link.clicked ? " · Clicked" : " ↗"}</a>{/each}</div>{/if}{#if message.warning}<p class="error">{$t(message.warning)}</p>{/if}{#if message.html}<details><summary>{$t('See the email design')}</summary><iframe title={$t('Email preview')} sandbox="" srcdoc={message.html}></iframe></details>{/if}{#if message.from === 'Agent'}{#if message.seconds}<small class="facts">{message.seconds + 's'}{message.outcome ? ' · ' + message.outcome : ''}{message.source ? ' · ' + message.source : ''}</small>{/if}<button class="reply-audio" type="button" disabled={!canReadAloud || busy} aria-label={$t(speakingMessageId === message.id ? 'Stop reading this reply' : 'Read this reply aloud')} aria-pressed={speakingMessageId === message.id} on:click={() => listenToReply(message)}><svg width="16" height="16" viewBox="0 0 24 24" fill="none" aria-hidden="true">{#if speakingMessageId === message.id}<rect x="6" y="6" width="12" height="12" rx="1" fill="currentColor" />{:else}<path d="m12 4-5 4H3v8h4l5 4V4Zm4 4a6 6 0 0 1 0 8m3-11a10 10 0 0 1 0 14" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/>{/if}</svg>{$t(speakingMessageId === message.id ? 'Stop audio' : 'Listen')}</button>{/if}</article>
    {:else}<div class="empty"><h3>{$t(phonePreview ? 'Call your assistant' : 'Ask what a customer would ask')}</h3><p>{$t(phonePreview ? 'Type or say what a caller would. Replies are read in your browser’s voice, not the voice callers hear.' : 'Then ask a follow-up to check it remembers.')}</p></div>{/each}
    {#if busy}<p class="waiting" role="status"><span class="reply-indicator" aria-hidden="true"></span>{$t("The agent is replying…")}</p>{/if}
  </div>
  {#if phonePreview && (!token || ended)}<div class="start"><button class="send" type="button" disabled={busy} on:click={()=>{restart(); void send();}}>{$t(ended ? 'Start another test call' : 'Start test call')}</button>{#if error}<p class="error" role="alert">{$t(error)}</p>{/if}</div>{:else}
  <form on:submit|preventDefault={send}>
    {#if phonePreview}<div class="suggestions"><button type="button" disabled={busy} on:click={() => press('0')}>{$t('Press 0 for your team')}</button><button type="button" disabled={busy} on:click={() => press('9')}>{$t('Press 9 to hang up')}</button></div>{:else if suggestions.length}<div class="suggestions" aria-label={$t("Suggested test questions")}>{#each suggestions as question}<button type="button" disabled={busy} on:click={() => { draft = $t(question); void send(); }}>{$t(question)}</button>{/each}</div>{/if}
    <label class="sr" for="test-message">{$t("Your message")}</label>
    <textarea id="test-message" bind:this={composer} bind:value={draft} maxlength="4000" rows="2" placeholder={$t(canDictate ? 'Type a question or use the microphone…' : 'Type a question')} required disabled={busy} on:keydown={(event) => { if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) { event.preventDefault(); void send(); } }}></textarea>
    <div class="actions"><div class="voice-controls"><button class="microphone" type="button" disabled={!canDictate || busy || dictationStarting} aria-label={$t(listening ? 'Stop microphone dictation' : 'Start microphone dictation')} aria-pressed={listening} on:click={dictate}><svg width="18" height="18" viewBox="0 0 24 24" fill="none" aria-hidden="true">{#if listening}<rect x="6" y="6" width="12" height="12" rx="1" fill="currentColor" />{:else}<rect x="9" y="2" width="6" height="12" rx="3" stroke="currentColor" stroke-width="1.6"/><path d="M5 10v2a7 7 0 0 0 14 0v-2M12 19v3m-4 0h8" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/>{/if}</svg>{$t(listening ? 'Stop listening' : dictationStarting ? 'Starting…' : 'Use microphone')}</button><label class="read-aloud"><input type="checkbox" bind:checked={readAloud} disabled={!canReadAloud} on:change={(event) => { if (!event.currentTarget.checked) stopPlayback(); }} />{$t("Read new replies aloud")}</label></div><button class="send" type="submit" disabled={busy || !draft.trim()}>{$t(busy ? 'Sending…' : 'Send')}</button></div>
    {#if error}<p class="error" role="alert">{$t(error)}</p>{/if}
    {#if voiceStatus && canDictate}<p class="hint" role="status">{$t(voiceStatus)}</p>{/if}
  </form>{/if}
  <footer><p>{$t('AI assistant. Replies may be AI-generated and can contain mistakes.')} {$t('Read-aloud uses a synthetic voice.')} {$t('Uses AI credit. Unpaid accounts get 10 test messages a day.')}</p>{#if messages.length}<button type="button" on:click={restart}>{$t("New conversation")}</button>{/if}</footer>
</section>

<style>
  .test-card { min-width:0; background:var(--v7-surface); color:var(--v7-ink); overflow-wrap:anywhere; }
  h3 { margin:0 0 10px; font-size:var(--v7-text-lg); font-weight:650; letter-spacing:-.015em; }
  p { margin:0; line-height:1.65; }
  .empty p { color:var(--v7-muted, var(--v7-muted)); font-size:var(--v7-text-sm); }
  button { border:1px solid var(--v7-control-line, var(--v7-control-line)); border-radius:var(--v7-radius-control); min-height:44px; padding:10px 14px; background:var(--v7-surface, #fff); color:var(--v7-ink, var(--v7-ink)); font-size:var(--v7-text-sm); font-weight:600; }
  button:hover:not(:disabled) { background:var(--v7-soft, var(--v7-tint)); border-color:var(--v7-accent, var(--v7-accent)); }
  button:disabled { opacity:.55; cursor:default; }
  button[aria-pressed='true'] { background:var(--v7-soft, var(--v7-tint)); border-color:var(--v7-accent, var(--v7-accent)); }
  button:focus-visible, textarea:focus-visible, input:focus-visible { outline:3px solid var(--v7-focus); outline-offset:3px; }
  .transcript { height:clamp(280px, 40vh, 480px); overflow-y:auto; padding:28px; background:var(--v7-canvas, var(--v7-canvas)); }
  article { max-width:86%; width:fit-content; margin-bottom:18px; padding:16px 18px; background:var(--v7-surface, #fff); border:1px solid var(--v7-line, var(--v7-line)); border-radius:var(--v7-radius-panel); border-end-start-radius:4px; font-size:var(--v7-text-sm); line-height:1.65; }
  article strong { display:block; margin-bottom:7px; font-size:var(--v7-text-xs); font-weight:700; color:var(--v7-link); letter-spacing:.025em; }
  article p { white-space:pre-wrap; max-width:68ch; overflow-wrap:anywhere; }
  .reply-audio, .microphone { display:inline-flex; align-items:center; justify-content:center; gap:8px; }
  .reply-audio { margin-top:12px; padding:8px 10px; font-size:var(--v7-text-xs); background:transparent; }
  article.customer { margin-inline-start:auto; background:var(--v7-soft, var(--v7-tint)); border-color:var(--v7-tint-line); border-end-start-radius:12px; border-end-end-radius:4px; }
  article.customer strong { color:var(--v7-ink, var(--v7-ink)); }
  .empty { max-width:50ch; margin:22px auto; text-align:center; padding:28px 16px; }
  .waiting { display:flex; align-items:center; gap:10px; width:fit-content; padding:12px 16px; background:var(--v7-surface, #fff); border:1px solid var(--v7-line, var(--v7-line)); border-radius:var(--v7-radius-panel); color:var(--v7-muted, var(--v7-muted)); font-size:var(--v7-text-sm); }
  .reply-indicator { width:14px; height:14px; border:2px solid var(--v7-tint-line); border-top-color:var(--v7-accent, var(--v7-accent)); border-radius:50%; animation:reply-spin .8s linear infinite; }
  form { display:grid; gap:12px; padding:24px; border-top:1px solid var(--v7-line, var(--v7-line)); }
  label { color:var(--v7-ink, var(--v7-ink)); font-size:var(--v7-text-sm); font-weight:600; }
  textarea { width:100%; min-width:0; min-height:64px; resize:vertical; padding:12px 14px; border:1px solid var(--v7-control-line, var(--v7-control-line)); border-radius:var(--v7-radius-control); color:var(--v7-ink, var(--v7-ink)); background:var(--v7-surface, #fff); line-height:1.6; }
  textarea::placeholder { color:var(--v7-muted, var(--v7-muted)); }
  .navigation-links { display:flex; flex-wrap:wrap; gap:8px; margin-top:12px; }
  .navigation-links a { border:1px solid var(--v7-accent); border-radius:var(--v7-radius-control); padding:10px 14px; color:var(--v7-link); text-decoration:none; font-weight:600; }
  .suggestions, .actions, .voice-controls { display:flex; flex-wrap:wrap; gap:10px; align-items:center; }
  .suggestions { margin-bottom:4px; }
  .suggestions button { min-height:40px; padding:8px 12px; font-size:var(--v7-text-xs); font-weight:500; color:var(--v7-link); background:var(--v7-soft, var(--v7-tint)); border-color:var(--v7-tint-line); }
  .actions { justify-content:space-between; }
  .voice-controls { gap:12px; }
  .read-aloud { display:inline-flex; align-items:center; gap:8px; min-height:44px; padding:4px 0; font-size:var(--v7-text-xs); font-weight:500; color:var(--v7-muted, var(--v7-muted)); cursor:pointer; }
  .read-aloud input { width:17px; height:17px; accent-color:var(--v7-accent, var(--v7-accent)); }
  .send { min-width:104px; padding-inline:24px; background:var(--v7-accent, var(--v7-accent)); color:#fff; border-color:var(--v7-accent, var(--v7-accent)); }
  .send:hover:not(:disabled) { background:var(--v7-accent-hover); border-color:var(--v7-accent-hover); }
  .hint, .facts { color:var(--v7-muted, var(--v7-muted)); font-size:var(--v7-text-xs); }
  .error { padding:12px 14px; border:1px solid var(--v7-danger-line); border-radius:var(--v7-radius-control); background:var(--v7-danger-soft); color:var(--v7-danger); font-size:var(--v7-text-sm); }
  @keyframes reply-spin { to { transform:rotate(360deg); } }
  @media (prefers-reduced-motion:reduce) { .reply-indicator { animation:none; } }
  @media (max-width:600px) { form, .transcript { padding:18px; } .transcript { height:300px; } .empty { margin-block:10px; padding:18px 8px; } article { max-width:95%; padding:14px; } .send { width:100%; } .voice-controls { width:100%; justify-content:space-between; } .suggestions { gap:8px; } }
  .transcript.blank { height:auto; }
  .facts { display:block; margin-top:10px; font-variant-numeric:tabular-nums; }
  details summary { min-height:44px; align-content:center; font-size:var(--v7-text-xs); color:var(--v7-link); cursor:pointer; }
  iframe { width:100%; min-height:260px; border:1px solid var(--v7-line); border-radius:var(--v7-radius-control); background:#fff; }
  .start { padding:20px 24px; border-top:1px solid var(--v7-line); display:grid; gap:12px; justify-items:start; }
  footer { display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:12px; padding:10px 24px; border-top:1px solid var(--v7-line); }
  footer p { flex:1 1 300px; font-size:var(--v7-text-xs); color:var(--v7-muted); }
  .sr { position:absolute; width:1px; height:1px; overflow:hidden; clip-path:inset(50%); }
</style>
