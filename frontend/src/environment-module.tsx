import { useEffect, useRef, useState } from 'react';
import L from 'leaflet';
import {getApiData, getJsonResource} from './data-client';
import type {DayPeriod} from './day-night';
import {convertWind, formatWind, formatWindNumber, formatWindRange, getWindUnit, subscribeWindMeasure} from './wind-measure';

const IRENA_WMS = 'https://irena-ga.azurewebsites.net/geoserver/wms';
const IRENA_LAYER = 'vortex:M.100.year';
const ZIMBABWE_VIEW: L.LatLngBoundsExpression = [[-22.55, 25.15], [-15.55, 33.15]];
const SOLAR_IRRADIANCE_IMAGE_BOUNDS: L.LatLngBoundsExpression = [[-23, 25], [-15, 34]];

const focusZimbabwe = (map: L.Map) => {
  map.fitBounds(ZIMBABWE_VIEW, { padding: [16, 16] });
  map.setZoom(map.getZoom() + .75);
};

type EnvironmentModuleProps = {
  token: string;
  active: boolean;
  dayPeriod: DayPeriod;
};

type Turbine = {
  id: number;
  name: string;
  lat: number;
  lon: number;
  region?: string;
  district?: string;
  source_id?: string;
  status?: string;
  average_wind_speed?: number;
  wind_speed_stddev?: number;
  latest_wind_speed?: number;
  latest_wind_direction?: number;
  latest_temperature?: number;
  latest_humidity?: number;
  latest_air_pressure?: number;
  latest_air_density?: number;
  last_reading_at?: string;
};

type LiveWindResponse = {
  metadata?: {
    provider?: string;
    collected_at?: string;
    stale?: boolean;
  };
  stations?: Turbine[];
};

type SolarResourceResponse = {
  latitude: number;
  longitude: number;
  region?: string;
  district?: string;
  ghi_kwh_m2_day: number;
  dni_kwh_m2_day: number;
  pvout_kwh_kwp_day: number;
  period: string;
  source: string;
  provider: string;
  source_last_modified: string;
  downloaded_at: string;
  resolution_degrees: number;
};

type LiveSolarPointResponse = {
  latitude: number;
  longitude: number;
  ghi_w_m2: number | null;
  dni_w_m2: number | null;
  dhi_w_m2: number | null;
  is_day: boolean;
  observed_at?: string;
  period: string;
  source: string;
  provider: string;
  unit: string;
};

type LiveSolarAfricaResponse = {
  metadata: {
    provider: string;
    variable: string;
    label: string;
    unit: string;
    period: string;
    collected_at: string;
    valid_time?: string;
    stale?: boolean;
  };
  grid: {
    north: number;
    south: number;
    west: number;
    east: number;
    rows: number;
    cols: number;
    latitudes: number[];
    longitudes: number[];
    values_w_m2: Array<number | null>;
  };
};

type OsmLocation = {
  name?: string;
  display_name?: string;
  feature_type?: string;
  source?: string;
};

type WindWindowStats = {
  average: number;
  minimum: number;
  maximum: number;
  start_date: string;
  end_date: string;
  days: number;
  samples?: number;
};

type WindDailyStats = {
  date: string;
  average: number;
  minimum: number;
  maximum: number;
  samples?: number;
};

type EnvironmentWindSummary = {
  point: { latitude: number; longitude: number; region?: string; district?: string };
  closest_wind_point: {
    id: number;
    name: string;
    latitude: number;
    longitude: number;
    distance_km: number;
    region?: string;
    district?: string;
  };
  observed: {
    live: WindWindowStats | null;
    mast: WindWindowStats | null;
    live_daily: WindDailyStats[];
    mast_daily: WindDailyStats[];
  };
  forecast: {
    live: WindWindowStats | null;
    mast: WindWindowStats | null;
    blended: WindWindowStats | null;
    daily: Array<{ date: string; wind_speed: number; lower: number; upper: number }>;
  };
  method: {
    label: string;
    live_weight_pct: number;
    mast_weight_pct: number;
    mast_model?: string;
    mast_model_mae?: number | null;
    live_available: boolean;
  };
};

type PopupGridContext = {
  nearestSubstation: { name: string; distance: number } | null;
  nearestTransformer: { name: string; distance: number } | null;
};

type Selection = {
  label: string;
  title: string;
  note: string;
  rows: Array<[string, string]>;
  latitude?: number;
  longitude?: number;
  nearby?: NearbyAsset[];
};

type NearbyAsset = {
  kind: string;
  name: string;
  distance: number;
  latitude: number;
  longitude: number;
};

type LayerKey = 'annualWind' | 'solarRadiance' | 'liveWind' | 'mastWind' | 'regions' | 'overhead' | 'cables' | 'stations' | 'transformers';

const layerLabels: Array<{ key: LayerKey; label: string; className: string }> = [
  { key: 'annualWind', label: 'IRENA annual wind · 100 m', className: 'wind' },
  { key: 'solarRadiance', label: 'Solar irradiance · live Africa + Zimbabwe', className: 'solar' },
  { key: 'liveWind', label: 'Live wind conditions · 10 m', className: 'live-wind' },
  { key: 'mastWind', label: 'Wind Masts', className: 'mast-wind' },
  { key: 'regions', label: 'ZETDC regional boundaries', className: 'regions' },
  { key: 'overhead', label: 'ZESA overhead lines · 11/33/88–330 kV', className: 'overhead voltage-lines' },
  { key: 'cables', label: 'ZESA underground cables', className: 'cable' },
  { key: 'stations', label: 'ZESA substations / stations', className: 'station' },
  { key: 'transformers', label: 'ZESA transformers', className: 'transformer' },
];

const initialLayerVisibility: Record<LayerKey, boolean> = {
  annualWind: true,
  solarRadiance: false,
  liveWind: true,
  mastWind: true,
  regions: true,
  overhead: true,
  cables: true,
  stations: true,
  transformers: true,
};

type MapSummary = {
  mastPoints: number;
  livePoints: number;
  stations: number;
  transformers: number;
  routes: number;
};

const emptySummary: MapSummary = { mastPoints: 0, livePoints: 0, stations: 0, transformers: 0, routes: 0 };

const safeText = (value: unknown) => String(value ?? 'Not listed').replace(/[&<>"']/g, character => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
}[character]!));

const distanceLabel = (metres: number) => metres >= 1000 ? `${(metres / 1000).toFixed(1)} km` : `${Math.round(metres)} m`;

const resourceBand = (windSpeed: number) => {
  if (windSpeed < 4) return 'Low';
  if (windSpeed < 6) return 'Moderate';
  if (windSpeed < 7.5) return 'Good';
  return 'Strong';
};

const windColor = (windSpeed: number) => {
  if (windSpeed < 4) return '#2f80ed';
  if (windSpeed < 6) return '#00b8a9';
  if (windSpeed < 7.5) return '#f2c94c';
  return '#eb5757';
};

const clamp = (value: number, minimum = 0, maximum = 1) => Math.max(minimum, Math.min(maximum, value));

