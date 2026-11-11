const API = '/api';
const CACHE_MS = 10 * 60_000;
const RESOURCE_CACHE_MS = 60 * 60_000;
const SESSION_CACHE_PREFIX = 'zetdc-api-cache:v1:';

type CacheEntry = {expires: number; path: string; promise: Promise<unknown>};
type StoredEntry = {expires: number; path: string; value: unknown};
const cache = new Map<string, CacheEntry>();
const resourceCache = new Map<string, CacheEntry>();
let cacheEpoch = 0;

const fingerprint = (value: string) => {
  let hash = 2166136261;
  for (let index = 0; index < value.length; index += 1) {
    hash ^= value.charCodeAt(index);
    hash = Math.imul(hash, 16777619);
  }
  return (hash >>> 0).toString(36);
};

const sessionKey = (path: string, token: string) => `${SESSION_CACHE_PREFIX}${fingerprint(`${token}:${path}`)}`;

const readSessionEntry = <T>(path: string, token: string): StoredEntry | null => {
  try {
    const key = sessionKey(path, token);
    const raw = window.sessionStorage.getItem(key);
    if (!raw) return null;
    const stored = JSON.parse(raw) as StoredEntry;
    if (stored.path !== path || stored.expires <= Date.now()) {
      window.sessionStorage.removeItem(key);
      return null;
    }
    return stored as StoredEntry & {value: T};
  } catch {
    return null;
  }
};

const persistSessionEntry = (path: string, token: string, expires: number, value: unknown, epoch: number) => {
  const save = () => {
    if (epoch !== cacheEpoch) return;
    try {
      window.sessionStorage.setItem(sessionKey(path, token), JSON.stringify({expires, path, value} satisfies StoredEntry));
    } catch {
      // Memory caching still keeps navigation fast when browser storage is unavailable or full.
    }
  };
  const requestIdle = (window as Window & {requestIdleCallback?: (callback: () => void, options?: {timeout: number}) => number}).requestIdleCallback;
  if (requestIdle) requestIdle(save, {timeout: 1500});
  else window.setTimeout(save, 0);
};

export type LiveRefreshResult = {
  status: 'refreshed' | 'current';
  global: boolean;
  provider: string;
  collected_for: string;
  collected_at: string;
  observed_through: string;
  sites: number;
  history_sites: number;
};

let liveRefreshPromise: Promise<LiveRefreshResult> | null = null;

export const getApiData = <T>(path: string, token: string, maxAge = CACHE_MS): Promise<T> => {
  const key = `${token}:${path}`;
  const existing = cache.get(key);
  if (existing && existing.expires > Date.now()) return existing.promise as Promise<T>;
  if (maxAge > 0) {
    const stored = readSessionEntry<T>(path, token);
    if (stored) {
      const promise = Promise.resolve(stored.value as T);
      cache.set(key, {expires: stored.expires, path, promise});
      return promise;
    }
  }
  const expires = Date.now() + maxAge;
  const requestEpoch = cacheEpoch;
  const promise = fetch(`${API}${path}`, {headers: {Authorization: `Bearer ${token}`}}).then(response => {
    if (!response.ok) throw new Error(`API request failed: ${response.status}`);
    return response.json() as Promise<T>;
  }).then(value => {
    if (maxAge > 0) persistSessionEntry(path, token, expires, value, requestEpoch);
    return value;
  }).catch(error => {
    cache.delete(key);
    throw error;
  });
  cache.set(key, {expires, path, promise});
  return promise;
};

export const getJsonResource = <T>(url: string, maxAge = RESOURCE_CACHE_MS): Promise<T> => {
  const existing = resourceCache.get(url);
  if (existing && existing.expires > Date.now()) return existing.promise as Promise<T>;
  const promise = fetch(url).then(response => {
    if (!response.ok) throw new Error(`Resource request failed: ${response.status}`);
    return response.json() as Promise<T>;
  }).catch(error => {
    resourceCache.delete(url);
    throw error;
  });
  resourceCache.set(url, {expires: Date.now() + maxAge, path: url, promise});
  return promise;
};

export const prefetchAnalytics = (token: string) => Promise.all([
  getApiData('/turbines', token),
  getApiData('/analytics/daily?days=90', token),
]);

const removeSessionEntries = (matches: (path: string) => boolean) => {
  try {
    for (let index = window.sessionStorage.length - 1; index >= 0; index -= 1) {
      const key = window.sessionStorage.key(index);
      if (!key?.startsWith(SESSION_CACHE_PREFIX)) continue;
      const raw = window.sessionStorage.getItem(key);
      const path = raw ? (JSON.parse(raw) as StoredEntry).path : '';
      if (matches(path)) window.sessionStorage.removeItem(key);
    }
  } catch {
    // Ignore inaccessible or malformed session entries.
  }
};

export const clearApiCache = () => {
  cacheEpoch += 1;
  cache.clear();
  removeSessionEntries(() => true);
};

if (typeof window !== 'undefined') {
  window.addEventListener('zetdc:day-period-changed', () => {
    clearApiCache();
    document.querySelectorAll<HTMLElement>('.reports-host,.analytics-host,.comparison-host,.prediction-host')
      .forEach(host => { host.dataset.scopeStale = 'true'; });
  });
}

export const clearLiveApiCache = () => {
  const isLivePath = (path: string) => path === '/overview-summary'
    || path === '/live-wind'
    || path.startsWith('/live-wind?')
    || path.includes('source=live');
  for (const [key, entry] of cache) if (isLivePath(entry.path)) cache.delete(key);
  removeSessionEntries(isLivePath);
};

export const invalidateApiData = (path: string, token: string) => {
  cache.delete(`${token}:${path}`);
  try {
    window.sessionStorage.removeItem(sessionKey(path, token));
  } catch {
    // Memory invalidation is still sufficient when session storage is unavailable.
  }
};

export const refreshLiveData = (token: string, trigger: 'system_open' | 'manual' = 'manual') => {
  if (liveRefreshPromise) return liveRefreshPromise;
  window.dispatchEvent(new CustomEvent('zetdc:live-data-refresh-started', {detail: {trigger}}));
  liveRefreshPromise = fetch(`${API}/live-wind/refresh`, {
    method: 'POST',
    headers: {Authorization: `Bearer ${token}`},
  }).then(async response => {
    if (!response.ok) {
      const payload = await response.json().catch(() => ({}));
      throw new Error(payload.detail || `Live refresh failed with status ${response.status}`);
    }
    return response.json() as Promise<LiveRefreshResult>;
  }).then(result => {
    if (result.status === 'refreshed') clearLiveApiCache();
    window.dispatchEvent(new CustomEvent('zetdc:live-data-refreshed', {detail: {...result, trigger}}));
    return result;
  }).catch(error => {
    window.dispatchEvent(new CustomEvent('zetdc:live-data-refresh-error', {
      detail: {trigger, message: error instanceof Error ? error.message : 'Live wind refresh failed'},
    }));
    throw error;
  }).finally(() => {
    liveRefreshPromise = null;
  });
  return liveRefreshPromise;
};
