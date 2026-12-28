<script lang="ts">
  import { onDestroy, onMount } from 'svelte';
  import { goto } from '$app/navigation';
  import {
    alertTargetHref,
    channelLabel,
    dialStateCopy,
    formatElapsed,
    readMutedPreference,
    RingtonePlayer,
    saveMutedPreference,
    type LiveRingAlert
  } from './liveRing';

  export let tenant = '';
  export let csrf = '';
  export let base = '';
  export let apiPrefix = '';
  export let canRead = false;
  export let canAck = false;

  const POLL_MS = 4000;
  let alerts: LiveRingAlert[] = [];
  let muted = false;
  let busyId = '';
  let nowMs = Date.now();
  let generation = 0;
  let controller: AbortController | null = null;
  let pollTimer: ReturnType<typeof setInterval> | null = null;
  let tickTimer: ReturnType<typeof setInterval> | null = null;
  let mounted = false;
  const player = new RingtonePlayer();

  function stopPolling() {
    if (pollTimer) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
    if (controller) {
      controller.abort();
      controller = null;
    }
  }

  async function fetchAlerts(targetTenant = tenant, expectedGeneration = generation) {
    if (!mounted || !canRead || !targetTenant) return;
    if (typeof document !== 'undefined' && document.hidden) return;
    controller?.abort();
    const current = new AbortController();
    controller = current;
    try {
      const response = await fetch(
        `${apiPrefix}/admin/api/live-ring?tenant=${encodeURIComponent(targetTenant)}`,
        { credentials: 'same-origin', signal: current.signal }
      );
      if (expectedGeneration !== generation) return;
      if (!response.ok) return;
      const data = await response.json();
      if (expectedGeneration !== generation) return;
      alerts = Array.isArray(data.alerts) ? (data.alerts as LiveRingAlert[]) : [];
      nowMs = Date.now();
    } catch {
      // Network interruptions stay quiet; the next visible poll recovers automatically.
    }
  }

  function startPolling(targetTenant: string) {
    stopPolling();
    generation += 1;
    const expectedGeneration = generation;
    alerts = [];
    if (!mounted || !canRead || !targetTenant) return;
    void fetchAlerts(targetTenant, expectedGeneration);
    pollTimer = setInterval(() => {
      void fetchAlerts(targetTenant, expectedGeneration);
    }, POLL_MS);
  }

  function toggleMute() {
    muted = !muted;
    saveMutedPreference(muted);
    if (!muted) player.unlock();
  }

  async function acknowledge(alert: LiveRingAlert, status: 'answered' | 'dismissed', navigate = false) {
    const href = alertTargetHref(alert, base, tenant);
    busyId = alert.id;
    try {
      if (canAck && csrf) {
        await fetch(
          `${apiPrefix}/admin/api/live-ring/${encodeURIComponent(alert.id)}/ack?tenant=${encodeURIComponent(tenant)}`,
          {
            method: 'POST',
            credentials: 'same-origin',
            headers: {
              'Content-Type': 'application/json',
              'X-CSRF-Token': csrf
            },
            body: JSON.stringify({ status })
          }
        );
      }
    } catch {
      // Remove locally so the operator is never stuck with a dismissed ring.
    } finally {
      alerts = alerts.filter((item) => item.id !== alert.id);
      busyId = '';
    }
    if (navigate) {
      await goto(href);
    }
  }

  function handleVisibility() {
    if (typeof document === 'undefined') return;
    if (document.hidden) {
      player.stop();
      return;
    }
    void fetchAlerts(tenant, generation);
  }

  function handleGesture() {
    player.unlock();
  }

  $: if (mounted) {
    startPolling(tenant);
  }

  $: if (mounted) {
    if (alerts.length > 0 && !muted && (typeof document === 'undefined' || !document.hidden)) {
      player.start();
    } else {
      player.stop();
    }
  }

  onMount(() => {
    mounted = true;
    muted = readMutedPreference();
    document.addEventListener('visibilitychange', handleVisibility);
    window.addEventListener('pointerdown', handleGesture, { passive: true });
    window.addEventListener('keydown', handleGesture, { passive: true });
    tickTimer = setInterval(() => {
      if (alerts.length > 0) nowMs = Date.now();
    }, 5000);
    startPolling(tenant);
  });

  onDestroy(() => {
    mounted = false;
    stopPolling();
    player.destroy();
    if (tickTimer) {
      clearInterval(tickTimer);
      tickTimer = null;
    }
    if (typeof document !== 'undefined') {
      document.removeEventListener('visibilitychange', handleVisibility);
    }
    if (typeof window !== 'undefined') {
      window.removeEventListener('pointerdown', handleGesture);
      window.removeEventListener('keydown', handleGesture);
    }
  });
