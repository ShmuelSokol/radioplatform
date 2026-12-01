/**
 * Nobody reloads a page to see a change someone else made.
 *
 * The server tells every open tab, on the socket it keeps open anyway, that a
 * change was made and in which area ("queue", "schedules"; backend
 * services/change_push.py). This tab then asks again for the lists it is showing
 * that the change touches; lists it is not showing are marked old, so they are
 * fetched fresh when their page opens. Before this a playlist changed on a phone
 * stayed as it was on a desktop until a reload, and the control room's queue
 * followed another person's change only on its 10 s poll.
 *
 * - The tab that made the change passes the nudge over: it shows the result already.
 * - While the person is typing in a field or has a dialog open, nothing on screen
 *   is fetched again (a form filled from a list must not jump under their hands);
 *   it happens when they are done.
 * - Listener pages wait a random moment, so a thousand open Listen pages do not
 *   all ask in the same instant.
 */
import type { QueryClient } from '@tanstack/react-query';

/** Area of the address that was changed -> first word of the lists it touches. */
const TOUCHES: Record<string, string[]> = {
  queue: ['queue', 'queue-items', 'queue-activity', 'play-log', 'last-played', 'day-log', 'time-remaining',
    'spot-plan', 'sponsors-today', 'sponsor-item', 'stations-on-air'],
  stations: ['stations', 'station', 'stations-on-air', 'playout-status', 'spot-timing-defaults', 'epg',
    'holiday-music', 'rds-settings'],
  assets: ['assets', 'asset', 'asset-categories', 'asset-station-block', 'asset-history', 'asset-audio-url',
    'databank-items', 'databank-spots', 'databank-total', 'queue', 'review-queue', 'block-asset-search',
    'spot-search', 'holiday-items'],
  schedules: ['schedules', 'schedule-blocks', 'playlist-entries', 'schedule-look-ahead', 'schedule-preview',
    'timeline-preview', 'epg', 'queue'],
  playlists: ['playlist-templates', 'asset-type-combos', 'schedule-blocks', 'queue'],
  'program-blocks': ['program-blocks', 'program-blocks-preview', 'queue', 'slot-room', 'spot-plan'],
  'spot-schedules': ['spot-schedules', 'spot-plan', 'slot-room', 'sponsor-account', 'sponsor-clients', 'sponsors',
    'sponsors-today', 'sponsor-item', 'sponsor-missed', 'sponsor-missed-plays', 'sponsor-upcoming-schedule',
    'spot-timing-defaults', 'databank-spots', 'queue'],
  sponsors: ['sponsors', 'sponsor-clients', 'sponsor-account', 'sponsor-plays', 'sponsor-item', 'slot-room'],
  'spot-recordings': ['spot-recordings', 'sponsor-account', 'sponsor-my-spots', 'spot-search'],
  campaigns: ['campaigns', 'campaign', 'campaign-drafts', 'campaign-comments'],
  sponsorship: ['sponsorship-rules', 'sponsorship-rules-history'],
  holidays: ['holidays', 'queue', 'schedule-look-ahead'],
  'holiday-music': ['holiday-music', 'holiday-days', 'holiday-items', 'holiday-suggest'],
  rules: ['rules'],
  categories: ['categories', 'analytics-categories'],
  'asset-types': ['asset-types', 'assetTypes', 'asset-type-combos', 'databank-types'],
  users: ['users', 'public-hosts'],
  alerts: ['alerts'],
  'live-shows': ['live-shows', 'live-show', 'show-calls'],
  'caller-profiles': ['show-calls'],
  'song-requests': ['song-requests', 'song-request-count', 'song-requests-top'],
  archives: ['archives'],
  rds: ['rds-settings', 'rds-messages', 'rds-preview'],
  'weather-readouts': ['weather-readouts'],
  emergency: ['emergency-active', 'emergency-log', 'emergency-status'],
  reviews: ['review-queues', 'review-queue', 'next-review-item'],
  'bug-reports': ['bug-reports', 'bug-report'],
  databank: ['databank-items', 'databank-spots', 'spot-schedules'],
  'omer-count': ['stations'],
  billing: ['invoices', 'billing-summary'],
  'site-release': ['site-release'],
};

