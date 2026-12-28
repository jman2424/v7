import { workspaceHref } from './workspaceArchitecture';

export type LiveRingChannel = 'phone' | 'web' | 'whatsapp' | 'email';
export type LiveRingDialState =
  | 'ringing_team'
  | 'ringing_backup'
  | 'dashboard_only'
  | 'missed'
  | 'connected';

export type LiveRingAlert = {
  id: string;
  tenant: string;
  channel: LiveRingChannel | string;
  caller: string;
  summary: string;
  dial_state: LiveRingDialState | string;
  status: string;
  action_section: string;
  reference: string;
  created: number;
  updated: number;
  expires_at: number;
};

const MUTE_KEY = 'v7.ring.muted';

export function channelLabel(channel: string): string {
  switch (channel) {
    case 'phone':
      return 'Phone call';
    case 'whatsapp':
      return 'WhatsApp';
    case 'email':
      return 'Email';
    case 'web':
    default:
      return 'Website chat';
  }
}

export function dialStateCopy(dialState: string): { label: string; tone: 'ringing' | 'attention' | 'done' } {
  switch (dialState) {
    case 'ringing_team':
      return { label: 'Ringing team line', tone: 'ringing' };
    case 'ringing_backup':
      return { label: 'Trying backup number', tone: 'attention' };
    case 'missed':
      return { label: 'No answer — call back', tone: 'attention' };
    case 'connected':
      return { label: 'Connected', tone: 'done' };
    case 'dashboard_only':
    default:
      return { label: 'Needs a real person', tone: 'ringing' };
  }
}

export function alertTargetHref(alert: Pick<LiveRingAlert, 'channel' | 'action_section'>, base: string, tenant: string): string {
  if (alert.action_section === 'phone' || alert.action_section === 'phone_review' || alert.channel === 'phone') {
    return workspaceHref(base, 'channels', 'phone', tenant, 'review');
  }
  return workspaceHref(base, 'customers', 'messages', tenant);
}

export function formatElapsed(createdSeconds: number, nowMs = Date.now()): string {
  const diff = Math.max(0, Math.floor(nowMs / 1000 - createdSeconds));
  if (diff < 5) return 'Just now';
  if (diff < 60) return `${diff}s ago`;
  const minutes = Math.floor(diff / 60);
  if (minutes < 60) return `${minutes}m ago`;
  return `${Math.floor(minutes / 60)}h ago`;
}

export function readMutedPreference(): boolean {
  try {
    return typeof localStorage !== 'undefined' && localStorage.getItem(MUTE_KEY) === '1';
  } catch {
    return false;
  }
}

export function saveMutedPreference(muted: boolean): void {
  try {
    if (typeof localStorage === 'undefined') return;
    if (muted) localStorage.setItem(MUTE_KEY, '1');
    else localStorage.removeItem(MUTE_KEY);
  } catch {
    // Ignore storage quota or private browsing errors.
  }
}

type AudioContextCtor = typeof AudioContext;

export class RingtonePlayer {
  private ctx: AudioContext | null = null;
  private timer: ReturnType<typeof setInterval> | null = null;
  private active = false;

  private ensureContext(): AudioContext | null {
    if (typeof window === 'undefined') return null;
    const Ctor: AudioContextCtor | undefined =
      window.AudioContext || (window as unknown as { webkitAudioContext?: AudioContextCtor }).webkitAudioContext;
    if (!Ctor) return null;
    if (!this.ctx) {
      try {
        this.ctx = new Ctor();
      } catch {
        return null;
      }
    }
    if (this.ctx.state === 'suspended') {
      void this.ctx.resume().catch(() => {});
    }
    return this.ctx;
  }

  public unlock(): void {
    const ctx = this.ensureContext();
    if (ctx && ctx.state === 'suspended') {
      void ctx.resume().catch(() => {});
    }
  }

  private playDoubleBurr(): void {
    const ctx = this.ensureContext();
    if (!ctx || ctx.state !== 'running') return;
    try {
      const now = ctx.currentTime;
      const bursts = [
        [0, 0.32],
        [0.48, 0.32]
      ] as const;
      for (const [offset, duration] of bursts) {
        const gain = ctx.createGain();
        gain.gain.setValueAtTime(0.0001, now + offset);
        gain.gain.exponentialRampToValueAtTime(0.045, now + offset + 0.025);
        gain.gain.setValueAtTime(0.045, now + offset + duration - 0.04);
        gain.gain.exponentialRampToValueAtTime(0.0001, now + offset + duration);
        gain.connect(ctx.destination);

        // Soft UK-style dual-tone ring (400 Hz + 450 Hz).
        for (const freq of [400, 450]) {
          const osc = ctx.createOscillator();
          osc.type = 'sine';
          osc.frequency.setValueAtTime(freq, now + offset);
          osc.connect(gain);
          osc.start(now + offset);
          osc.stop(now + offset + duration + 0.02);
        }
      }
    } catch {
      // Never surface audio synthesis failures into the workspace UI.
    }
  }

  public start(): void {
    if (this.active) return;
    this.active = true;
    this.playDoubleBurr();
    this.timer = setInterval(() => {
      if (this.active) this.playDoubleBurr();
    }, 3600);
  }

  public stop(): void {
    this.active = false;
    if (this.timer) {
      clearInterval(this.timer);
      this.timer = null;
    }
  }

  public destroy(): void {
    this.stop();
    if (this.ctx) {
      void this.ctx.close().catch(() => {});
      this.ctx = null;
    }
  }
}