const liveSolarColor = (irradiance: number): [number, number, number, number] => {
  if (!Number.isFinite(irradiance) || irradiance <= 2) return [255, 247, 188, 0];
  const stops: Array<[number, [number, number, number]]> = [
    [0, [255, 247, 188]],
    [.25, [254, 227, 145]],
    [.5, [254, 196, 79]],
    [.75, [254, 119, 38]],
    [1, [215, 48, 31]],
  ];
  const amount = clamp(irradiance / 1000);
  const scaled = amount * (stops.length - 1);
  const left = Math.min(stops.length - 2, Math.floor(scaled));
  const mix = scaled - left;
  const first = stops[left][1];
  const second = stops[left + 1][1];
  return [
    Math.round(first[0] + (second[0] - first[0]) * mix),
    Math.round(first[1] + (second[1] - first[1]) * mix),
    Math.round(first[2] + (second[2] - first[2]) * mix),
    Math.round(58 + amount * 112),
  ];
};

const liveSolarRaster = (payload: LiveSolarAfricaResponse) => {
  const { rows, cols, values_w_m2: values } = payload.grid;
  if (rows < 2 || cols < 2 || values.length !== rows * cols) throw new Error('Invalid live solar grid');
  const width = Math.max(540, (cols - 1) * 40);
  const height = Math.max(600, (rows - 1) * 40);
  const canvas = document.createElement('canvas');
  canvas.width = width;
  canvas.height = height;
  const context = canvas.getContext('2d');
  if (!context) throw new Error('Canvas rendering is unavailable');
  const image = context.createImageData(width, height);
  const valueAt = (row: number, column: number) => {
    const value = Number(values[row * cols + column]);
    return Number.isFinite(value) ? Math.max(0, value) : 0;
  };
  for (let y = 0; y < height; y += 1) {
    const gridY = y / (height - 1) * (rows - 1);
    const top = Math.min(rows - 2, Math.floor(gridY));
    const yMix = gridY - top;
    for (let x = 0; x < width; x += 1) {
      const gridX = x / (width - 1) * (cols - 1);
      const left = Math.min(cols - 2, Math.floor(gridX));
      const xMix = gridX - left;
      const topValue = valueAt(top, left) * (1 - xMix) + valueAt(top, left + 1) * xMix;
      const bottomValue = valueAt(top + 1, left) * (1 - xMix) + valueAt(top + 1, left + 1) * xMix;
      const [red, green, blue, alpha] = liveSolarColor(topValue * (1 - yMix) + bottomValue * yMix);
      const offset = (y * width + x) * 4;
      image.data[offset] = red;
      image.data[offset + 1] = green;
      image.data[offset + 2] = blue;
      image.data[offset + 3] = alpha;
    }
  }
  context.putImageData(image, 0, 0);
  return canvas.toDataURL('image/png');
};

const compactWindValue = (value: number | undefined) => Number.isFinite(Number(value)) ? formatWindNumber(Number(value)) : '—';
const compactDayDate = (value: string) => new Intl.DateTimeFormat('en-ZW', { weekday: 'short', day: '2-digit', month: 'short', timeZone: 'UTC' }).format(new Date(`${value}T00:00:00Z`));

const observedDayCell = (stats?: WindDailyStats) => stats
  ? `<span class="environment-observed-cell"><small>${compactDayDate(stats.date)}</small><strong>${compactWindValue(stats.average)} avg</strong><em>${compactWindValue(stats.minimum)}–${compactWindValue(stats.maximum)}</em></span>`
  : '<span class="environment-observed-cell unavailable"><small>No source day</small><strong>—</strong><em>—</em></span>';

const observedDailyRows = (summary: EnvironmentWindSummary) => Array.from({ length: 7 }, (_, index) => `
  <div class="environment-observed-row">
    <b>${index + 1}</b>
    ${observedDayCell(summary.observed.live_daily[index])}
    ${observedDayCell(summary.observed.mast_daily[index])}
  </div>`).join('');

const forecastDailyRows = (summary: EnvironmentWindSummary) => summary.forecast.daily.slice(0, 7).map(row => `
  <div class="environment-forecast-row">
    <b>${compactDayDate(row.date)}</b>
    <span>${compactWindValue(row.wind_speed)}</span>
    <span>${compactWindValue(row.lower)}</span>
    <span>${compactWindValue(row.upper)}</span>
  </div>`).join('');

const windWindowLabel = (stats: WindWindowStats | null) => stats
  ? `${formatWindNumber(stats.average)} avg · ${formatWindRange(stats.minimum, stats.maximum)}`
  : 'Not available';

const windAnalysisPopup = (
  title: string,
  point: L.LatLng,
  summary: EnvironmentWindSummary | null,
  gridContext: PopupGridContext,
  pending = true,
) => {
  const nearest = summary?.closest_wind_point;
  const method = summary?.method;
  const methodLabel = method?.live_available
    ? '100% live Open-Meteo point forecast · no Wind Mast input'
    : 'Live Open-Meteo forecast unavailable · no Wind Mast substitution';
  return `<div class="environment-wind-popup">
    <header><small>DAILY WIND DETAIL</small><strong>${safeText(title)}</strong><span>${point.lat.toFixed(5)}, ${point.lng.toFixed(5)}</span></header>
    <div class="environment-point-context">
      <span><small>ZESA region</small><b>${safeText(summary?.point.region || 'Locating…')}</b></span>
      <span><small>ZESA district</small><b>${safeText(summary?.point.district || 'Locating…')}</b></span>
      <span><small>Closest wind point</small><b>${safeText(nearest?.name || 'Locating…')}</b>${nearest ? `<em>${nearest.distance_km.toFixed(1)} km</em>` : ''}</span>
      <span><small>Nearest substation</small><b>${safeText(gridContext.nearestSubstation?.name || 'Not available')}</b>${gridContext.nearestSubstation ? `<em>${distanceLabel(gridContext.nearestSubstation.distance)}</em>` : ''}</span>
      <span><small>Nearest transformer</small><b>${safeText(gridContext.nearestTransformer?.name || 'Not available')}</b>${gridContext.nearestTransformer ? `<em>${distanceLabel(gridContext.nearestTransformer.distance)}</em>` : ''}</span>
    </div>
    ${summary ? `<div class="environment-wind-daily-layout"><section><div class="environment-wind-section-title"><b>Previous 7 source days</b><span>daily avg · min–max ${getWindUnit()}</span></div><div class="environment-observed-table"><div class="environment-observed-row heading"><b>Day</b><span>Live 10 m</span><span>Wind Masts</span></div>${observedDailyRows(summary)}</div></section><section><div class="environment-wind-section-title"><b>Next 7 days</b><span>live forecast · ${getWindUnit()}</span></div><div class="environment-forecast-table"><div class="environment-forecast-row heading"><b>Date</b><span>Avg</span><span>Min</span><span>Max</span></div>${forecastDailyRows(summary)}</div></section></div><footer>${safeText(methodLabel)}</footer>` : pending ? '<div class="environment-wind-loading"><i></i><span>Preparing observed and forecast wind…</span></div>' : '<div class="environment-wind-loading unavailable"><span>Seven-day wind analysis is temporarily unavailable.</span></div>'}
  </div>`;
};

