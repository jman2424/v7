(() => {
  // Recorded codecs vary by browser. Upload one bounded, mono PCM segment so
  // the server can verify duration before it reserves paid transcription credit.
  const verifiedWav = async (audio, signal) => {
    const Audio = window.AudioContext || window.webkitAudioContext;
    if (!Audio || !audio.size || audio.size > 10 * 1024 * 1024) throw new Error("Recording cannot be converted. Try a shorter message or type it.");
    const aborted = () => { const error = new Error("Audio conversion stopped."); error.name = "AbortError"; return error; };
    if (signal.aborted) throw aborted();
    const context = new Audio({sampleRate: 16000});
    let timer, abort;
    try {
      const decoded = await Promise.race([
        audio.arrayBuffer().then(bytes => context.decodeAudioData(bytes)),
        new Promise((_, reject) => {
          timer = setTimeout(() => reject(new Error("Audio conversion timed out. Try again or type your message.")), 10000);
          abort = () => reject(aborted());
          signal.addEventListener("abort", abort, {once: true});
        })
      ]);
      if (signal.aborted) throw aborted();
      const rate = decoded.sampleRate, length = decoded.length, channels = decoded.numberOfChannels;
      if (!Number.isInteger(rate) || rate < 8000 || rate > 192000 || !Number.isInteger(length) || length <= 0
          || length / rate > 60 || !Number.isInteger(channels) || channels < 1 || channels > 2
          || 44 + length * 2 > 10 * 1024 * 1024) {
        throw new Error("Recording is too long or unsupported. Record up to 30 seconds or type your message.");
      }
      const samples = Array.from({length: channels}, (_, channel) => decoded.getChannelData(channel));
      if (samples.some(channel => channel.length !== length)) throw new Error("Recording could not be read. Please try again.");
      const buffer = new ArrayBuffer(44 + length * 2), view = new DataView(buffer);
      const text = (offset, value) => [...value].forEach((character, index) => view.setUint8(offset + index, character.charCodeAt(0)));
      text(0, "RIFF"); view.setUint32(4, 36 + length * 2, true); text(8, "WAVE"); text(12, "fmt ");
      view.setUint32(16, 16, true); view.setUint16(20, 1, true); view.setUint16(22, 1, true);
      view.setUint32(24, rate, true); view.setUint32(28, rate * 2, true);
      view.setUint16(32, 2, true); view.setUint16(34, 16, true); text(36, "data"); view.setUint32(40, length * 2, true);
      for (let index = 0; index < length; index++) {
        let sample = 0;
        for (const channel of samples) {
          if (!Number.isFinite(channel[index])) throw new Error("Recording could not be read. Please try again.");
          sample += channel[index] / channels;
        }
        sample = Math.max(-1, Math.min(1, sample));
        view.setInt16(44 + index * 2, sample * (sample < 0 ? 32768 : 32767), true);
      }
      return new Blob([buffer], {type: "audio/wav"});
    } finally {
      clearTimeout(timer);
      if (abort) signal.removeEventListener("abort", abort);
      // Closing the decoding context never plays the recording or retains it.
      await context.close().catch(() => {});
    }
  };
  const config = window.__WIDGET__;
  const input = document.getElementById("chat-input");
  const form = document.getElementById("chat-form");
  const send = document.getElementById("chat-send");
  const log = document.getElementById("chat-log");
  const chatStatus = document.getElementById("chat-status");
  const voice = document.getElementById("voice-status");
  const aloud = document.getElementById("read-aloud");
  const dictation = document.getElementById("dictate");
  const dictationLabel = document.getElementById("dictate-label");
  const stopAudio = document.getElementById("stop-speaking");
  const closeChat = document.getElementById("chat-close");
  const clearChat = document.getElementById("chat-clear");
  const clearConfirmation = document.getElementById("chat-clear-confirmation");
  const clearConfirm = document.getElementById("chat-clear-confirm");
  const clearCancel = document.getElementById("chat-clear-cancel");
  const greetingText = log.querySelector?.('.msg--intro .msg__bubble')?.textContent || '';
  const actionSection = document.getElementById("chat-actions");
  const actionButtons = document.getElementById("chat-action-buttons");
  const actionStatus = document.getElementById("chat-action-status");
  const actionRetry = document.getElementById("chat-action-retry");
  const actionForm = document.getElementById("chat-action-form");
  const actionTitle = document.getElementById("chat-action-title");
  const actionSlotRow = document.getElementById("chat-action-slot-row");
  const actionSlot = document.getElementById("chat-action-slot");
  const actionSlotNote = document.getElementById("chat-action-slot-note");
  const actionName = document.getElementById("chat-action-name");
  const actionContact = document.getElementById("chat-action-contact");
  const actionContactLabel = document.getElementById("chat-action-contact-label");
  const actionDetails = document.getElementById("chat-action-details");
  const actionConsent = document.getElementById("chat-action-consent");
  const actionSubmit = document.getElementById("chat-action-submit");
  const actionCancel = document.getElementById("chat-action-cancel");

  const actionLabels = {
    consultation: "Book a consultation",
    quote: "Request a quote",
    callback: "Ask for a callback"
  };
  const actionTitles = {
    consultation: "Consultation request",
    quote: "Quote request",
    callback: "Callback request"
  };
  const key = "conversation:" + config.tenant;
  let token = "";
  let actionToken = "";
  let busy = false;
  let retryText = '';
  let actionBusy = false;
  let conversationGeneration = 0, replyController = null;
  let updateTimer = null, updating = false, hostHidden = config.deferActions === true, activeAt = Date.now(), teamCursor = 0;
  let activeAction = "";
  let actionRequestId = "";
  let availableActions = {};
  let storage;
  try { storage = sessionStorage; } catch {}
  const chatSession = window.V7ChatSession?.(storage, config.tenant);
  let chatTabs;
  let transcript = [], restoring = false, pendingText = '', queuedRows = [];
  const bubbleRows = new WeakMap(), restoredRequests = [];
  const saveTranscript = () => {
    if (!restoring) chatSession?.write(token, {messages:transcript,draft:input.value,pending:pendingText});
    if (!restoring && !busy) chatTabs?.publish();
  };
  try { token = sessionStorage.getItem(key) || ""; } catch {}
  const remember = value => {
    if (value !== token) { queuedRows = []; teamCursor = 0; }
    token = typeof value === "string" ? value : "";
    try { sessionStorage.setItem(key, token); } catch {}
    if (!token) { transcript = []; chatSession?.clear(); }
    else saveTranscript();
  };

  // Tenant theme values are data: accept only colours and a plain font stack.
  const hex = value => {
    if (typeof value !== "string" || !/^#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?$/.test(value)) return null;
    return value.length === 4
      ? "#" + [...value.slice(1)].map(char => char + char).join("")
      : value;
  };
  const rgb = colour => [1, 3, 5].map(index => parseInt(colour.slice(index, index + 2), 16));
  const mix = (first, second, amount) => {
    const a = rgb(first), b = rgb(second);
    return "#" + a.map((value, index) => Math.round(value * (1 - amount) + b[index] * amount)
      .toString(16).padStart(2, "0")).join("");
  };
  const luminance = colour => rgb(colour).map(value => {
    const channel = value / 255;
    return channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4;
  }).reduce((sum, value, index) => sum + value * [0.2126, 0.7152, 0.0722][index], 0);
  const contrast = (first, second) => {
    const a = luminance(first), b = luminance(second);
    return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
  };
  const readable = background => contrast(background, "#ffffff") >= contrast(background, "#000000") ? "#ffffff" : "#000000";
  const presets = {
    midnight: {background: "#0e1016", panel: "#131826", field: "#191e2a", text: "#eaf0ff", bubble: "#0b1c12"},
    daylight: {background: "#f3f6fa", panel: "#ffffff", field: "#f7f9fc", text: "#182338", bubble: "#e8f3ee"},
    minimal: {background: "#ffffff", panel: "#ffffff", field: "#f7f9f7", text: "#202422", bubble: "#f1f6f2"},
    editorial: {background: "#f5f0e6", panel: "#fffaf0", field: "#fffdf7", text: "#2b281f", bubble: "#eee8d8"},
    neon: {background: "#080c16", panel: "#101729", field: "#0d1628", text: "#eff8ff", bubble: "#142a32"},
    warm: {background: "#f7eee6", panel: "#fff8f1", field: "#fffaf5", text: "#3e2d2b", bubble: "#f4e3d9"},
    glass: {background: "#19365d", panel: "#243f63", field: "#2c496f", text: "#ffffff", bubble: "#35577a"},
    studio: {background: "#f4f5f7", panel: "#ffffff", field: "#f7f8fa", text: "#202933", bubble: "#e8edf4"},
    soft: {background: "#eef5f1", panel: "#fbfdfb", field: "#f1f7f2", text: "#233d30", bubble: "#dcefe3"},
    bold: {background: "#f4f5f5", panel: "#ffffff", field: "#eef1f0", text: "#142b23", bubble: "#e4f4eb"}
  };
  const dynamicDarkPalettes = {
    daylight: {background: "#0f141c", panel: "#161e2a", field: "#1d2736", text: "#edf3fc"},
    minimal: {background: "#101312", panel: "#161a18", field: "#1d2220", text: "#eff4f1"},
    editorial: {background: "#171410", panel: "#211d17", field: "#2a251e", text: "#f4eee2"},
    warm: {background: "#181311", panel: "#231c19", field: "#2d2420", text: "#f8efe8"},
    studio: {background: "#0e1318", panel: "#151c23", field: "#1c252e", text: "#edf3f8"},
    soft: {background: "#0e1512", panel: "#15201c", field: "#1c2a25", text: "#edf6f2"},
    bold: {background: "#0e1512", panel: "#151f1b", field: "#1c2924", text: "#eff6f2"}
  };
  const dynamicLightPalettes = {
    midnight: {background: "#f3f6fa", panel: "#ffffff", field: "#f5f8fc", text: "#162233"},
    neon: {background: "#f2f6fb", panel: "#ffffff", field: "#eef4fb", text: "#122036"},
    glass: {background: "#edf4fb", panel: "#ffffff", field: "#f4f8fd", text: "#162b46"}
  };
  const systemDarkQuery = typeof window.matchMedia === "function" ? window.matchMedia("(prefers-color-scheme: dark)") : null;
  let hostTheme = (() => {
    try {
      const value = new URLSearchParams(window.location.search).get("host_theme");
      return value === "dark" || value === "light" ? value : null;
    } catch { return null; }
  })();
  const applyAppearance = () => {
  const styleKey = document.body.dataset.style || "midnight";
  const preset = presets[styleKey] || presets.midnight;
  const theme = config.theme || {};
  const colours = config.colors || {};
  const primary = hex(theme.primary_color) || "#274060";
  const accent = hex(config.accentColor) || hex(theme.accent_color) || primary;
  const customBackground = hex(colours.background) || (styleKey === "midnight" ? hex(theme.secondary_color) : null);
  let background = customBackground || preset.background;
  const surfaceDirection = luminance(background) > 0.45 ? "#000000" : "#ffffff";
  const customPanel = hex(colours.surface);
  let panel = customPanel || (customBackground ? mix(background, surfaceDirection, 0.04) : preset.panel);
  let field = customPanel || customBackground ? mix(panel, readable(panel), 0.04) : preset.field;
  let myBubble = hex(colours.bubble) || (customBackground ? mix(background, accent, 0.16) : preset.bubble);
  let preferredText = hex(colours.text) || (styleKey === "midnight" ? hex(theme.text_color) : null) || preset.text;
  if (config.dynamicTheme) {
    const targetTheme = hostTheme || (systemDarkQuery && systemDarkQuery.matches ? "dark" : "light");
    const baseIsDark = luminance(panel) <= 0.45;
    if ((targetTheme === "dark") !== baseIsDark) {
      const adapted = targetTheme === "dark"
        ? (dynamicDarkPalettes[styleKey] || {background: "#0e1412", panel: "#151e1b", field: "#1c2824", text: "#eff6f2"})
        : (dynamicLightPalettes[styleKey] || {background: "#f3f6fa", panel: "#ffffff", field: "#f6f8fb", text: "#162233"});
      background = adapted.background;
      panel = adapted.panel;
      field = adapted.field;
      preferredText = adapted.text;
      myBubble = mix(background, accent, targetTheme === "dark" ? 0.24 : 0.16);
    }
  }
  const textOn = surface => contrast(preferredText, surface) >= 4.5 ? preferredText : readable(surface);
  const foreground = textOn(background);
  const panelText = textOn(panel);
  const muted = mix(foreground, background, 0.18);
  // Body-scoped properties override preset palettes while keeping their shapes.
  // Explicitly pin color-scheme from the widget's own panel luminance so a dark-mode
  // host page never tints the iframe canvas, scrollbars or native form controls.
  const widgetScheme = luminance(panel) > 0.45 ? "light" : "dark";
  if (document.documentElement && document.documentElement.style) {
    document.documentElement.style.colorScheme = widgetScheme;
  }
  const style = document.body.style;
  style.colorScheme = widgetScheme;
  style.setProperty("--wbg", background);
  style.setProperty("--wpanel", panel);
  style.setProperty("--wfield", field);
  style.setProperty("--wborder", mix(panel, readable(panel), widgetScheme === "dark" ? 0.22 : 0.35));
  style.setProperty("--wtext", foreground);
  style.setProperty("--wpanel-text", panelText);
  style.setProperty("--wfield-text", textOn(field));
  style.setProperty("--wme-text", textOn(myBubble));
  style.setProperty("--wmuted", contrast(muted, background) >= 4.5 ? muted : foreground);
  const panelMuted = mix(panelText, panel, 0.18);
  style.setProperty("--wpanel-muted", contrast(panelMuted, panel) >= 4.5 ? panelMuted : panelText);
  style.setProperty("--wprimary", primary);
  style.setProperty("--waccent", accent);
  style.setProperty("--waccent-text", readable(accent));
  style.setProperty("--wme", myBubble);
  const font = theme.font_family;
  if (typeof font === "string" && font.length <= 120 && /^[\w\s,.'"\-]+$/.test(font)) {
    style.setProperty("--wfont", font);
  }
  };
  applyAppearance();
  if (systemDarkQuery && typeof systemDarkQuery.addEventListener === "function") {
    systemDarkQuery.addEventListener("change", () => { if (config.dynamicTheme && !hostTheme) applyAppearance(); });
  }
  if (!config.preview) {
    window.addEventListener("message", event => {
      if (event.source !== window.parent || !event.data || event.data.type !== "V7_HOST_THEME") return;
      if (event.data.theme !== "dark" && event.data.theme !== "light") return;
      hostTheme = event.data.theme;
      if (config.dynamicTheme) applyAppearance();
    });
  }

  const speechAvailable = "speechSynthesis" in window && typeof window.SpeechSynthesisUtterance === "function";
  let speakingButton = null;
  let speechGeneration = 0;
  const resetAudio = () => {
    if (speakingButton) { speakingButton.textContent = "Listen"; speakingButton.setAttribute("aria-label", "Read this reply aloud"); speakingButton.setAttribute("aria-pressed", "false"); }
    speakingButton = null;
    stopAudio.hidden = true;
  };
  const cancelAudio = () => {
    speechGeneration++;
    if (speechAvailable) window.speechSynthesis.cancel();
    resetAudio();
  };
  const speak = (text, button) => {
    if (!speechAvailable) return;
    if (button === speakingButton) { cancelAudio(); voice.textContent = "Audio stopped."; return; }
    cancelAudio();
    const generation = speechGeneration;
    const utterance = new window.SpeechSynthesisUtterance(text);
    utterance.lang = document.documentElement.lang || "en-GB";
    speakingButton = button;
    button.textContent = "Stop audio";
    button.setAttribute("aria-label", "Stop reading this reply");
    button.setAttribute("aria-pressed", "true");
    stopAudio.hidden = false;
    utterance.onend = () => { if (generation === speechGeneration) { resetAudio(); voice.textContent = "Audio finished."; } };
    utterance.onerror = () => { if (generation === speechGeneration) { resetAudio(); voice.textContent = "Audio unavailable. Use Listen to try again; the reply remains above."; } };
    try { window.speechSynthesis.speak(utterance); }
    catch { resetAudio(); voice.textContent = "Audio unavailable. The reply remains above."; }
  };
  const addPlayback = (bubble, text) => {
    if (!speechAvailable) return null;
    const button = document.createElement("button");
    button.type = "button";
    button.className = "widget__listen";
    button.textContent = "Listen";
    button.setAttribute("aria-label", "Read this reply aloud");
    button.setAttribute("aria-pressed", "false");
    button.addEventListener("click", () => {
      if (dictation.getAttribute("aria-pressed") === "true") { voice.textContent = "Stop the microphone before playing audio."; return; }
      speak(text, button);
    });
    bubble.append(button);
    return button;
  };

  const newRequestId = () => {
    if (window.crypto && typeof crypto.randomUUID === "function") return crypto.randomUUID();
    if (window.crypto && typeof crypto.getRandomValues === "function") {
      const bytes = new Uint8Array(16);
      crypto.getRandomValues(bytes);
      return [...bytes].map(byte => byte.toString(16).padStart(2, "0")).join("");
    }
    return String(Date.now()) + String(Math.random());
  };
  const emailPattern = /\b([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})\b/g;
  const renderMessageText = (container, text, from) => {
    const value = String(text ?? "");
    if (from === "me" || from === "activity" || typeof document.createTextNode !== "function" || !emailPattern.test(value)) {
      container.textContent = value;
      return;
    }
    emailPattern.lastIndex = 0;
    container.textContent = "";
    let last = 0;
    let match;
    while ((match = emailPattern.exec(value)) !== null) {
      if (match.index > last) container.append(document.createTextNode(value.slice(last, match.index)));
      const addr = match[1];
      const link = document.createElement("a");
      link.className = "msg__email-link";
      link.href = "mailto:" + addr;
      link.textContent = addr;
      container.append(link);
      last = match.index + match[0].length;
    }
    if (last < value.length) container.append(document.createTextNode(value.slice(last)));
  };
  const add = (text, from, restored) => {
    const row = document.createElement("div");
    row.className = from === "me" ? "msg msg--me" : from === "activity" ? "msg msg--activity" : from === "team" ? "msg msg--team" : "msg";
    const bubble = document.createElement("div");
    bubble.className = "msg__bubble";
    const content = document.createElement("span");
    renderMessageText(content, text, from);
    bubble.append(content);
    if (from === "team") {
      const label = document.createElement("span");
      label.className = "msg__from";
      label.textContent = "Team member · a person";
      row.append(label);
    }
    row.append(bubble); log.append(row); log.scrollTop = log.scrollHeight;
    const saved = {id:restored?.id || newRequestId(),at:restored?.at ?? Date.now(),text,from,actions:[]};
    transcript.push(saved); transcript = transcript.slice(-40);
    bubbleRows.set(bubble, saved);
    saveTranscript();
    return bubble;
  };
  // While a member of staff has this chat, a person answers and the assistant is
  // silent. Handover rows are saved with the transcript, so reloads and other
  // tabs agree on who is replying.
  const handover = document.getElementById("chat-handover");
  const teamTurn = () => {
    const row = transcript.findLast?.(item => item.id.startsWith("handover-"));
    return row?.id.startsWith("handover-team-") ? row.id.slice("handover-team-".length) : "";
  };
  const showHandover = () => {
    if (!handover) return;
    handover.hidden = !teamTurn();
    handover.textContent = handover.hidden ? "" : "You’re chatting with the team. A person will reply here.";
  };
  const setHandover = (mode, turn, notice) => {
    const current = teamTurn();
    if (mode === "team" && !current) {
      add(notice || "The team is handling this chat now. A person will reply here.", "activity", {id: "handover-team-" + (Number(turn) || 0)});
    } else if (mode === "ai" && (current || notice)) {
      add(notice || "The AI assistant is answering this chat again.", "activity", {id: "handover-ai-" + (current || newRequestId())});
    }
    showHandover();
  };
  const scheduleUpdates = delay => {
    clearTimeout(updateTimer);
    if (!config.teamUpdatesEndpoint || config.preview || document.hidden || hostHidden || !token) return;
    const inTeam = !!teamTurn();
    if (!inTeam && (!transcript.some(row => row.from === "me") || Date.now() - activeAt > 3600000)) return;
    updateTimer = setTimeout(checkUpdates, delay ?? (inTeam ? 4000 : 12000));
  };
  const checkUpdates = async () => {
    if (busy || updating) { scheduleUpdates(); return; }
    updating = true;
    const generation = conversationGeneration, asked = token;
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 10000);
    let again = true;
    try {
      for (const row of transcript) if (/^team-\d+$/.test(row.id)) teamCursor = Math.max(teamCursor, Number(row.id.slice(5)));
      const response = await fetch(config.teamUpdatesEndpoint, {
        method: "POST", credentials: "same-origin", signal: controller.signal,
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({tenant: config.tenant, conversation_token: asked, after: teamCursor})
      });
      // An expired or closed chat has nothing more to show.
      if (response.status === 403) again = false;
      if (!response.ok) return;
      const data = await response.json();
      if (generation !== conversationGeneration || token !== asked) return;
      if (data.mode === "team") setHandover("team", data.turn);
      for (const message of Array.isArray(data.messages) ? data.messages : []) {
        if (!Number.isInteger(message?.id) || message.id <= teamCursor || typeof message.text !== "string") continue;
        teamCursor = message.id;
        if (transcript.some(row => row.id === "team-" + message.id)) continue;
        const bubble = add(message.text, "team", {id: "team-" + message.id});
        const playback = addPlayback(bubble, message.text);
        if (aloud.checked && playback) speak(message.text, playback);
      }
      if (data.mode === "ai") setHandover("ai");
    } catch { /* The next check tries again. */
    } finally {
      clearTimeout(timer);
      updating = false;
      if (again) scheduleUpdates();
    }
  };
  const setActionStatus = (message, isError = false) => {
    actionStatus.textContent = message;
    actionStatus.classList.toggle("widget__action-status--error", isError);
  };
  const actionEnabled = action => availableActions[action] && availableActions[action].enabled === true;
  const makeActionButton = action => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "widget__action-button";
    const slots = availableActions.consultation && availableActions.consultation.slots;
    button.textContent = action === "consultation" && (!Array.isArray(slots) || !slots.length)
      ? "Request a consultation" : actionLabels[action];
    button.addEventListener("click", () => openAction(action));
    return button;
  };
  const renderActionButtons = () => {
    actionButtons.replaceChildren();
    Object.keys(actionLabels).filter(actionEnabled).forEach(action => actionButtons.append(makeActionButton(action)));
    if (activeAction && !actionEnabled(activeAction)) {
      activeAction = "";
      actionForm.hidden = true;
    }
    actionSection.hidden = !actionButtons.childElementCount;
  };
  const refreshSlots = selected => {
    actionSlot.replaceChildren();
    const slots = activeAction === "consultation" && Array.isArray(availableActions.consultation.slots)
      ? availableActions.consultation.slots.filter(slot => slot && typeof slot.id === "string" && typeof slot.label === "string")
      : [];
    actionSlotRow.hidden = !slots.length;
    actionSlotNote.hidden = activeAction !== "consultation" || !!slots.length;
    actionSlot.required = !!slots.length;
    if (slots.length) {
      actionSlot.add(new Option("Choose a time", ""));
      slots.forEach(slot => {
        const date = new Date(slot.start_at);
        const localTime = Number.isNaN(date.getTime()) ? "" : date.toLocaleString(undefined, {
          year: "numeric", month: "short", day: "numeric", hour: "numeric", minute: "2-digit", timeZoneName: "short"
        });
        actionSlot.add(new Option(localTime ? slot.label + " — " + localTime : slot.label, slot.id));
      });
      if (slots.some(slot => slot.id === selected)) actionSlot.value = selected;
    }
  };
  const loadActions = async ({preserveStatus = false} = {}) => {
    const generation = conversationGeneration;
    actionRetry.hidden = true;
    const url = new URL(config.actionsEndpoint, window.location.origin);
    url.searchParams.set("tenant", config.tenant);
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 10000);
    try {
      const response = await fetch(url, {credentials: "same-origin", signal:controller.signal});
      if (!response.ok) throw new Error("Action options unavailable");
      const data = await response.json();
      if (generation !== conversationGeneration) return;
      availableActions = data && typeof data === "object" ? data : {};
      actionToken = typeof availableActions.conversation_token === "string" ? availableActions.conversation_token : "";
      if (!actionToken) throw new Error("Missing request token");
      // Preserve a server-issued identity before the first paid reply. If that
      // reply times out, a manual retry can still use this same conversation.
      if (!token && !busy) remember(actionToken);
      renderActionButtons();
      while (restoredRequests.length) {
        const [bubble, suggestions] = restoredRequests.shift();
        addSuggestedActions(bubble, suggestions);
      }
      if (activeAction === "consultation" && !actionBusy) refreshSlots(actionSlot.value);
      if (!preserveStatus) setActionStatus("");
    } catch {
      if (generation !== conversationGeneration) return;
      availableActions = {};
      actionButtons.replaceChildren();
      actionForm.hidden = true;
      actionSection.hidden = false;
      actionRetry.hidden = false;
      setActionStatus("Booking and request options could not be loaded. You can still use chat.", true);
    } finally {
      clearTimeout(timer);
    }
  };
  const openAction = action => {
    if (!actionEnabled(action) || actionBusy) return;
    activeAction = action;
    actionRequestId = newRequestId();
    actionForm.reset();
    actionTitle.textContent = actionTitles[action];
    actionContactLabel.textContent = action === "callback" ? "Phone number" : "Email or phone";
    actionContact.autocomplete = action === "callback" ? "tel" : "email";
    actionContact.inputMode = action === "callback" ? "tel" : "text";
    refreshSlots("");
    actionForm.hidden = false;
    setActionStatus("");
    actionName.focus();
  };
  const closeAction = () => {
    if (actionBusy) return;
    activeAction = "";
    actionRequestId = "";
    actionForm.hidden = true;
    setActionStatus("");
    const first = actionButtons.querySelector("button");
    if (first) first.focus();
  };
  actionForm.addEventListener("input", () => {
    if (actionStatus.classList.contains("widget__action-status--error")) setActionStatus("");
  });
  actionForm.addEventListener("submit", async event => {
    event.preventDefault();
    if (!activeAction || actionBusy || !actionEnabled(activeAction)) return;
    if (!actionForm.reportValidity()) return;
    if (!actionName.value.trim()) { setActionStatus("Enter your name.", true); actionName.focus(); return; }
    if (!actionContact.value.trim()) { setActionStatus("Enter your contact details.", true); actionContact.focus(); return; }
    actionBusy = true;
    if (clearChat) clearChat.disabled = true;
    actionSubmit.disabled = true;
    actionCancel.disabled = true;
    setActionStatus("Sending your request…");
    const action = activeAction;
    const generation = conversationGeneration;
    const payload = {
      tenant: config.tenant,
      action,
      name: actionName.value.trim(),
      contact: actionContact.value.trim(),
      details: actionDetails.value.trim(),
      consent: actionConsent.checked,
      conversation_token: actionToken || token || undefined,
      idempotency_key: actionRequestId
    };
    if (action === "consultation" && actionSlot.value) payload.slot_id = actionSlot.value;
    const selectedTime = action === "consultation" && actionSlot.value
      ? actionSlot.options[actionSlot.selectedIndex].textContent : "";
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 30000);
    try {
      const response = await fetch(config.actionsEndpoint, {
        method: "POST", credentials: "same-origin",
        headers: {"Content-Type": "application/json"},
        signal: controller.signal,
        body: JSON.stringify(payload)
      });
      const data = await response.json();
      if (!response.ok || !data || data.ok !== true) {
        const error = data && typeof data.error === "string" ? data.error : "";
        if (error === "slot_unavailable") {
          actionRetry.hidden = false;
          throw new Error("That time is no longer available. Reload the options and choose another time.");
        }
        if (error === "rate_limited") throw new Error("Too many requests. Please wait a few minutes before trying again.");
        if (error === "invalid_contact") throw new Error(action === "callback"
          ? "Enter a valid phone number for a callback."
          : "Enter a valid email address or phone number.");
        if (error === "idempotency_conflict") throw new Error("This request changed during a retry. It may already have been received. Restore the original details before retrying.");
        if (error === "action_unavailable") {
          actionRetry.hidden = false;
          throw new Error("This option is no longer available. Reload the options and choose another way to continue.");
        }
        if (error === "invalid_conversation" || error === "conversation_expired") {
          if (generation === conversationGeneration) remember("");
          actionRetry.hidden = false;
          throw new Error("This request session expired. Reload the options, then send again.");
        }
        throw new Error("Your request could not be sent. Please try again.");
      }
      const reference = typeof data.reference === "string" && data.reference ? " Reference: " + data.reference + "." : "";
      const confirmed = action === "consultation" && data.status === "confirmed";
      setActionStatus(confirmed
        ? "Your consultation is confirmed for " + selectedTime + "." + reference
        : "Your " + (action === "callback" ? "callback" : action === "quote" ? "quote" : "consultation") + " request was received. The business can follow up using your contact details." + reference);
      actionForm.hidden = true;
      activeAction = "";
      actionRequestId = "";
      if (confirmed && typeof data.receipt_token === "string") {
        const management = new URL(config.actionsEndpoint, window.location.href);
        management.pathname = management.pathname.replace(/\/actions$/, "/booking");
        management.search = new URLSearchParams({tenant:config.tenant}).toString();
        management.hash = new URLSearchParams({receipt:data.receipt_token}).toString();
        const link = document.createElement("a");
        link.href = management.href; link.target = "_blank"; link.rel = "noopener noreferrer";
        link.textContent = "View, change or cancel this appointment";
        actionStatus.appendChild(document.createTextNode(" "));
        actionStatus.appendChild(link);
      }
    } catch (error) {
      const message = error && error.name === "AbortError"
        ? "The connection timed out. Retry without changing the form; the same request reference will be reused if it was received."
        : error instanceof Error ? error.message : "Your request could not be sent. Please try again.";
      setActionStatus(message, true);
    } finally {
      clearTimeout(timer);
      actionBusy = false;
      if (clearChat) clearChat.disabled = false;
      actionSubmit.disabled = false;
      actionCancel.disabled = false;
    }
  });
  actionCancel.addEventListener("click", closeAction);
  actionRetry.addEventListener("click", loadActions);
  let actionsStarted = false;
  const startActions = () => {
    if (actionsStarted) return;
    actionsStarted = true;
    loadActions();
  };
  if (!config.deferActions && !config.preview) startActions();

  const addSuggestedActions = (bubble, suggestions) => {
    if (!Array.isArray(suggestions)) return;
    const saved = bubbleRows.get(bubble);
    if (saved) { saved.actions = [...saved.actions, ...suggestions].slice(0,3); saveTranscript(); }
    const names = [...new Set(suggestions.map(item => typeof item === "string" ? item : item && (item.action || item.type)))]
      .filter(action => Object.prototype.hasOwnProperty.call(actionLabels, action) && actionEnabled(action));
    const links = suggestions.filter(item => item && item.type === 'navigate' && typeof item.url === 'string' && typeof item.label === 'string').slice(0, 3);
    if (!names.length && !links.length) return;
    const group = document.createElement("div");
    group.className = "msg__actions";
    group.setAttribute("role", "group");
    group.setAttribute("aria-label", "Suggested next steps");
    names.forEach(action => group.append(makeActionButton(action)));
    const conversationToken = token;
    links.forEach(item => {
      try {
        const url = new URL(item.url);
        if (url.protocol !== 'https:' || url.username || url.password) return;
        const link = document.createElement('a');
        link.href = url.href;
        link.textContent = item.label.slice(0, 80);
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        link.className = 'widget__navigation';
        let clicked = restoring && item.clicked === true, tracked = false, pending = false;
        if (clicked) {
          link.textContent += ' · Clicked';
          link.setAttribute('aria-label', item.label.slice(0,80) + ' — Clicked');
          link.classList.toggle('widget__navigation--clicked', true);
        }
        link.addEventListener('click', () => {
          if (!clicked) {
            clicked = true;
            if (saved) {
              saved.actions = saved.actions.map(action => action && action.type === 'navigate' && action.url === item.url
                ? {...action,clicked:true} : action);
            }
            link.textContent = item.label.slice(0, 80) + ' · Clicked';
            link.setAttribute('aria-label', item.label.slice(0, 80) + ' — Clicked');
            link.classList.toggle('widget__navigation--clicked', true);
            add('You clicked: ' + item.label.slice(0, 80), 'activity');
          }
          if (tracked || pending || typeof item.click_token !== 'string' || !conversationToken || !config.navigationClickEndpoint) return;
          pending = true;
          const controller = new AbortController();
          const timer = setTimeout(() => controller.abort(), 8000);
          fetch(config.navigationClickEndpoint, {
            method: 'POST', credentials: 'same-origin', keepalive: true, signal: controller.signal,
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({tenant: config.tenant, conversation_token: conversationToken, click_token: item.click_token})
          }).then(response => { tracked = response.ok; }).catch(() => {
            // Failed activity reporting must not block native navigation.
          }).finally(() => { clearTimeout(timer); pending = false; });
        });
        group.append(link);
      } catch (_) { /* Invalid navigation must not interrupt a chat reply. */ }
    });
    bubble.append(group);
  };
  const chatErrors = {
    tester_daily_limit: "You’ve used today’s 10 free test messages. The allowance resets at 00:00 UTC. Sign in with a paid account to continue.",
    conversation_expired: "This chat session expired. Send your message again to start a new conversation.",
    website_allowance_paused: "Chat is temporarily unavailable. Please contact the business directly.",
    message_limit_reached: "You've reached today's message limit for this chat. Please try again tomorrow.",
    business_unavailable: "This assistant is currently unavailable. Please contact the business directly.",
    rate_limited: "Too many messages. Please wait a moment before trying again.",
    service_unavailable: "Chat is temporarily unavailable. Wait a moment, then send your message again.",
    interrupted_reply: "The reply was interrupted. Send your message again to try again.",
    request_failed: "Chat couldn't show a reply. Send your message again to retry."
  };
  form.addEventListener("submit", async event => {
    event.preventDefault();
    if (config.preview) {
      chatStatus.textContent = "This is a preview of your design. Use Test conversation to try real answers.";
      return;
    }
    const text = input.value.trim();
    if (busy || !text) return;
    const generation = conversationGeneration;
    const now = () => window.performance?.now?.() ?? Date.now();
    const startedAt = now();
    let firstVisibleAt = null, progressRow = null;
    const painted = () => { if (firstVisibleAt === null) (window.requestAnimationFrame || (fn => fn()))(() => { firstVisibleAt ??= now(); }); };
    busy = true; send.disabled = true; dictation.disabled = true;
    pendingText = text;
    activeAt = Date.now();
    chatStatus.textContent = teamTurn() ? "Sending…" : "Getting a reply…";
    cancelAudio();
    const replySpeechGeneration = speechGeneration;
    acceptingRecognition = false;
    if (recognition) recognition.abort();
    recordingRequestId++;
    if (transcriptionController) transcriptionController.abort();
    transcriptionController = null;
    transcribing = false;
    recordingStarting = false;
    stopRecording(true);
    releaseMicrophone();
    microphoneState(false);
    const retrying = text === retryText;
    retryText = '';
    input.value = "";
    if (!retrying) add(text, "me");
    else saveTranscript();
    const controller = new AbortController();
    replyController = controller;
    const timer = setTimeout(() => controller.abort(), 45000);
    let reference = "";
    try {
      const response = await fetch(config.endpoint, {
        method: "POST", headers: {"Content-Type": "application/json",
          ...(config.streaming === true && typeof ReadableStream === 'function' && typeof TextDecoder === 'function'
            ? {Accept:'text/event-stream'} : {})},
        signal: controller.signal,
        body: JSON.stringify({tenant: config.tenant, message: text,
          conversation_token: token || undefined, message_id: newRequestId()})
      });
      if (generation !== conversationGeneration) return;
      const requestId = response.headers?.get?.('X-Request-ID') || '';
      if (/^[a-f0-9]{24}$/.test(requestId)) reference = requestId;
      const contentType = response.headers?.get?.('Content-Type') || '';
      let data;
      try {
        if (response.ok && contentType.includes('text/event-stream') && response.body?.getReader) {
          const reader = response.body.getReader(), decoder = new TextDecoder();
          let buffer = '', completed = false, shown = '', bytes = 0;
          try {
            while (true) {
              const chunk = await reader.read();
              if (generation !== conversationGeneration) return;
              if (chunk.done) break;
              bytes += chunk.value.byteLength;
              if (bytes > 512000) throw new Error('request_failed');
              buffer += decoder.decode(chunk.value,{stream:true});
              let boundary;
              while ((boundary = buffer.indexOf('\n\n')) !== -1) {
                const event = buffer.slice(0,boundary); buffer = buffer.slice(boundary+2);
                const kind = event.split('\n').find(line=>line.startsWith('event: '))?.slice(7);
                const raw = event.split('\n').find(line=>line.startsWith('data: '))?.slice(6);
                if (!raw || completed) throw new Error('request_failed');
                const value = JSON.parse(raw);
                if (kind === 'reply_chunk' && typeof value.text === 'string') {
                  shown += value.text;
                  if (!progressRow) {
                    progressRow = document.createElement('div');progressRow.className='msg';
                    const bubble=document.createElement('div');bubble.className='msg__bubble';
                    progressRow.append(bubble);log.append(progressRow);
                  }
                  progressRow.children[0].textContent=shown;log.scrollTop=log.scrollHeight;painted();
                } else if (kind === 'complete' && typeof value.reply === 'string' && value.reply === shown) {
                  data = value; completed = true;
                } else throw new Error('request_failed');
              }
            }
            if (!completed || buffer.trim()) throw new Error('request_failed');
          } finally {
            if (!completed) { try { await reader.cancel?.(); } catch {} }
            reader.releaseLock();
          }
        } else {
          if (contentType && !contentType.includes('application/json')) throw new Error('service_unavailable');
          data = await response.json();
        }
      }
      catch (error) {
        if (error?.name === "AbortError") throw error;
        if (response.status === 429) throw new Error("rate_limited");
        if (response.status >= 500) throw new Error("service_unavailable");
        throw new Error(contentType.includes("text/event-stream") ? "interrupted_reply" : "request_failed");
      }
      if (generation !== conversationGeneration) return;
      if (!response.ok) {
        if (data && data.error === "widget_unavailable") {
          location.reload();
          return;
        }
        if (data && data.error === "conversation_expired") {
          remember("");
          throw new Error("conversation_expired");
        }
        if (data && data.error === "website_allowance_paused") {
          throw new Error("website_allowance_paused");
        }
        if (data && data.error === "message_limit_reached") {
          // The server's wording adds the business's own contact details.
          const limited = new Error("message_limit_reached");
          if (typeof data.reply === "string" && data.reply.trim() && data.reply.length <= 500) limited.reply = data.reply;
          throw limited;
        }
        if (data && data.error === "tester_daily_limit") throw new Error("tester_daily_limit");
        if (data && data.error === "business_awaiting_activation") throw new Error("business_unavailable");
        if (response.status === 429) throw new Error("rate_limited");
        if (response.status >= 500) throw new Error("service_unavailable");
        throw new Error("request_failed");
      }
      if (!data || typeof data.reply !== "string" || !data.reply.trim()) throw new Error("request_failed");
      chatStatus.textContent = "";
      pendingText = '';
      remember(data.conversation_token);
      if (progressRow) { progressRow.remove();progressRow=null; }
      if (data.handover) {
        // The message was saved for a person: this is a notice, not an answer.
        setHandover(data.handover.mode, data.handover.turn, data.reply);
        return;
      }
      const bubble = add(data.reply, "bot");
      painted();
      addSuggestedActions(bubble, data.actions);
      const playback = addPlayback(bubble, data.reply);
      if (aloud.checked && playback && replySpeechGeneration === speechGeneration && !document.hidden) speak(data.reply, playback);
      if (config.performanceEndpoint) (window.requestAnimationFrame || (fn => fn()))(() => {
        const finishedAt = now();
        fetch(config.performanceEndpoint,{method:'POST',credentials:'same-origin',keepalive:true,
          headers:{'Content-Type':'application/json'},body:JSON.stringify({tenant:config.tenant,
            conversation_token:data.conversation_token,first_visible_ms:(firstVisibleAt ?? finishedAt)-startedAt,
            total_ms:finishedAt-startedAt})}).catch(()=>{});
      });
    } catch (error) {
      if (generation !== conversationGeneration) return;
      if (progressRow) progressRow.remove();
      const message = error && error.name === "AbortError"
        ? "The reply took too long. Send your message again to retry."
        : error instanceof Error && typeof error.reply === "string" ? error.reply
        : error instanceof Error && Object.prototype.hasOwnProperty.call(chatErrors, error.message)
          ? chatErrors[error.message] : chatErrors.request_failed;
      retryText = text;
      chatStatus.textContent = message + (reference ? ' Reference: ' + reference : '');
      // Keep a new draft typed while this reply was pending.
      if (!input.value) input.value = text;
    } finally {
      clearTimeout(timer);
      if (generation !== conversationGeneration) return;
      if (replyController === controller) replyController = null;
      busy = false; send.disabled = false; dictation.disabled = transcribing;
      pendingText = '';
      if (queuedRows.length && token) {
        transcript = window.V7MergeChatRows(transcript, queuedRows);
        queuedRows = [];
        const merged = chatSession?.write(token, {messages:transcript,draft:input.value,pending:''});
        restoreTranscript(merged, true);
      }
      saveTranscript();
      scheduleUpdates();
      if (!document.hidden && replySpeechGeneration === speechGeneration && [input, send, dictation, document.body].includes(document.activeElement)) input.focus();
    }
  });
  let recognition = null;
  let acceptingRecognition = false;
  let recognitionStarting = false;
  let recognitionTimer = null;
  let recorder = null;
  let mediaStream = null;
  let recordingTimer = null;
  let discardRecording = false;
  let transcribing = false;
  let recordingRequestId = 0;
  let recordingStarting = false;
  let transcriptionController = null;
  const microphoneState = (active, label = "Microphone") => {
    dictation.setAttribute("aria-pressed", String(active));
    dictation.setAttribute("aria-label", active ? "Stop microphone dictation" : "Start microphone dictation");
    dictationLabel.textContent = label;
  };
  const stopRecording = discard => {
    if (!recorder || recorder.state !== "recording") return;
    discardRecording = !!discard;
    dictation.disabled = true;
    recorder.stop();
  };
  const releaseMicrophone = (stream = mediaStream) => {
    if (stream === mediaStream) {
      if (recordingTimer) clearTimeout(recordingTimer);
      recordingTimer = null;
      mediaStream = null;
    }
    if (stream) stream.getTracks().forEach(track => track.stop());
  };
  const Speech = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (Speech && window.isSecureContext) {
    recognition = new Speech();
    recognition.lang = document.documentElement.lang || "en-GB";
    recognition.interimResults = false;
    dictation.hidden = false;
    dictation.addEventListener("click", () => {
      if (dictation.getAttribute("aria-pressed") === "true") { recognition.stop(); return; }
      if (busy || recognitionStarting) return;
      cancelAudio();
      acceptingRecognition = true;
      recognitionStarting = true;
      dictation.disabled = true;
      try { recognition.start(); }
      catch { acceptingRecognition = false; recognitionStarting = false; dictation.disabled = busy; voice.textContent = "Microphone could not start. Try again or type your message."; }
    });
    recognition.onstart = () => {
      recognitionStarting = false;
      if (!acceptingRecognition || busy) { recognition.abort(); return; }
      dictation.disabled = false;
      microphoneState(true, "Stop");
      voice.textContent = "Listening… Press Stop when finished (30 seconds maximum).";
      recognitionTimer = setTimeout(() => recognition.stop(), 30000);
    };
    recognition.onresult = event => {
      if (!acceptingRecognition || busy) return;
      const transcript = event.results[0] && event.results[0][0] && event.results[0][0].transcript;
      if (typeof transcript === "string") input.value = (input.value + " " + transcript).trim().slice(0, 4000);
    };
    recognition.onerror = event => {
      acceptingRecognition = false;
      voice.textContent = ["not-allowed", "service-not-allowed"].includes(event.error)
        ? "Microphone permission denied. Allow microphone access in your browser or type your message."
        : event.error === "no-speech" ? "No speech was detected. Try again or type your message."
        : event.error === "aborted" ? "Microphone stopped. You can type your message."
        : "Dictation unavailable. Please type your message.";
    };
    recognition.onend = () => {
      if (recognitionTimer) clearTimeout(recognitionTimer);
      recognitionTimer = null;
      acceptingRecognition = false;
      recognitionStarting = false;
      microphoneState(false);
      dictation.disabled = busy;
      if (voice.textContent.startsWith("Listening…")) voice.textContent = "Review your message, then press Send.";
    };
  } else if (window.isSecureContext && config.transcriptionEnabled && window.MediaRecorder && (window.AudioContext || window.webkitAudioContext) && navigator.mediaDevices && navigator.mediaDevices.getUserMedia) {
    dictation.hidden = false;
    dictation.addEventListener("click", async () => {
      if (recorder && recorder.state === "recording") { stopRecording(false); return; }
      if (busy || transcribing) return;
      cancelAudio();
      dictation.disabled = true;
      recordingStarting = true;
      const requestId = ++recordingRequestId;
      let acquiredStream = null;
      try {
        acquiredStream = await navigator.mediaDevices.getUserMedia({audio: true});
        if (busy || requestId !== recordingRequestId) { acquiredStream.getTracks().forEach(track => track.stop()); return; }
        recordingStarting = false;
        mediaStream = acquiredStream;
        const options = ["audio/webm;codecs=opus", "audio/mp4", "audio/webm"]
          .find(type => MediaRecorder.isTypeSupported(type));
        recorder = new MediaRecorder(mediaStream, options ? {mimeType: options} : undefined);
        const activeRecorder = recorder;
        const chunks = [];
        discardRecording = false;
        recorder.ondataavailable = event => { if (event.data && event.data.size) chunks.push(event.data); };
        let activeTimer = null;
        recorder.onerror = () => {
          if (requestId !== recordingRequestId) return;
          voice.textContent = "Recording failed. You can type your message.";
          stopRecording(true);
        };
        recorder.onstop = async () => {
          if (activeTimer) clearTimeout(activeTimer);
          releaseMicrophone(acquiredStream);
          if (requestId !== recordingRequestId) return;
          microphoneState(false);
          if (discardRecording) { dictation.disabled = busy; return; }
          const mimeType = activeRecorder.mimeType || (chunks[0] && chunks[0].type) || "";
          const audio = new Blob(chunks, {type: mimeType});
          if (!audio.size) { voice.textContent = "No audio was recorded. Please try again."; dictation.disabled = busy; return; }
          if (audio.size > 4 * 1024 * 1024) { voice.textContent = "Recording is too large. Try a shorter message."; dictation.disabled = busy; return; }
          transcribing = true;
          dictation.disabled = true;
          voice.textContent = "Turning speech into text…";
          const controller = new AbortController();
          transcriptionController = controller;
          const timer = setTimeout(() => controller.abort(), 35000);
          try {
            const wav = await verifiedWav(audio, controller.signal);
            if (requestId !== recordingRequestId || controller.signal.aborted) return;
            const payload = new FormData();
            payload.append("audio", wav, "message.wav");
            const response = await fetch(config.transcriptionEndpoint, {
              method: "POST", credentials: "same-origin", body: payload,
              headers: {"X-V7-Transcription-Token": config.transcriptionToken},
              signal: controller.signal
            });
            const result = await response.json();
            if (!response.ok || !result || typeof result.text !== "string") {
              if (result && result.error === "rate_limited") throw new Error("Please wait before recording another message.");
              if (result && result.error === "no_speech_detected") throw new Error("No speech was detected. Please try again.");
              if (result && result.error === "tester_daily_limit") throw new Error(chatErrors.tester_daily_limit);
              if (result && result.error === "invalid_transcription_token") throw new Error("Reload the chat to use Dictate again.");
              throw new Error("Voice transcription is unavailable. You can type your message.");
            }
            if (requestId !== recordingRequestId) return;
            input.value = (input.value + " " + result.text).trim().slice(0, 4000);
            voice.textContent = "Review your message, then press Send.";
            input.focus();
          } catch (error) {
            if (requestId !== recordingRequestId) return;
            voice.textContent = error && error.name === "AbortError"
              ? "Transcription timed out. Please try again or type your message."
              : error instanceof Error ? error.message : "Voice transcription is unavailable. You can type your message.";
          } finally {
            clearTimeout(timer);
            if (transcriptionController === controller) {
              transcriptionController = null;
              transcribing = false;
              dictation.disabled = busy || recordingStarting;
            }
          }
        };
        recorder.start();
        dictation.disabled = false;
        microphoneState(true, "Stop");
        voice.textContent = "Recording… Press Stop when finished (30 seconds maximum).";
        activeTimer = setTimeout(() => { if (activeRecorder.state === "recording") activeRecorder.stop(); }, 30000);
        recordingTimer = activeTimer;
      } catch {
        if (requestId !== recordingRequestId) { if (acquiredStream) acquiredStream.getTracks().forEach(track => track.stop()); return; }
        recordingStarting = false;
        releaseMicrophone(acquiredStream);
        dictation.disabled = busy;
        voice.textContent = "Microphone unavailable. You can type your message.";
      }
    });
  } else { voice.textContent = "Microphone dictation is unavailable in this browser. You can type your message."; }
  if (!speechAvailable) { aloud.disabled = true; aloud.parentElement.title = "Audio playback is unavailable in this browser."; }
  aloud.addEventListener("change", () => { if (!aloud.checked) cancelAudio(); });
  stopAudio.addEventListener("click", () => { cancelAudio(); voice.textContent = "Audio stopped."; });
  const releaseVoice = () => {
    acceptingRecognition = false;
    recognitionStarting = false;
    if (recognitionTimer) clearTimeout(recognitionTimer);
    recognitionTimer = null;
    if (recognition) recognition.abort();
    recordingRequestId++;
    if (transcriptionController) transcriptionController.abort();
    transcriptionController = null;
    transcribing = false;
    recordingStarting = false;
    stopRecording(true);
    releaseMicrophone();
    microphoneState(false);
    dictation.disabled = busy;
    cancelAudio();
  };
  if (closeChat) closeChat.addEventListener("click", () => {
    releaseVoice();
    // The embed loader checks both the source window and widget origin.
    const parentOrigin = document.referrer ? new URL(document.referrer).origin : "*";
    window.parent.postMessage({type: "V7_WIDGET_CLOSE"}, parentOrigin);
  });
  // Keyboard events inside an iframe do not reach the embed launcher's listener.
  document.addEventListener("keydown", event => {
    if (event.key === 'Escape' && clearConfirmation && !clearConfirmation.hidden && !event.defaultPrevented) {
      event.preventDefault(); clearCancel.click(); return;
    }
    if (closeChat && event.key === "Escape" && !event.defaultPrevented) {
      event.preventDefault();
      closeChat.click();
    }
  });
  window.addEventListener("message", event => {
    if (!closeChat || window.parent === window || event.source !== window.parent || !event.data
        || !["V7_WIDGET_HIDE", "V7_WIDGET_SHOW", "V7_WIDGET_ASK"].includes(event.data.type)) return;
    if (event.data.type === "V7_WIDGET_ASK") {
      // The public homepage hands over a question its visitor just typed. Only a parent
      // page on this same origin may do so, never a business's own website.
      const question = typeof event.data.text === "string" ? event.data.text.trim().slice(0, 500) : "";
      if (event.origin !== window.location.origin || config.preview || busy || !question) return;
      input.value = question;
      form.requestSubmit();
      return;
    }
    const approvedOrigins = Array.isArray(config.parentOrigins) ? config.parentOrigins : [];
    if (event.origin !== window.location.origin && !approvedOrigins.includes(event.origin)) return;
    hostHidden = event.data.type === "V7_WIDGET_HIDE";
    if (hostHidden) releaseVoice();
    else { startActions(); activeAt = Date.now(); }
    scheduleUpdates(0);
  });
  input.addEventListener('input', saveTranscript);
  window.addEventListener("pagehide", () => { saveTranscript(); releaseVoice(); });
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) releaseVoice(); else activeAt = Date.now();
    scheduleUpdates(0);
  });
  const restoreTranscript = (shared, keepDraft = false) => {
    const savedChat = chatSession?.read(token, shared);
    if (!savedChat) return;
    restoring = true;
    transcript = []; restoredRequests.length = 0;
    if (savedChat.messages.length) log.replaceChildren();
    for (const message of savedChat.messages) {
      const bubble = add(message.text, message.from, message);
      const links = message.actions.filter(item => item && item.type === 'navigate');
      addSuggestedActions(bubble, links);
      const requests = message.actions.filter(item => typeof item === 'string');
      if (requests.length) {
        if (Object.keys(availableActions).length) addSuggestedActions(bubble, requests);
        else restoredRequests.push([bubble, requests]);
      }
      if (message.from === 'bot' || message.from === 'team') addPlayback(bubble, message.text);
    }
    if (!keepDraft) input.value = savedChat.draft || savedChat.pending;
    if (savedChat.pending) chatStatus.textContent = 'Your previous reply was interrupted. You can send the message again.';
    restoring = false;
    showHandover();
    scheduleUpdates();
  };
  const clearConversation = (broadcast = true) => {
    const previous = token;
    conversationGeneration++;
    replyController?.abort(); replyController = null;
    releaseVoice();
    busy = false; send.disabled = false; dictation.disabled = false;
    remember('');
    try { storage?.removeItem(key); } catch {}
    transcript = []; queuedRows = []; restoredRequests.length = 0;
    pendingText = ''; retryText = ''; input.value = ''; chatStatus.textContent = 'Conversation cleared. Start a new chat.';
    log.replaceChildren();
    if (greetingText) {
      const row = document.createElement('div'), bubble = document.createElement('div');
      row.className = 'msg msg--intro'; bubble.className = 'msg__bubble';
      bubble.textContent = greetingText; row.append(bubble); log.append(row);
    }
    // Reset only chat identity. A submitted business request still completes
    // with its original idempotency key and retains its result/receipt.
    actionToken = ''; availableActions = {};
    if (!actionBusy) {
      activeAction = ''; actionRequestId = ''; actionForm.reset(); actionForm.hidden = true;
      actionName.value = ''; actionContact.value = ''; actionDetails.value = ''; actionConsent.checked = false;
    }
    clearTimeout(updateTimer);
    showHandover();
    clearConfirmation.hidden = true;
    clearChat?.setAttribute('aria-expanded', 'false');
    if (broadcast) chatTabs?.reset(previous);
    loadActions({preserveStatus:true});
    input.focus();
  };
  clearChat?.addEventListener('click', () => {
    if (actionBusy) return;
    clearConfirmation.hidden = false; clearChat.setAttribute('aria-expanded', 'true'); clearConfirm.focus();
  });
  clearCancel?.addEventListener('click', () => { clearConfirmation.hidden = true; clearChat?.setAttribute('aria-expanded', 'false'); clearChat?.focus(); });
  clearConfirm?.addEventListener('click', () => { if (!actionBusy) clearConversation(); });
  if (config.preview) {
    // Appearance preview inside the owner console. No conversation is restored,
    // stored, shared with other tabs or sent to the server.
    restoring = true;
    add("I\u2019d like to know more about your business.", "me");
    add("Tell me what you need and I can help you find the next step.", "bot");
    const text = (value, limit) => typeof value === "string" ? value.slice(0, limit) : "";
    const image = value => typeof value === "string" && value.length <= 2048
      && (/^https:\/\/[^\s]+$/.test(value) || /^\/(?!\/)[^\s]*$/.test(value)) ? value : "";
    const title = document.querySelector(".widget__title");
    const titles = document.querySelector(".widget__titles");
    const avatar = document.querySelector(".widget__avatar");
    const header = document.querySelector(".widget__header");
    const intro = log.querySelector(".msg--intro .msg__bubble");
    const defaultAvatar = avatar ? avatar.getAttribute("src") : "";
    const defaultStyle = document.body.dataset.style;
    window.addEventListener("message", event => {
      // Only this site's own console, as the direct parent, may restyle the preview.
      if (event.origin !== window.location.origin || event.source !== window.parent
          || !event.data || event.data.type !== "V7_WIDGET_PREVIEW") return;
      const next = event.data.appearance;
      if (!next || typeof next !== "object") return;
      document.body.dataset.style = Object.hasOwn(presets, next.style) ? next.style : defaultStyle;
      config.accentColor = text(next.accent_color, 7);
      config.dynamicTheme = Boolean(next.dynamic_theme);
      hostTheme = event.data.hostTheme === "dark" || event.data.hostTheme === "light" ? event.data.hostTheme : null;
      config.colors = {background: text(next.background_color, 7), surface: text(next.surface_color, 7),
                       text: text(next.text_color, 7), bubble: text(next.bubble_color, 7)};
      for (const name of ["--wbg", "--wpanel", "--wfield", "--wborder", "--wtext", "--wpanel-text",
                          "--wfield-text", "--wme-text", "--wmuted", "--wpanel-muted", "--waccent",
                          "--waccent-text", "--wme"]) document.body.style.removeProperty(name);
      applyAppearance();
      const chatTitle = text(next.chat_title, 80) || "Sales Assistant";
      const name = text(next.assistant_name, 80) || chatTitle;
      if (title) title.textContent = name;
      let subtitle = document.querySelector(".widget__subtitle");
      if (chatTitle !== name) {
        if (!subtitle && titles) { subtitle = document.createElement("p"); subtitle.className = "widget__subtitle"; titles.append(subtitle); }
        if (subtitle) subtitle.textContent = chatTitle;
      } else subtitle?.remove();
      if (intro) intro.textContent = text(next.greeting, 240) || "Hi! How can I help you today?";
      const resolvedAvatar = image(next.avatar) || defaultAvatar;
      if (avatar) avatar.setAttribute("src", resolvedAvatar);
      let logo = document.querySelector(".widget__brand-logo");
      const logoSource = image(next.company_logo_url);
      if (logoSource && logoSource !== resolvedAvatar) {
        if (!logo && header) { logo = document.createElement("img"); logo.className = "widget__brand-logo"; logo.alt = "Company logo"; header.append(logo); }
        if (logo) logo.setAttribute("src", logoSource);
      } else logo?.remove();
    });
    if (window.parent !== window) window.parent.postMessage({type: "V7_WIDGET_PREVIEW_READY"}, window.location.origin);
    return;
  }
  restoreTranscript();
  let site = window.location.origin;
  try { if (document.referrer) site = new URL(document.referrer).origin; } catch {}
  scheduleUpdates(0);
  chatTabs = window.V7ChatTabs?.(config.tenant + ':' + site, () => {
    // Never transfer an unfinished request or a private draft to another tab.
    if (busy || !token || !transcript.length) return '';
    const encoded = chatSession?.write(token, {messages:transcript,draft:input.value,pending:pendingText});
    if (!encoded) return '';
    const saved = JSON.parse(encoded);
    return JSON.stringify({version:1,token,expires:saved.expires,messages:saved.messages,draft:'',pending:''});
  }, (sharedToken, raw) => {
    if (token !== sharedToken && (busy || transcript.length)) return;
    const saved = chatSession?.read(sharedToken, raw);
    if (!saved) return;
    if (busy) { queuedRows = window.V7MergeChatRows(queuedRows, saved.messages); return; }
    token = sharedToken;
    try { storage?.setItem(key, token); } catch {}
    transcript = window.V7MergeChatRows(transcript, saved.messages);
    // Merge by stable message identity: a delayed peer cannot remove a reply.
    // Saving directly avoids a broadcast loop; drafts remain tab-local.
    const merged = chatSession?.write(token, {messages:transcript,draft:input.value,pending:''});
    restoreTranscript(merged, true);
  }, window.BroadcastChannel, previous => {
    if (previous !== token) return false;
    clearConversation(false); return true;
  });
  window.addEventListener('pageshow', event => {
    if (event.persisted && !busy) {
      try { token = sessionStorage.getItem(key) || ''; } catch {}
      restoreTranscript();
    }
  });
  // Reveal the iframe only after its theme, controls and event handlers exist.
  // This fixed readiness signal carries no customer or account information.
  const announceReady = () => {
    if (window.parent === window) return;
    let parentOrigin = "*";
    let loadId = "";
    try { if (document.referrer) parentOrigin = new URL(document.referrer).origin; } catch {}
    try { loadId = new URL(window.location.href).searchParams.get("v7_load") || ""; } catch {}
    window.parent.postMessage({type: "V7_WIDGET_READY", loadId}, parentOrigin);
  };
  // The parent keeps us hidden while loading; browsers may pause animation
  // callbacks in hidden frames, so readiness must not wait for a paint.
  announceReady();
})();