</script>

{#if alerts.length > 0}
  <section class="live-ring" role="alert" aria-live="assertive" aria-label="Customer requesting a person">
    <div class="live-ring-head">
      <div class="live-ring-title">
        <span class="ring-icon" aria-hidden="true">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round">
            <path d="M22 16.92v3a2 2 0 0 1-2.18 2 19.79 19.79 0 0 1-8.63-3.07 19.5 19.5 0 0 1-6-6 19.79 19.79 0 0 1-3.07-8.67A2 2 0 0 1 4.11 2h3a2 2 0 0 1 2 1.72c.13.96.36 1.9.7 2.81a2 2 0 0 1-.45 2.11L8.09 9.91a16 16 0 0 0 6 6l1.27-1.27a2 2 0 0 1 2.11-.45c.91.34 1.85.57 2.81.7A2 2 0 0 1 22 16.92Z"/>
            <path d="M14.5 2.5a7 7 0 0 1 7 7"/>
            <path d="M14.5 6.5a3 3 0 0 1 3 3"/>
          </svg>
        </span>
        <h2>{alerts.length === 1 ? 'Customer wants to speak with a person' : `${alerts.length} customers waiting for a person`}</h2>
      </div>
      <button type="button" class="ring-mute" aria-pressed={muted} on:click={toggleMute}>
        {muted ? 'Unmute ring' : 'Mute ring'}
      </button>
    </div>

    <ul class="live-ring-list">
      {#each alerts as alert (alert.id)}
        {@const state = dialStateCopy(alert.dial_state)}
        <li class="live-ring-item">
          <div class="live-ring-meta">
            <div class="live-ring-badges">
              <span class="ring-pill" data-tone={state.tone}>
                {#if state.tone === 'ringing'}<span class="pulse-dot" aria-hidden="true"></span>{/if}
                {state.label}
              </span>
              <span class="channel-tag">{channelLabel(alert.channel)}</span>
              <span class="elapsed">{formatElapsed(alert.created, nowMs)}</span>
            </div>
            <p class="live-ring-caller">
              <strong>{alert.caller || 'Customer'}</strong>
              {#if alert.summary}
                <span class="summary">{alert.summary}</span>
              {/if}
            </p>
          </div>
          <div class="live-ring-actions">
            <button
              type="button"
              class="ring-primary"
              disabled={busyId === alert.id}
              on:click={() => acknowledge(alert, 'answered', true)}
            >
              Open &amp; answer
            </button>
            {#if canAck}
              <button
                type="button"
                class="ring-dismiss"
                disabled={busyId === alert.id}
                on:click={() => acknowledge(alert, 'dismissed', false)}
              >
                Dismiss
              </button>
            {/if}
          </div>
        </li>
      {/each}
    </ul>
  </section>
{/if}

<style>
  .live-ring {
    display: grid;
    gap: var(--v7-space-3);
    margin-block-end: var(--v7-space-5);
    padding-block: var(--v7-space-4);
    padding-inline: var(--v7-space-5);
    border: 1px solid var(--v7-warning-line);
    border-radius: var(--v7-radius-panel);
    background: var(--v7-warning-soft);
    color: var(--v7-ink);
  }
  .live-ring-head {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: var(--v7-space-3);
  }
  .live-ring-title {
    display: flex;
    align-items: center;
    gap: var(--v7-space-3);
    min-width: 0;
  }
  .live-ring-title h2 {
    margin: 0;
    font-family: var(--v7-font-body);
    font-size: var(--v7-text-md);
    font-weight: 700;
    letter-spacing: -0.01em;
    color: var(--v7-ink);
  }
  .ring-icon {
    display: grid;
    place-items: center;
    width: 34px;
    height: 34px;
    flex: none;
    border-radius: 50%;
    background: var(--v7-accent);
    color: #fff;
    animation: v7-ring-shake 1.6s var(--v7-ease-out) infinite;
  }
  .ring-icon svg {
    width: 18px;
    height: 18px;
  }
  .live-ring-list {
    list-style: none;
    margin: 0;
    padding: 0;
    display: grid;
    gap: var(--v7-space-2);
  }
  .live-ring-item {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: var(--v7-space-3) var(--v7-space-4);
    padding-block-start: var(--v7-space-3);
    border-block-start: 1px solid var(--v7-warning-line);
  }
  .live-ring-meta {
    display: grid;
    gap: 6px;
    min-width: 0;
    flex: 1 1 280px;
  }
  .live-ring-badges {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px;
    font-size: var(--v7-text-xs);
  }
  .ring-pill {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding-block: 2px;
    padding-inline: 10px;
    border-radius: var(--v7-radius-pill);
    border: 1px solid var(--v7-accent);
    background: var(--v7-mint-soft);
    color: var(--v7-on-mint);
    font-weight: 600;
  }
  .ring-pill[data-tone='attention'] {
    border-color: var(--v7-warning-line);
    background: var(--v7-surface);
    color: var(--v7-warning-ink);
  }
  .pulse-dot {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    background: var(--v7-accent);
    animation: v7-ring-pulse 1.4s ease-out infinite;
  }
  .channel-tag {
    padding-block: 2px;
    padding-inline: 9px;
    border-radius: var(--v7-radius-pill);
    border: 1px solid var(--v7-line);
    background: var(--v7-surface);
    color: var(--v7-ink-soft);
    font-weight: 600;
  }
  .elapsed {
    color: var(--v7-warning-ink);
    font-variant-numeric: tabular-nums;
    font-weight: 500;
  }
  .live-ring-caller {
    margin: 0;
    display: flex;
    flex-wrap: wrap;
    align-items: baseline;
    gap: 4px 10px;
    font-size: var(--v7-text-sm);
    line-height: 1.5;
    color: var(--v7-ink);
  }
  .summary {
    color: var(--v7-ink-soft);
    overflow-wrap: anywhere;
  }
  .live-ring-actions {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: var(--v7-space-2);
  }
  .ring-primary,
  .ring-dismiss,
  .ring-mute {
    min-height: 44px;
    padding-block: 8px;
    padding-inline: 16px;
    border-radius: var(--v7-radius-control);
    font-size: var(--v7-text-sm);
    font-weight: 600;
    cursor: pointer;
  }
  .ring-primary {
    border: 1px solid var(--v7-accent);
    background: var(--v7-accent);
    color: #fff;
  }
  .ring-primary:hover:not(:disabled) {
    background: var(--v7-accent-hover);
    border-color: var(--v7-accent-hover);
  }
  .ring-dismiss,
  .ring-mute {
    border: 1px solid var(--v7-control-line);
    background: var(--v7-surface);
    color: var(--v7-ink);
  }
  .ring-dismiss:hover:not(:disabled),
  .ring-mute:hover:not(:disabled) {
    border-color: var(--v7-accent);
    background: var(--v7-soft);
  }
  button:focus-visible {
    outline: 3px solid var(--v7-focus);
    outline-offset: 2px;
  }
  @keyframes v7-ring-shake {
    0%, 70%, 100% { transform: rotate(0deg); }
    76% { transform: rotate(-10deg); }
    82% { transform: rotate(10deg); }
    88% { transform: rotate(-8deg); }
    94% { transform: rotate(6deg); }
  }
  @keyframes v7-ring-pulse {
    0% { opacity: 1; transform: scale(1); }
    65% { opacity: 0.4; transform: scale(1.25); }
    100% { opacity: 1; transform: scale(1); }
  }
  @media (prefers-reduced-motion: reduce) {
    .ring-icon,
    .pulse-dot {
      animation: none;
    }
  }
  @media (max-width: 600px) {
    .live-ring {
      padding-inline: var(--v7-space-4);
    }
    .live-ring-actions {
      width: 100%;
    }
    .ring-primary,
    .ring-dismiss {
      flex: 1 1 auto;
    }
  }
</style>