const solarAnalysisPopup = (
  title: string,
  point: L.LatLng,
  resource: SolarResourceResponse | null,
  pending = true,
) => `<div class="environment-wind-popup environment-solar-popup">
    <header><small>SOLAR RADIANCE DETAIL</small><strong>${safeText(title)}</strong><span>${point.lat.toFixed(5)}, ${point.lng.toFixed(5)}</span></header>
    ${resource ? `<div class="environment-solar-context">
      <span><small>Location</small><b>${safeText(title)}</b></span>
      <span><small>Coordinates</small><b>${point.lat.toFixed(5)}, ${point.lng.toFixed(5)}</b></span>
      <span><small>ZESA region</small><b>${safeText(resource.region || 'Not available')}</b></span>
      <span><small>ZESA district</small><b>${safeText(resource.district || 'Not available')}</b></span>
    </div>
    <div class="environment-solar-metrics">
      <article><small>GHI</small><strong>${resource.ghi_kwh_m2_day.toFixed(3)}</strong><span>kWh/m²/day</span><p>Global horizontal irradiation</p></article>
      <article><small>DNI</small><strong>${resource.dni_kwh_m2_day.toFixed(3)}</strong><span>kWh/m²/day</span><p>Direct normal irradiation</p></article>
      <article><small>PVOUT</small><strong>${resource.pvout_kwh_kwp_day.toFixed(3)}</strong><span>kWh/kWp/day</span><p>Photovoltaic power potential</p></article>
    </div>
    <footer>${safeText(resource.source)} · ${safeText(resource.period)}</footer>`
      : pending ? '<div class="environment-wind-loading"><i></i><span>Reading GHI, DNI and PVOUT for this location…</span></div>' : '<div class="environment-wind-loading unavailable"><span>Solar resource values are unavailable at this location. Select a point inside Zimbabwe.</span></div>'}
  </div>`;

const routeDistance = (point: L.LatLng, feature: any) => {
  const lines = feature.geometry?.type === 'MultiLineString' ? feature.geometry.coordinates : [feature.geometry?.coordinates || []];
  const latitudeScale = 110540;
  const longitudeScale = 111320 * Math.cos(point.lat * Math.PI / 180);
  const px = point.lng * longitudeScale;
  const py = point.lat * latitudeScale;
  let closest = { distance: Number.POSITIVE_INFINITY, latitude: Number(feature.properties?.measure_lat), longitude: Number(feature.properties?.measure_lon) };
  for (const line of lines) {
    for (let index = 1; index < line.length; index += 1) {
      const [lonA, latA] = line[index - 1];
      const [lonB, latB] = line[index];
      const ax = lonA * longitudeScale;
      const ay = latA * latitudeScale;
      const bx = lonB * longitudeScale;
      const by = latB * latitudeScale;
      const dx = bx - ax;
      const dy = by - ay;
      const denominator = dx * dx + dy * dy;
      const amount = denominator ? Math.max(0, Math.min(1, ((px - ax) * dx + (py - ay) * dy) / denominator)) : 0;
      const x = ax + amount * dx;
      const y = ay + amount * dy;
      const distance = Math.hypot(px - x, py - y);
      if (distance < closest.distance) closest = { distance, latitude: y / latitudeScale, longitude: x / longitudeScale };
    }
  }
  return closest;
};

