import {useSyncExternalStore} from 'react';

export type DayPeriod = 'full_day' | 'day' | 'night';

export const DAY_PERIODS: ReadonlyArray<{
  id: DayPeriod;
  name: string;
  hours: string;
  description: string;
}> = [
  {id: 'full_day', name: 'Full Day', hours: '00:00–23:59', description: 'Use all available readings.'},
  {id: 'day', name: 'Day', hours: '06:00–17:59', description: 'Use daytime readings only.'},
  {id: 'night', name: 'Night', hours: '18:00–05:59', description: 'Use night-time readings only.'},
] as const;

const STORAGE_KEY = 'zetdc-day-period';
const periodIds = new Set(DAY_PERIODS.map(period => period.id));
const listeners = new Set<() => void>();

const validPeriod = (value: unknown): value is DayPeriod => periodIds.has(value as DayPeriod);
const storedPeriod = (): DayPeriod => {
  try {
    const value = window.localStorage.getItem(STORAGE_KEY);
    return validPeriod(value) ? value : 'full_day';
  } catch {
    return 'full_day';
  }
};

let activePeriod: DayPeriod = typeof window === 'undefined' ? 'full_day' : storedPeriod();

const notify = () => listeners.forEach(listener => listener());
const announceChange = () => {
  if (typeof window !== 'undefined') window.dispatchEvent(new CustomEvent('zetdc:day-period-changed', {detail: {dayPeriod: activePeriod}}));
};

if (typeof window !== 'undefined') {
  document.documentElement.dataset.dayPeriod = activePeriod;
  window.addEventListener('storage', event => {
    if (event.key !== STORAGE_KEY || !validPeriod(event.newValue) || event.newValue === activePeriod) return;
    activePeriod = event.newValue;
    document.documentElement.dataset.dayPeriod = activePeriod;
    announceChange();
    notify();
  });
}

export const getDayPeriod = () => activePeriod;
export const getDayPeriodDefinition = () => DAY_PERIODS.find(period => period.id === activePeriod)!;
export const getDayPeriodName = () => getDayPeriodDefinition().name;

export const setDayPeriod = (period: DayPeriod) => {
  if (!validPeriod(period)) return;
  const changed = period !== activePeriod;
  activePeriod = period;
  try { window.localStorage.setItem(STORAGE_KEY, period); } catch { /* The in-memory preference still applies. */ }
  document.documentElement.dataset.dayPeriod = period;
  if (changed) {
    announceChange();
    notify();
  }
};

export const subscribeDayPeriod = (listener: () => void) => {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
};

export const useDayPeriod = () => useSyncExternalStore(subscribeDayPeriod, getDayPeriod, (): DayPeriod => 'full_day');