/** Lists that poll anyway: fetching them again never disturbs a form, so typing in the
 *  control room's search box does not hold back another person's queue change. */
const POLLED = new Set(['queue', 'play-log', 'day-log', 'alerts', 'live-shows', 'live-show', 'show-calls',
  'song-requests', 'song-request-count', 'sponsors-today', 'emergency-active', 'emergency-status',
  'emergency-log', 'playout-status', 'stations-on-air', 'time-remaining']);

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const MAX_OWN = 80;
const ownRequests: string[] = [];

let client: QueryClient | null = null;
/** head -> station ids changed ('' = any station) that wait until the person stops typing */
const held = new Map<string, Set<string>>();
let heldTimer: ReturnType<typeof setInterval> | null = null;

/** The API client names every change this tab sends, so its own nudge is passed over. */
export function noteOwnChange(requestId: string) {
  ownRequests.push(requestId);
  if (ownRequests.length > MAX_OWN) ownRequests.shift();
}

/** A field with the caret in it, or an open dialog: the screen must not change under it. */
export function personIsBusy(doc: Document = document): boolean {
  const el = doc.activeElement as HTMLElement | null;
  if (el) {
    const tag = el.tagName;
    if (tag === 'TEXTAREA' || tag === 'SELECT' || el.isContentEditable) return true;
    if (tag === 'INPUT') {
      const type = (el as HTMLInputElement).type;
      if (!['checkbox', 'radio', 'button', 'submit', 'range'].includes(type)) return true;
    }
  }
  return !!doc.querySelector('[role="dialog"], dialog[open]');
}

export function headsFor(area: string): string[] {
  return TOUCHES[area] ?? [area];
}

function refresh(heads: Map<string, Set<string>>, activeToo: boolean) {
  if (!client) return;
  client.invalidateQueries({
    predicate: (query) => {
      const key = query.queryKey;
      if (heads.has('*')) return true;
      const stations = heads.get(String(key[0]));
      if (!stations) return false;
      if (stations.has('')) return true;
      // A list of one station is left alone by a change to another station
      const named = key.slice(1).find((part) => typeof part === 'string' && UUID.test(part));
      return !named || stations.has(named as string);
    },
    refetchType: activeToo ? 'active' : 'none',
  });
}

function flushHeld() {
  if (!held.size) {
    if (heldTimer) { clearInterval(heldTimer); heldTimer = null; }
    return;
  }
  if (personIsBusy()) return;
  const now = new Map(held);
  held.clear();
  if (heldTimer) { clearInterval(heldTimer); heldTimer = null; }
  refresh(now, true);
}

export interface ChangeNudge { area?: string; station?: string | null; rids?: string[] }

export function onChanged(data: ChangeNudge) {
  if (!client || !data?.area) return;
  const rids = data.rids ?? [];
  if (rids.length && rids.every((r) => ownRequests.includes(r))) return;
  const heads = new Map<string, Set<string>>();
  // '*': the socket was away and is back, anything may have changed meanwhile
  if (data.area === '*') heads.set('*', new Set(['']));
  else for (const head of headsFor(data.area)) heads.set(head, new Set([data.station || '']));

  const signedIn = (() => { try { return !!localStorage.getItem('access_token'); } catch { return false; } })();
  const go = () => {
    if (personIsBusy()) {
      const polled = new Map([...heads].filter(([head]) => POLLED.has(head)));
      if (polled.size) refresh(polled, true);
      for (const head of polled.keys()) heads.delete(head);
      // Old from now on (so nothing stale is shown as fresh later); fetched when they are done
      refresh(heads, false);
      for (const [head, stations] of heads) {
        const waiting = held.get(head) ?? new Set<string>();
        stations.forEach((s) => waiting.add(s));
        held.set(head, waiting);
      }
      if (!heldTimer) heldTimer = setInterval(flushHeld, 1_000);
      return;
    }
    refresh(heads, true);
  };
  if (signedIn) go();
  else setTimeout(go, Math.random() * 2_000);
}

export function startLiveRefresh(qc: QueryClient) {
  client = qc;
  if (typeof window === 'undefined') return;
  window.addEventListener('kbr-data-changed', (e) => onChanged((e as CustomEvent<ChangeNudge>).detail));
  window.addEventListener('focusout', () => setTimeout(flushHeld, 50));
}