export function EnvironmentModule({ token, active, dayPeriod }: EnvironmentModuleProps) {
  const mapElementRef = useRef<HTMLDivElement>(null);
  const analysisPopupRef = useRef<HTMLDivElement>(null);
  const leafletMapRef = useRef<L.Map | null>(null);
  const windLayerRef = useRef<L.TileLayer.WMS | null>(null);
  const mapLayersRef = useRef<Partial<Record<LayerKey, L.Layer>>>({});
  const queryMarkerRef = useRef<L.CircleMarker | null>(null);
  const solarVisibleRef = useRef(false);
  const appliedDayPeriodRef = useRef(dayPeriod);
  const [scopeRevision, setScopeRevision] = useState(0);
  const [summary, setSummary] = useState<MapSummary>(emptySummary);
  const [opacity, setOpacity] = useState(68);
  const [layerVisibility, setLayerVisibility] = useState(initialLayerVisibility);
  const [copyStatus, setCopyStatus] = useState('');
  const [status, setStatus] = useState('Loading annual, live, Wind Masts and ZESA spatial layers…');
  const [liveSolarStatus, setLiveSolarStatus] = useState({ state: 'loading', label: 'Loading live Africa irradiance…' });
  const [selection, setSelection] = useState<Selection>({
    label: 'MAP INSPECTOR',
    title: 'Explore Zimbabwe',
    note: 'Select a live wind halo, Wind Mast, grid asset, or any location on the map. Turn on solar irradiance to inspect GHI, DNI and PVOUT.',
    rows: [['Default map', 'Wind resource and grid intelligence'], ['Solar filter', 'Available on demand'], ['Map interaction', 'Pan, zoom and inspect']],
  });

  useEffect(() => subscribeWindMeasure(() => {
    if (analysisPopupRef.current) analysisPopupRef.current.hidden = true;
    setSelection({
      label: 'MAP INSPECTOR',
      title: 'Wind measure updated',
      note: `Wind values now use ${getWindUnit()}. Select a map point or asset to refresh its analysis.`,
      rows: [['Wind measure', getWindUnit()], ['Map interaction', 'Pan, zoom and inspect']],
    });
  }), []);

  useEffect(() => {
    if (!active || appliedDayPeriodRef.current === dayPeriod) return;
    appliedDayPeriodRef.current = dayPeriod;
    setScopeRevision(revision => revision + 1);
  }, [active, dayPeriod]);

  useEffect(() => {
    if (!mapElementRef.current) return;

    let disposed = false;
    let inspectionSequence = 0;
    let analysisPoint: L.LatLng | null = null;
    let inspectPoint: (point: L.LatLng) => void = () => undefined;
    let gridLoadPromise: Promise<void> | null = null;
    const windTooltipUpdaters: Array<() => void> = [];
    const stopWindMeasureUpdates = subscribeWindMeasure(() => windTooltipUpdaters.forEach(update => update()));

    const positionAnalysisPopup = () => {
      const popup = analysisPopupRef.current;
      if (!analysisPoint || !popup || popup.hidden) return;
      popup.style.left = '50%';
      popup.style.top = '50%';
    };

    const closeAnalysisPopup = () => {
      analysisPoint = null;
      if (analysisPopupRef.current) analysisPopupRef.current.hidden = true;
    };

    const showAnalysisPopup = (point: L.LatLng, content: string) => {
      const popup = analysisPopupRef.current;
      if (!popup) return;
      analysisPoint = point;
      popup.innerHTML = `<button type="button" class="environment-analysis-close" aria-label="Close map analysis">×</button>${content}`;
      popup.hidden = false;
      popup.querySelector<HTMLButtonElement>('.environment-analysis-close')?.addEventListener('click', closeAnalysisPopup, { once: true });
      requestAnimationFrame(positionAnalysisPopup);
    };

    // Show the navigable map immediately. The large infrastructure register
    // continues loading without holding the whole page behind a blank panel.
    const map = L.map(mapElementRef.current, {
      zoomControl: true,
      minZoom: 5,
      maxZoom: 16,
      zoomSnap: .25,
      preferCanvas: true,
    });
    map.on('move zoom resize', positionAnalysisPopup);
    window.addEventListener('resize', positionAnalysisPopup);
    leafletMapRef.current = map;
    map.createPane('windResource');
    map.getPane('windResource')!.style.zIndex = '240';
    map.createPane('solarAfrica');
    map.getPane('solarAfrica')!.style.zIndex = '245';
    map.createPane('solarResource');
    map.getPane('solarResource')!.style.zIndex = '250';
    map.createPane('regionalBoundaries');
    map.getPane('regionalBoundaries')!.style.zIndex = '360';
    map.createPane('gridRoutes');
    map.getPane('gridRoutes')!.style.zIndex = '420';
    map.createPane('gridAssets');
    map.getPane('gridAssets')!.style.zIndex = '460';
    map.createPane('liveWind');
    map.getPane('liveWind')!.style.zIndex = '500';
    map.createPane('windSites');
    map.getPane('windSites')!.style.zIndex = '520';

    L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
      attribution: '© OpenStreetMap contributors',
      maxZoom: 19,
    }).addTo(map);

    const windResource = L.tileLayer.wms(IRENA_WMS, {
      layers: IRENA_LAYER,
      styles: 'ku_wind_speed',
      format: 'image/png',
      transparent: true,
      version: '1.1.1',
      opacity: opacity / 100,
      pane: 'windResource',
      attribution: 'IRENA Global Atlas · Vortex wind resource',
    }).addTo(map);
    windLayerRef.current = windResource;
    const solarRadiance = L.imageOverlay(
      '/gis/zimbabwe-solar-irradiance-seamless-v2.png',
      SOLAR_IRRADIANCE_IMAGE_BOUNDS,
      { pane: 'solarResource', opacity: .78, interactive: false, alt: 'Seamless Zimbabwe solar irradiance GHI map' },
    );
    const liveSolarAfricaLayers = L.layerGroup();
    const solarLayers = L.layerGroup([liveSolarAfricaLayers, solarRadiance]);
    mapLayersRef.current = { annualWind: windResource, solarRadiance: solarLayers };
    L.control.scale({ imperial: false, position: 'bottomright' }).addTo(map);
    focusZimbabwe(map);
    requestAnimationFrame(() => map.invalidateSize());

    const json = <T,>(url: string): Promise<T> => url.startsWith('/api/')
      ? getApiData<T>(url.slice(4), token)
      : getJsonResource<T>(url);

    const loadLiveSolarAfrica = async () => {
      try {
        const payload = await json<LiveSolarAfricaResponse>('/api/environment/solar-live-africa');
        if (disposed) return;
        const liveOverlay = L.imageOverlay(
          liveSolarRaster(payload),
          [[payload.grid.south, payload.grid.west], [payload.grid.north, payload.grid.east]],
          { pane: 'solarAfrica', opacity: .76, interactive: false, alt: 'Live Africa solar irradiance overlay' },
        );
        liveSolarAfricaLayers.clearLayers();
        liveSolarAfricaLayers.addLayer(liveOverlay);
        const valid = payload.metadata.valid_time ? `${payload.metadata.valid_time} UTC` : 'latest model hour';
        setLiveSolarStatus({
          state: payload.metadata.stale ? 'stale' : 'live',
          label: `${payload.metadata.provider} · ${valid}${payload.metadata.stale ? ' · cached' : ''}`,
        });
      } catch {
        if (!disposed) setLiveSolarStatus({ state: 'error', label: 'Live Africa irradiance temporarily unavailable' });
      }
    };
    void loadLiveSolarAfrica();
    const liveSolarRefreshTimer = window.setInterval(() => {
      if (!document.hidden) void loadLiveSolarAfrica();
    }, 20 * 60_000);

    const featureCollection = (features: any[]): any => ({ type: 'FeatureCollection', features });
    const pointFeatures = (features: any[]) => featureCollection(features.map(feature => ({
      type: 'Feature',
      geometry: { type: 'Point', coordinates: [Number(feature.properties.measure_lon), Number(feature.properties.measure_lat)] },
      properties: feature.properties,
    })).filter(feature => Number.isFinite(feature.geometry.coordinates[0]) && Number.isFinite(feature.geometry.coordinates[1])));

    const assetPopup = (properties: any) => {
      const kind = String(properties.asset_type || 'grid asset').replace('_', ' ');
      const voltage = properties.voltage_kv ? `${Number(properties.voltage_kv)} kV` : 'Not listed';
      const capacity = properties.capacity_kva
        ? `${Number(properties.capacity_kva).toLocaleString()} kVA`
        : properties.capacity ? `${Number(properties.capacity).toLocaleString()} kVA` : 'Not listed';
      const spans = Number(properties.segment_count || 0);
      return `<div class="environment-popup"><small>ZESA ${safeText(kind).toUpperCase()}</small><strong>${safeText(properties.label)}</strong><span>Voltage <b>${safeText(voltage)}</b></span>${spans ? `<span>Mapped spans <b>${spans.toLocaleString()}</b></span>` : ''}<span>Capacity <b>${safeText(capacity)}</b></span><span>Status <b>${safeText(properties.status || 'Not listed')}</b></span></div>`;
    };

    const initialise = async () => {
      try {
        const [regions, turbines, liveResponse] = await Promise.all([
          json('/gis/zetdc-regions.geojson'),
          json('/api/turbines'),
          json('/api/live-wind').catch(() => null),
        ]) as [any, Turbine[], LiveWindResponse | null];
        if (disposed || !mapElementRef.current) return;

        const liveStations = liveResponse?.stations || [];
        let stations: any[] = [];
        let substations: any[] = [];
        let transformers: any[] = [];
        let overheadRoutes: any[] = [];
        let cableRoutes: any[] = [];

        setSummary({
          mastPoints: turbines.length,
          livePoints: liveStations.length,
          stations: 0,
          transformers: 0,
          routes: 0,
        });

        const regionLayer = L.geoJSON(regions, {
          pane: 'regionalBoundaries',
          style: { color: '#f7fbff', weight: 2, opacity: .95, fillColor: '#ffffff', fillOpacity: .025 },
          onEachFeature: (feature, layer) => layer.bindTooltip(String(feature.properties?.province || 'ZETDC region'), { sticky: true }),
        }).addTo(map);

        const overheadLayer = L.geoJSON(featureCollection(overheadRoutes), {
          pane: 'gridRoutes',
          style: feature => {
            const voltage = Number(feature?.properties?.voltage_kv || 0);
            if (voltage === 11) return {color: '#ffd43b', weight: 1.05, opacity: .74};
            if (voltage === 33) return {color: '#ff7b39', weight: 1.65, opacity: .86};
            return {color: voltage >= 330 ? '#ef3340' : '#1f7a4d', weight: voltage >= 330 ? 3.4 : 2.5, opacity: .94};
          },
          onEachFeature: (feature, layer) => {
            layer.bindPopup(assetPopup(feature.properties));
            layer.on('click', () => setSelection({
              label: 'ZESA OVERHEAD LINE',
              title: feature.properties?.label || 'Transmission route',
              note: 'Grid infrastructure route from the ZESA spatial register.',
              rows: [['Voltage', feature.properties?.voltage_kv ? `${feature.properties.voltage_kv} kV` : 'Not listed'], ['Mapped spans', feature.properties?.segment_count ? Number(feature.properties.segment_count).toLocaleString() : '1'], ['Status', feature.properties?.status || 'Not listed']],
            }));
          },
        }).addTo(map);

        const cableLayer = L.geoJSON(featureCollection(cableRoutes), {
          pane: 'gridRoutes',
          style: { color: '#d457ff', weight: 3, opacity: .9, dashArray: '7 5' },
          onEachFeature: (feature, layer) => {
            layer.bindPopup(assetPopup(feature.properties));
            layer.on('click', () => setSelection({
              label: 'ZESA UNDERGROUND CABLE',
              title: feature.properties?.label || 'Cable route',
              note: 'Underground infrastructure route from the ZESA spatial register.',
              rows: [['Voltage', feature.properties?.voltage_kv ? `${feature.properties.voltage_kv} kV` : 'Not listed'], ['Status', feature.properties?.status || 'Not listed']],
            }));
          },
        }).addTo(map);

        const makeAssetLayer = (features: any[], type: 'station' | 'transformer') => L.geoJSON(pointFeatures(features), {
          pane: 'gridAssets',
          pointToLayer: (feature, latlng) => {
            const voltage = Number(feature.properties?.voltage_kv || 0);
            return L.circleMarker(latlng, {
              pane: 'gridAssets',
              radius: type === 'station' ? Math.min(8, 4.5 + voltage / 110) : Math.min(6.5, 3.5 + voltage / 180),
              color: '#ffffff',
              weight: 1.6,
              fillColor: type === 'station' ? '#ed3f53' : '#8758ff',
              fillOpacity: .98,
            });
          },
          onEachFeature: (feature, layer) => {
            const properties = feature.properties || {};
            layer.bindPopup(assetPopup(properties));
            layer.bindTooltip(properties.label || type, { direction: 'top' });
            layer.on('click', () => setSelection({
              label: `ZESA ${type.toUpperCase()}`,
              title: properties.label || type,
              note: 'Infrastructure asset from the ZESA spatial register.',
              rows: [
                ['Voltage', properties.voltage_kv ? `${Number(properties.voltage_kv)} kV` : 'Not listed'],
                ['Capacity', properties.capacity_kva ? `${Number(properties.capacity_kva).toLocaleString()} kVA` : properties.capacity ? `${Number(properties.capacity).toLocaleString()} kVA` : 'Not listed'],
                ['Status', properties.status || 'Not listed'],
              ],
            }));
          },
        });

        const stationLayer = makeAssetLayer(stations, 'station').addTo(map);
        const transformerLayer = makeAssetLayer(transformers, 'transformer').addTo(map);

        const liveWindLayer = L.layerGroup(liveStations.map(station => {
          const windSpeed = Number(station.latest_wind_speed || 0);
          const marker = L.circleMarker([station.lat, station.lon], {
            pane: 'liveWind',
            radius: 15,
            color: '#ffffff',
            weight: 2.5,
            fillColor: windColor(windSpeed),
            fillOpacity: .88,
            bubblingMouseEvents: false,
          });
          const updateTooltip = () => marker.setTooltipContent(`Live · ${station.name} · ${formatWind(windSpeed)}`);
          marker.bindTooltip(`Live · ${station.name} · ${formatWind(windSpeed)}`, { direction: 'top' });
          windTooltipUpdaters.push(updateTooltip);
          marker.on('click', () => inspectPoint(marker.getLatLng()));
          return marker;
        })).addTo(map);

        const mastWindLayer = L.layerGroup(turbines.map(turbine => {
          const icon = L.divIcon({
            className: 'environment-turbine-icon',
            html: '<span><img src="/turbine-marker.svg" alt=""/></span>',
            iconSize: [34, 52],
            iconAnchor: [17, 45],
          });
          const wind = Number(turbine.latest_wind_speed || 0);
          const marker = L.marker([turbine.lat, turbine.lon], { icon, pane: 'windSites', title: turbine.name });
          const updateTooltip = () => marker.setTooltipContent(`Wind Masts · ${turbine.name} · ${formatWind(wind)}`);
          marker.bindTooltip(`Wind Masts · ${turbine.name} · ${formatWind(wind)}`, { direction: 'top' });
          windTooltipUpdaters.push(updateTooltip);
          marker.on('click', () => inspectPoint(marker.getLatLng()));
          return marker;
        })).addTo(map);

        mapLayersRef.current = {
          annualWind: windResource,
          solarRadiance: solarLayers,
          liveWind: liveWindLayer,
          mastWind: mastWindLayer,
          regions: regionLayer,
          overhead: overheadLayer,
          cables: cableLayer,
          stations: stationLayer,
          transformers: transformerLayer,
        };

        const nearest = <T,>(items: T[], lat: (item: T) => number, lon: (item: T) => number, point: L.LatLng): { item: T; distance: number } | null => {
          let result: { item: T; distance: number } | null = null;
          for (const item of items) {
            const distance = map!.distance(point, L.latLng(lat(item), lon(item)));
            if (!result || distance < result.distance) result = { item, distance };
          }
          return result;
        };

        const nearestRoute = (features: any[], point: L.LatLng) => {
          let result: { item: any; distance: number; latitude: number; longitude: number } | null = null;
          for (const feature of features) {
            const route = routeDistance(point, feature);
            if (!result || route.distance < result.distance) result = { item: feature, ...route };
          }
          return result;
        };

        const inspectSolarPoint = async (point: L.LatLng) => {
          const inspectionId = ++inspectionSequence;
          const coordinateKey = `${point.lat.toFixed(4)},${point.lng.toFixed(4)}`;
          queryMarkerRef.current?.remove();
          queryMarkerRef.current = L.circleMarker(point, {
            pane: 'windSites', radius: 9, color: '#ffffff', weight: 3, fillColor: '#f59e0b', fillOpacity: .96,
          }).addTo(map).bindTooltip('Selected solar resource point', { permanent: false, direction: 'top' });

          showAnalysisPopup(point, solarAnalysisPopup(coordinateKey, point, null));
          setSelection({
            label: 'POINT SOLAR ANALYSIS',
            title: coordinateKey,
            note: 'Retrieving live Africa irradiance, location and Zimbabwe resource detail…',
            rows: [['Coordinates', `${point.lat.toFixed(5)}, ${point.lng.toFixed(5)}`]],
            latitude: point.lat,
            longitude: point.lng,
          });

          const [solarResult, liveResult, locationResult] = await Promise.allSettled([
            json<SolarResourceResponse>(`/api/environment/solar-resource?lat=${point.lat.toFixed(5)}&lon=${point.lng.toFixed(5)}`),
            json<LiveSolarPointResponse>(`/api/environment/solar-live?lat=${point.lat.toFixed(5)}&lon=${point.lng.toFixed(5)}`),
            json<OsmLocation>(`/api/environment/location?lat=${point.lat.toFixed(5)}&lon=${point.lng.toFixed(5)}`),
          ]);
          if (disposed || inspectionId !== inspectionSequence) return;

          const resource = solarResult.status === 'fulfilled' ? solarResult.value : null;
          const live = liveResult.status === 'fulfilled' ? liveResult.value : null;
          const location = locationResult.status === 'fulfilled' ? locationResult.value : null;
          const locationTitle = location?.name || (resource?.district ? `${resource.district} District` : coordinateKey);
          if (analysisPoint?.equals(point)) showAnalysisPopup(point, solarAnalysisPopup(locationTitle, point, resource, false));

          const liveRows: Array<[string, string]> = live ? [
            ['Live GHI', live.ghi_w_m2 == null ? 'Not available' : `${live.ghi_w_m2.toFixed(0)} W/m²`],
            ['Live DNI', live.dni_w_m2 == null ? 'Not available' : `${live.dni_w_m2.toFixed(0)} W/m²`],
            ['Live DHI', live.dhi_w_m2 == null ? 'Not available' : `${live.dhi_w_m2.toFixed(0)} W/m²`],
            ['Live solar state', live.is_day ? 'Daylight' : 'Night'],
            ['Live observation', live.observed_at ? `${live.observed_at} UTC` : live.period],
          ] : [['Live Africa irradiance', 'Temporarily unavailable']];
          const atlasRows: Array<[string, string]> = resource ? [
            ['Atlas GHI', `${resource.ghi_kwh_m2_day.toFixed(3)} kWh/m²/day`],
            ['Atlas DNI', `${resource.dni_kwh_m2_day.toFixed(3)} kWh/m²/day`],
            ['PVOUT', `${resource.pvout_kwh_kwp_day.toFixed(3)} kWh/kWp/day`],
            ['ZESA region', resource.region || 'Not available'],
            ['ZESA district', resource.district || 'Not available'],
            ['Atlas dataset', `${resource.source} · ${resource.period}`],
          ] : [];

          setSelection({
            label: 'POINT SOLAR ANALYSIS',
            title: locationTitle,
            note: live
              ? resource
                ? 'Current Africa irradiance from Open-Meteo with detailed long-term Zimbabwe solar resource context.'
                : 'Current Africa irradiance from Open-Meteo. Long-term Zimbabwe detail is available inside Zimbabwe.'
              : 'Solar irradiance is temporarily unavailable at this location.',
            rows: [
              ['Location name', locationTitle],
              ['Coordinates', `${point.lat.toFixed(5)}, ${point.lng.toFixed(5)}`],
              ...liveRows,
              ...atlasRows,
            ],
            latitude: point.lat,
            longitude: point.lng,
          });
        };

        inspectPoint = async point => {
          if (solarVisibleRef.current) {
            await inspectSolarPoint(point);
            return;
          }
          const inspectionId = ++inspectionSequence;
          await gridLoadPromise?.catch(() => undefined);
          if (disposed || inspectionId !== inspectionSequence) return;
          const nearestTurbine = nearest(turbines, item => item.lat, item => item.lon, point);
          const nearestSubstation = nearest(substations.length ? substations : stations, item => Number((item as any).properties.measure_lat), item => Number((item as any).properties.measure_lon), point);
          const nearestTransformer = nearest(transformers, item => Number((item as any).properties.measure_lat), item => Number((item as any).properties.measure_lon), point);
          const nearestOverhead = nearestRoute(overheadRoutes, point);
          const nearestCable = nearestRoute(cableRoutes, point);
          const coordinateKey = `${point.lat.toFixed(4)},${point.lng.toFixed(4)}`;

          queryMarkerRef.current?.remove();
          queryMarkerRef.current = L.circleMarker(point, {
            pane: 'windSites', radius: 9, color: '#ffffff', weight: 3, fillColor: '#00d5ff', fillOpacity: .92,
          }).addTo(map!).bindTooltip('Selected resource point', { permanent: false, direction: 'top' });

          const popupGridContext: PopupGridContext = {
            nearestSubstation: nearestSubstation ? { name: nearestSubstation.item.properties.label, distance: nearestSubstation.distance } : null,
            nearestTransformer: nearestTransformer ? { name: nearestTransformer.item.properties.label, distance: nearestTransformer.distance } : null,
          };
          showAnalysisPopup(point, windAnalysisPopup(coordinateKey, point, null, popupGridContext));

          const nearby: NearbyAsset[] = [
            nearestTurbine && { kind: 'Wind point', name: nearestTurbine.item.name, distance: nearestTurbine.distance, latitude: nearestTurbine.item.lat, longitude: nearestTurbine.item.lon },
            nearestSubstation && { kind: 'Substation', name: nearestSubstation.item.properties.label, distance: nearestSubstation.distance, latitude: Number(nearestSubstation.item.properties.measure_lat), longitude: Number(nearestSubstation.item.properties.measure_lon) },
            nearestTransformer && { kind: 'Transformer', name: nearestTransformer.item.properties.label, distance: nearestTransformer.distance, latitude: Number(nearestTransformer.item.properties.measure_lat), longitude: Number(nearestTransformer.item.properties.measure_lon) },
            nearestOverhead && { kind: 'Overhead line', name: nearestOverhead.item.properties.label || 'Overhead route', distance: nearestOverhead.distance, latitude: nearestOverhead.latitude, longitude: nearestOverhead.longitude },
            nearestCable && { kind: 'Underground cable', name: nearestCable.item.properties.label || 'Cable route', distance: nearestCable.distance, latitude: nearestCable.latitude, longitude: nearestCable.longitude },
          ].filter((item): item is NearbyAsset => Boolean(item));

          const infrastructureRows: Array<[string, string]> = [
            ['Coordinates', `${point.lat.toFixed(5)}, ${point.lng.toFixed(5)}`],
            ['Nearest wind point', nearestTurbine ? `${nearestTurbine.item.name} · ${distanceLabel(nearestTurbine.distance)}` : 'Not available'],
            ['Nearest substation', nearestSubstation ? `${nearestSubstation.item.properties.label} · ${distanceLabel(nearestSubstation.distance)}` : 'Not available'],
            ['Nearest transformer', nearestTransformer ? `${nearestTransformer.item.properties.label} · ${distanceLabel(nearestTransformer.distance)}` : 'Not available'],
            ['Nearest overhead line', nearestOverhead ? `${nearestOverhead.item.properties.label || 'Overhead route'} · ${distanceLabel(nearestOverhead.distance)}` : 'Not available'],
            ['Nearest cable', nearestCable ? `${nearestCable.item.properties.label || 'Cable route'} · ${distanceLabel(nearestCable.distance)}` : 'Not available'],
          ];
          setSelection({
            label: 'POINT WIND ANALYSIS',
            title: coordinateKey,
            note: 'Retrieving the seven-day live point forecast and source history…',
            rows: infrastructureRows,
            latitude: point.lat,
            longitude: point.lng,
            nearby,
          });
          const [resourceResult, locationResult, windResult] = await Promise.allSettled([
            json<{wind_speed_ms?: number}>(`/api/environment/wind-resource?lat=${point.lat.toFixed(5)}&lon=${point.lng.toFixed(5)}`),
            json(`/api/environment/location?lat=${point.lat.toFixed(5)}&lon=${point.lng.toFixed(5)}`),
            json(`/api/environment/wind-summary?lat=${point.lat.toFixed(5)}&lon=${point.lng.toFixed(5)}`),
          ]);
          if (disposed || inspectionId !== inspectionSequence) return;

          const resource = resourceResult.status === 'fulfilled' ? resourceResult.value : null;
          const location = locationResult.status === 'fulfilled' ? locationResult.value as OsmLocation : null;
          const windSummary = windResult.status === 'fulfilled' ? windResult.value as EnvironmentWindSummary : null;
          const windSpeed = Number(resource?.wind_speed_ms);
          const locationTitle = location?.name || coordinateKey;
          if (analysisPoint?.equals(point)) {
            showAnalysisPopup(point, windAnalysisPopup(locationTitle, point, windSummary, popupGridContext, false));
          }
          const locationRows: Array<[string, string]> = location ? [
            ['OpenStreetMap location', location.name || 'Unnamed mapped feature'],
            ['Detailed OSM address', location.display_name || location.name || 'Not available'],
          ] : [['OpenStreetMap location', 'Not available']];
          const windRows: Array<[string, string]> = windSummary ? [
            ['Live · previous 7 days', windWindowLabel(windSummary.observed.live)],
            ['Wind Masts · latest 7 days', windWindowLabel(windSummary.observed.mast)],
            ['Live Open-Meteo · next 7 days', windWindowLabel(windSummary.forecast.live)],
            ['Forecast source', windSummary.method.live_available ? '100% live Open-Meteo · no Wind Mast input' : 'Live forecast unavailable · no mast substitution'],
          ] : [['Seven-day wind analysis', 'Temporarily unavailable']];
          const note = windSummary
            ? `Seven-day live forecast for this location from Open-Meteo. ${windSummary.closest_wind_point.name} is shown only as historical observation context.${resource ? ' IRENA annual screening is included below.' : ''}`
            : `The seven-day wind comparison could not be retrieved.${resource ? ' IRENA annual screening remains available.' : ''}`;
          setSelection({
            label: 'POINT WIND ANALYSIS',
            title: locationTitle,
            note,
            rows: [
              ...windRows,
              ...(windSummary ? [
                ['ZESA region', windSummary.point.region || 'Not available'],
                ['ZESA district', windSummary.point.district || 'Not available'],
              ] as Array<[string, string]> : []),
              ...(Number.isFinite(windSpeed) ? [
                ['Wind resource', formatWind(windSpeed)],
                ['Screening band', resourceBand(windSpeed)],
              ] as Array<[string, string]> : []),
              ...locationRows,
              ...infrastructureRows,
            ],
            latitude: point.lat,
            longitude: point.lng,
            nearby,
          });
        };

        map.on('click', event => inspectPoint(event.latlng));

        setStatus(liveStations.length ? 'Annual, live and mast layers loaded · adding grid progressively' : 'Annual and mast layers loaded · adding grid progressively');
        gridLoadPromise = json<{features?: any[]}>('/gis/zesa-grid-infrastructure.geojson').then(grid => {
          if (disposed) return;
          const gridFeatures: any[] = grid.features || [];
          stations = gridFeatures.filter(feature => feature.properties?.asset_type === 'station');
          substations = stations.filter(feature => String(feature.properties?.station_type || '').toUpperCase() === 'SUBSTATION');
          transformers = gridFeatures.filter(feature => feature.properties?.asset_type === 'transformer');
          overheadRoutes = gridFeatures.filter(feature => feature.properties?.asset_type === 'overhead');
          cableRoutes = gridFeatures.filter(feature => feature.properties?.asset_type === 'cable');
          setSummary({
            mastPoints: turbines.length,
            livePoints: liveStations.length,
            stations: stations.length,
            transformers: transformers.length,
            routes: [...overheadRoutes, ...cableRoutes].reduce((total, feature) => total + Number(feature.properties?.segment_count || 1), 0),
          });
          const renderTasks: Array<() => void> = [
            ...overheadRoutes.map(feature => () => overheadLayer.addData(feature)),
            ...cableRoutes.map(feature => () => cableLayer.addData(feature)),
            ...pointFeatures(stations).features.map((feature: any) => () => stationLayer.addData(feature)),
            ...pointFeatures(transformers).features.map((feature: any) => () => transformerLayer.addData(feature)),
          ];
          const renderBatch = () => {
            if (disposed) return;
            for (let index = 0; index < 12 && renderTasks.length; index += 1) renderTasks.shift()!();
            if (renderTasks.length) window.requestAnimationFrame(renderBatch);
            else setStatus(liveStations.length ? 'Annual, live, mast and grid layers loaded' : 'Annual, mast and grid layers loaded · live wind unavailable');
          };
          window.requestAnimationFrame(renderBatch);
        }).catch(() => {
          if (!disposed) setStatus(liveStations.length ? 'Annual, live and mast layers loaded · grid unavailable' : 'Annual and mast layers loaded · grid and live wind unavailable');
        });
        requestAnimationFrame(() => map?.invalidateSize());
      } catch (error) {
        if (disposed) return;
        setStatus('Wind Map layers could not be loaded');
        setSelection({ label: 'MAP STATUS', title: 'Layer loading failed', note: error instanceof Error ? error.message : 'The Wind Map is unavailable.', rows: [] });
      }
    };

    initialise();
    return () => {
      disposed = true;
      window.clearInterval(liveSolarRefreshTimer);
      stopWindMeasureUpdates();
      window.removeEventListener('resize', positionAnalysisPopup);
      closeAnalysisPopup();
      windLayerRef.current = null;
      mapLayersRef.current = {};
      queryMarkerRef.current = null;
      solarVisibleRef.current = false;
      leafletMapRef.current = null;
      map.remove();
    };
  }, [token, scopeRevision]);

  const changeOpacity = (value: number) => {
    setOpacity(value);
    windLayerRef.current?.setOpacity(value / 100);
  };

  const setLayer = (key: LayerKey, visible: boolean) => {
    if (key === 'solarRadiance') solarVisibleRef.current = visible;
    const map = leafletMapRef.current;
    const layer = mapLayersRef.current[key];
    if (map && layer) {
      if (visible && !map.hasLayer(layer)) layer.addTo(map);
      if (!visible && map.hasLayer(layer)) layer.removeFrom(map);
    }
    setLayerVisibility(current => ({ ...current, [key]: visible }));
  };

  const setAllLayers = (visible: boolean) => {
    solarVisibleRef.current = visible;
    layerLabels.forEach(item => {
      const map = leafletMapRef.current;
      const layer = mapLayersRef.current[item.key];
      if (!map || !layer) return;
      if (visible && !map.hasLayer(layer)) layer.addTo(map);
      if (!visible && map.hasLayer(layer)) layer.removeFrom(map);
    });
    setLayerVisibility(Object.fromEntries(layerLabels.map(item => [item.key, visible])) as Record<LayerKey, boolean>);
  };

  const copySelection = async () => {
    const text = [selection.title, selection.note, ...selection.rows.map(([label, value]) => `${label}: ${value}`)].join('\n');
    try {
      await navigator.clipboard.writeText(text);
      setCopyStatus('Copied');
    } catch {
      setCopyStatus('Copy unavailable');
    }
    window.setTimeout(() => setCopyStatus(''), 1800);
  };

  const zoomTo = (latitude: number, longitude: number, zoom = 11) => {
    leafletMapRef.current?.flyTo([latitude, longitude], zoom, { duration: .7 });
  };

  return <main className="content environment-host">
    <div className="environment-heading">
      <div><p className="eyebrow">WIND, SOLAR &amp; GRID INTELLIGENCE</p><h1>Zimbabwe Wind Map</h1><p>Wind remains the default view. Solar adds live irradiance across Africa with detailed GHI, DNI and PVOUT context over Zimbabwe.</p></div>
      <div className="environment-source-links"><a href="https://globalatlas.irena.org/" target="_blank" rel="noreferrer">IRENA Wind Atlas ↗</a><a href="https://globalsolaratlas.info/download/zimbabwe" target="_blank" rel="noreferrer">Global Solar Atlas ↗</a></div>
    </div>

    <section className="environment-kpis" aria-label="Wind Map layer totals">
      <article><small>Wind Masts</small><strong>{summary.mastPoints.toLocaleString()}</strong><span>Latest logger observations</span></article>
      <article><small>Live wind points</small><strong>{summary.livePoints.toLocaleString()}</strong><span>Current hourly conditions</span></article>
      <article><small>Substations &amp; stations</small><strong>{summary.stations.toLocaleString()}</strong><span>ZESA spatial register</span></article>
      <article><small>Transformers</small><strong>{summary.transformers.toLocaleString()}</strong><span>Mapped grid assets</span></article>
      <article><small>Power routes</small><strong>{summary.routes.toLocaleString()}</strong><span>Overhead and underground</span></article>
    </section>

    <section className="environment-workspace">
      <div className="environment-map-panel">
        <header>
          <div><p className="eyebrow">INTERACTIVE REGIONAL VIEW</p><h2>Africa-wide wind and live solar irradiance with Zimbabwe grid context</h2></div>
          <div className="environment-map-actions">
            <button type="button" onClick={() => leafletMapRef.current && focusZimbabwe(leafletMapRef.current)}>Reset Zimbabwe view</button>
          </div>
        </header>
        <div className="environment-map-wrap">
          <div ref={mapElementRef} className="environment-map" aria-label="Interactive Zimbabwe wind resource and ZESA infrastructure map"/>
          {layerVisibility.solarRadiance && <section className="environment-solar-map-key" aria-label="Solar irradiance map key">
            <header><span>Current solar irradiance</span><b>W/m²</b></header>
            <p>GHI is sunlight reaching a horizontal surface. Yellow is lower; red is higher.</p>
            <div className="environment-solar-key-gradient" aria-hidden="true"/>
            <div className="environment-solar-key-labels"><span>0<br/><small>Low</small></span><span>250</span><span>500</span><span>750</span><span>1,000<br/><small>High</small></span></div>
          </section>}
          <span className="environment-map-status"><i/>{status}</span>
        </div>
      </div>

      <aside className="environment-inspector">
        <section className="environment-filters" aria-label="Wind and solar map filters">
          <div className="environment-filter-heading"><div><p className="eyebrow">MAP FILTERS</p><h2>Visible layers</h2></div><div><button type="button" onClick={() => setAllLayers(true)}>All</button><button type="button" onClick={() => setAllLayers(false)}>None</button></div></div>
          <label className="environment-opacity"><span>Annual wind opacity</span><input type="range" min="20" max="90" value={opacity} onChange={event => changeOpacity(Number(event.target.value))}/><b>{opacity}%</b></label>
          <div className="environment-layer-list">{layerLabels.map(item => <label key={item.key}><input type="checkbox" checked={layerVisibility[item.key]} onChange={event => setLayer(item.key, event.target.checked)}/><i className={`symbol ${item.className}`}/><span>{item.label}</span></label>)}</div>
        </section>

        {layerVisibility.solarRadiance && <section className="environment-solar-map-preview" aria-label="Zimbabwe solar irradiance map">
          <img src="/gis/zimbabwe-solar-irradiance-seamless-v2.png" alt="Zimbabwe solar irradiance map without borders, labels or legend"/>
          <div className={`environment-live-solar-status ${liveSolarStatus.state}`}><i/><span><b>Live Africa GHI overlay</b><small>{liveSolarStatus.label}</small></span></div>
          <div className="environment-live-solar-scale" aria-label="Live solar irradiance scale from zero to one thousand watts per square metre"><i/><span><b>0</b><b>250</b><b>500</b><b>750</b><b>1,000 W/m²</b></span></div>
        </section>}

        <section className="environment-inspection-result">
        <p className="eyebrow">{selection.label}</p>
        <h2>{selection.title}</h2>
        <p>{selection.note}</p>
        {selection.latitude != null && selection.longitude != null && <div className="environment-query-actions"><button type="button" onClick={() => zoomTo(selection.latitude!, selection.longitude!, 12)}>Zoom to point</button><button type="button" onClick={copySelection}>{copyStatus || 'Copy analysis'}</button></div>}
        <div className="environment-selection-rows">{selection.rows.map(([label, value]) => <span key={label}><small>{label}</small><b>{value}</b></span>)}</div>
        {selection.nearby && selection.nearby.length > 0 && <div className="environment-nearby"><h3>Zoom to nearest infrastructure</h3>{selection.nearby.map(asset => <button type="button" key={asset.kind} onClick={() => zoomTo(asset.latitude, asset.longitude)}><span><small>{asset.kind}</small><b>{asset.name}</b></span><em>{distanceLabel(asset.distance)} ↗</em></button>)}</div>}
        </section>

        <div className="environment-legend">
          <h3>Annual mean wind speed</h3>
          <p>IRENA Global Atlas · 100 m above ground</p>
          <div className="wind-gradient" aria-hidden="true"/>
          <div className="wind-gradient-labels"><span>{convertWind(0).toLocaleString('en-US', {maximumFractionDigits: 2})}</span><span>{convertWind(3.75).toLocaleString('en-US', {maximumFractionDigits: 2})}</span><span>{convertWind(7.5).toLocaleString('en-US', {maximumFractionDigits: 2})}</span><span>{convertWind(11.25).toLocaleString('en-US', {maximumFractionDigits: 2})}</span><span>{convertWind(15).toLocaleString('en-US', {maximumFractionDigits: 2})} {getWindUnit()}</span></div>
          <h3 className="live-wind-legend-title">Live wind speed</h3>
          <p>Open-Meteo hourly conditions · 10 m above ground</p>
          <div className="live-wind-bands"><span><i className="low"/>{convertWind(0).toLocaleString('en-US', {maximumFractionDigits: 2})}–{convertWind(4).toLocaleString('en-US', {maximumFractionDigits: 2})}</span><span><i className="moderate"/>{convertWind(4).toLocaleString('en-US', {maximumFractionDigits: 2})}–{convertWind(6).toLocaleString('en-US', {maximumFractionDigits: 2})}</span><span><i className="good"/>{convertWind(6).toLocaleString('en-US', {maximumFractionDigits: 2})}–{convertWind(7.5).toLocaleString('en-US', {maximumFractionDigits: 2})}</span><span><i className="strong"/>{convertWind(7.5).toLocaleString('en-US', {maximumFractionDigits: 2})}+ {getWindUnit()}</span></div>
        </div>

        <div className="environment-symbols">
          <h3>Map symbols</h3>
          <span><i className="symbol solar"/>Live Africa GHI + Zimbabwe detail</span>
          <span><i className="symbol live-wind"/>Live wind conditions (colour = speed)</span>
          <span><i className="symbol turbine"/>Wind Masts</span>
          <span><i className="symbol station"/>Substation / station</span>
          <span><i className="symbol transformer"/>Transformer</span>
          <span><i className="symbol overhead overhead-11"/>11 kV overhead lines</span>
          <span><i className="symbol overhead overhead-33"/>33 kV overhead lines</span>
          <span><i className="symbol overhead overhead-high"/>88–330 kV overhead lines</span>
          <span><i className="symbol cable"/>Underground cable</span>
        </div>
      </aside>
    </section>

    <div ref={analysisPopupRef} className="environment-analysis-overlay" role="dialog" aria-live="polite" aria-label="Selected point map analysis" hidden/>

    <p className="environment-source-note"><b>Sources:</b> wind uses Open-Meteo, measured Wind Masts and the IRENA/Vortex annual average at 100 m. Solar combines Open-Meteo current shortwave radiation across Africa with the supplied Zimbabwe irradiance detail map and Global Solar Atlas long-term point values. Turn solar off to return point clicks to the default wind analysis.</p>
  </main>;
}
