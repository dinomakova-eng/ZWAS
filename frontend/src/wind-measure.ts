import {useSyncExternalStore} from 'react';

export type WindMeasure = 'mps' | 'knots' | 'mph' | 'kmh';

export const WIND_MEASURES: ReadonlyArray<{
  id: WindMeasure;
  name: string;
  unit: string;
  factor: number;
}> = [
  {id: 'mps', name: 'Metres per second', unit: 'm/s', factor: 1},
  {id: 'knots', name: 'Knots', unit: 'knots', factor: 1.9438444924406},
  {id: 'mph', name: 'Miles per hour', unit: 'mph', factor: 2.2369362920544},
  {id: 'kmh', name: 'Kilometres per hour', unit: 'km/hr', factor: 3.6},
] as const;

const STORAGE_KEY = 'zetdc-wind-measure';
const measureIds = new Set(WIND_MEASURES.map(measure => measure.id));
const listeners = new Set<() => void>();
const numberFormatters = new Map<number, Intl.NumberFormat>();

const validMeasure = (value: unknown): value is WindMeasure => measureIds.has(value as WindMeasure);
const storedMeasure = (): WindMeasure => {
  try {
    const value = window.localStorage.getItem(STORAGE_KEY);
    return validMeasure(value) ? value : 'mps';
  } catch {
    return 'mps';
  }
};

let activeMeasure: WindMeasure = typeof window === 'undefined' ? 'mps' : storedMeasure();
let activeDefinition = WIND_MEASURES.find(measure => measure.id === activeMeasure)!;

const notify = () => listeners.forEach(listener => listener());

if (typeof window !== 'undefined') {
  document.documentElement.dataset.windMeasure = activeMeasure;
  window.addEventListener('storage', event => {
    if (event.key !== STORAGE_KEY || !validMeasure(event.newValue) || event.newValue === activeMeasure) return;
    activeMeasure = event.newValue;
    activeDefinition = WIND_MEASURES.find(measure => measure.id === activeMeasure)!;
    document.documentElement.dataset.windMeasure = activeMeasure;
    notify();
  });
}

export const getWindMeasure = () => activeMeasure;
export const getWindUnit = () => activeDefinition.unit;
export const getWindMeasureName = () => activeDefinition.name;
export const convertWind = (metresPerSecond: number) => Number(metresPerSecond) * activeDefinition.factor;

export const formatWindNumber = (metresPerSecond: number, digits = 2) => {
  let formatter = numberFormatters.get(digits);
  if (!formatter) {
    formatter = new Intl.NumberFormat('en-US', {minimumFractionDigits: digits, maximumFractionDigits: digits});
    numberFormatters.set(digits, formatter);
  }
  return formatter.format(convertWind(Number(metresPerSecond) || 0));
};

export const formatWind = (metresPerSecond: number, digits = 2) => `${formatWindNumber(metresPerSecond, digits)} ${getWindUnit()}`;
export const formatWindRange = (minimum: number, maximum: number, digits = 2) => `${formatWindNumber(minimum, digits)}–${formatWindNumber(maximum, digits)} ${getWindUnit()}`;

export const setWindMeasure = (measure: WindMeasure) => {
  if (!validMeasure(measure)) return;
  const changed = measure !== activeMeasure;
  activeMeasure = measure;
  activeDefinition = WIND_MEASURES.find(item => item.id === measure)!;
  try { window.localStorage.setItem(STORAGE_KEY, measure); } catch { /* The in-memory preference still applies. */ }
  document.documentElement.dataset.windMeasure = measure;
  if (changed) notify();
};

export const subscribeWindMeasure = (listener: () => void) => {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
};

export const useWindMeasure = () => useSyncExternalStore(subscribeWindMeasure, getWindMeasure, () => 'mps');
