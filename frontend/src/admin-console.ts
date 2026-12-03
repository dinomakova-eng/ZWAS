import './admin-console.css';
import './admin-drilldown.css';
import {getApiData, invalidateApiData} from './data-client';
import {navigateApp} from './navigation';
import {DAY_PERIODS, getDayPeriod, getDayPeriodName, setDayPeriod, subscribeDayPeriod, type DayPeriod} from './day-night';
import {WIND_MEASURES, formatWind, formatWindRange, getWindMeasure, getWindMeasureName, setWindMeasure, subscribeWindMeasure, type WindMeasure} from './wind-measure';

const API = '/api';
const ADMIN_DATA_CACHE_MS = 60_000;
const fmt = (value: number, digits = 2) => new Intl.NumberFormat('en-US', {maximumFractionDigits: digits}).format(value);
const safe = (value: unknown) => String(value ?? '').replace(/[&<>"']/g, character => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[character]!));
const localInputTime = () => new Date(Date.now() - new Date().getTimezoneOffset() * 60_000).toISOString().slice(0, 16);
const applicationServerKey = (value: string) => {
  const padded = `${value}${'='.repeat((4 - value.length % 4) % 4)}`.replace(/-/g, '+').replace(/_/g, '/');
  return Uint8Array.from(atob(padded), character => character.charCodeAt(0));
};

type AdminUser = {ec_number: string; name: string; email: string; phone: string; department: string; position: string; company: string; role: 'admin' | 'user'; status: string; last_login: string; mfa_enabled: boolean; auth_source: 'local' | 'sdi'; external_username: string};
type Point = {id: number; name: string; source_folder: string; source_id: string; province: string; region: string; district: string; locality: string; status: string; reading_count: number; source_file_count: number; first_reading_at: string; last_reading_at: string; average_wind_speed: number; latest_temperature: number; shared_logger_folders: string[]};
type AlertRecipient = {id: string; name: string; email: string; phone: string; email_enabled: boolean; sms_enabled: boolean; active: boolean; created_at: string; updated_at: string};
type AlertWorkgroup = {id: string; name: string; recipient_ids: string[]; created_at: string; updated_at: string};
type PushDevice = {id: string; name: string; service: string; active: boolean; created_at: string; updated_at: string};
type Delivery = {id: string; recipient_name: string; channel: 'email' | 'push' | 'sms'; destination: string; status: string; created_at: string; error: string; asset_name?: string; reason?: string; outage_at?: string};
type AlertStatus = {email: {provider: string; configured: boolean}; push: {provider: string; configured: boolean; public_key: string; subscribers: number; encryption: string}; sms: {provider: string; configured: boolean; gateway: string; device_selected: boolean}; timezone: string; live_send_enabled: boolean; transport: {direction: string; minimum_tls: string; certificate_validation: boolean; inbound_callback: boolean}};
type AlertResult = {event_id: string; mode: 'simulation' | 'live'; display_time: string; subject: string; email_preview: string; push_preview: string; sms_preview: string; deliveries: Delivery[]; summary: {total: number; simulated: number; sent: number; failed: number}};

const modules = [
  ['dashboard', 'Dashboard', '◫'], ['points', 'Wind points', '◉'], ['data', 'Source data', '▥'],
  ['forecast', 'Forecast model', '✦'], ['alerts', 'Outage alerts', '◒'], ['users', 'Users', '♙'],
  ['wind_measure', 'Wind Measure', '≋'],
  ['day_night', 'Day/Night', '◐'],
] as const;
const ADMIN_MODULE_KEY = 'zetdc-admin-module';
const adminModuleIds = new Set(modules.map(([id]) => id));

const status = (value: string) => `<span class="admin-pill ${safe(value.toLowerCase())}">${safe(value)}</span>`;
const outageReasons = [
  'Damaged poles',
  'Guy wire failure',
  'Foundation instability',
  'Lightning strike damage',
  'Anemometer or sensor failure',
  'Power or communications failure',
];

const reasonFields = () => `<label class="admin-form-wide">Reason for downtime<select name="reason_choice" required><option value="">Select a reason</option>${outageReasons.map(reason => `<option value="${safe(reason)}">${safe(reason)}</option>`).join('')}<option value="other">Other</option></select></label><label class="admin-form-wide admin-other-reason" data-other-reason hidden>Enter another reason<textarea name="reason_other" rows="3" maxlength="500" placeholder="Describe the cause of the outage"></textarea></label>`;

const audienceFields = (recipients: AlertRecipient[], workgroups: AlertWorkgroup[]) => {
  const activeRecipients = recipients.filter(item => item.active);
  return `<label class="admin-form-wide">Send alert to<select name="audience" required><option value="all">All active recipients and subscribed browsers</option><option value="recipient" ${activeRecipients.length ? '' : 'disabled'}>One recipient</option><option value="workgroup" ${workgroups.length ? '' : 'disabled'}>A workgroup</option></select></label><label class="admin-form-wide admin-audience-detail" data-audience-detail="recipient" hidden>Select recipient<select name="recipient_id"><option value="">Choose a recipient</option>${activeRecipients.map(item => `<option value="${safe(item.id)}">${safe(item.name)}</option>`).join('')}</select></label><label class="admin-form-wide admin-audience-detail" data-audience-detail="workgroup" hidden>Select workgroup<select name="workgroup_id"><option value="">Choose a workgroup</option>${workgroups.map(item => `<option value="${safe(item.id)}">${safe(item.name)} (${item.recipient_ids.length})</option>`).join('')}</select></label><p class="admin-audience-hint admin-form-wide">Individual and workgroup delivery uses the recipients’ email and SMS routes. Browser push is available when sending to all.</p>`;
};

const userModal = () => `<section class="admin-modal-backdrop"><form class="admin-modal" data-user-form><div class="admin-panel-heading"><div><p class="eyebrow">IDENTITY AND ACCESS</p><h2>Create user</h2></div><button type="button" class="admin-close" aria-label="Close">×</button></div><div class="admin-form-grid"><label>Full name<input name="name" maxlength="120" required></label><label>Username or employee number<input name="ec_number" pattern="[A-Za-z0-9._-]{2,64}" required></label><label>Email<input name="email" type="email"></label><label>Phone<input name="phone"></label><label>Department<input name="department"></label><label>Position<input name="position"></label><label>Company<input name="company" value="ZESA"></label><label>Access level<select name="role"><option value="user">User</option><option value="admin">Administrator (MFA required)</option></select></label><label class="admin-form-wide">Initial password<input name="password" type="password" autocomplete="new-password" minlength="12" maxlength="128" required></label></div><p class="admin-form-hint">At least 12 characters: uppercase, lowercase, number, symbol. The username cannot appear in the password. Admins enroll an authenticator on first sign-in.</p><p class="admin-form-error" data-form-error></p><div class="admin-save-row"><span>The account is stored securely and survives restarts.</span><button>Create user</button></div></form></section>`;

const recipientModal = () => `<section class="admin-modal-backdrop"><form class="admin-modal admin-recipient-modal" data-recipient-form><div class="admin-panel-heading"><div><p class="eyebrow">ALERT RECIPIENT</p><h2>Onboard email or SMS contact</h2></div><button type="button" class="admin-close" aria-label="Close">×</button></div><div class="admin-modal-scroll"><p class="admin-modal-copy">Register a Gmail address, a Zimbabwean mobile number for TextBee, or both. Browser notifications are enabled separately on each device.</p><div class="admin-form-grid"><label>Recipient name<input name="name" autocomplete="name" required></label><label>Gmail address<input name="email" type="email" placeholder="name@gmail.com"></label><label>Zimbabwe mobile number<input name="phone" type="tel" placeholder="+263 77 200 0182"></label><div class="admin-channel-box"><label><input name="email_enabled" type="checkbox"> Email alerts</label><label><input name="sms_enabled" type="checkbox" checked> TextBee SMS alerts</label></div></div><p class="admin-form-hint">Enable at least one channel and provide its matching address or number.</p><p class="admin-form-error" data-form-error></p></div><div class="admin-save-row"><span>New contacts are active immediately.</span><div class="admin-save-actions"><button type="button" class="admin-cancel-action" data-action="close-modal">Close</button><button type="submit">Save &amp; close</button></div></div></form></section>`;

const workgroupModal = (recipients: AlertRecipient[]) => `<section class="admin-modal-backdrop"><form class="admin-modal" data-workgroup-form><div class="admin-panel-heading"><div><p class="eyebrow">ALERT WORKGROUP</p><h2>Create recipient workgroup</h2></div><button type="button" class="admin-close" aria-label="Close">×</button></div><p class="admin-modal-copy">Name the workgroup and choose the people who should receive its outage alerts.</p><div class="admin-form-grid"><label class="admin-form-wide">Workgroup name<input name="name" maxlength="120" placeholder="For example: Northern region response" required></label><fieldset class="admin-member-picker admin-form-wide"><legend>Add recipients</legend>${recipients.length ? recipients.map(item => `<label class="admin-member-option"><input type="checkbox" name="recipient_ids" value="${safe(item.id)}"><span><b>${safe(item.name)}</b><small>${item.active ? [item.email_enabled ? 'Email' : '', item.sms_enabled ? 'SMS' : ''].filter(Boolean).join(' · ') : 'Paused'}</small></span></label>`).join('') : '<p>Add an alert contact before creating a workgroup.</p>'}</fieldset></div><p class="admin-form-error" data-form-error></p><div class="admin-save-row"><span>Workgroups can be selected when previewing or sending an alert.</span><div class="admin-save-actions"><button type="button" class="admin-cancel-action" data-action="close-modal">Close</button><button type="submit" ${recipients.length ? '' : 'disabled'}>Save workgroup</button></div></div></form></section>`;

const simulationModal = (points: Point[], recipients: AlertRecipient[], workgroups: AlertWorkgroup[]) => `<section class="admin-modal-backdrop"><form class="admin-modal admin-simulation-modal" data-simulation-form><div class="admin-panel-heading"><div><p class="eyebrow">SAFE DELIVERY TEST</p><h2>Simulate an outage alert</h2></div><button type="button" class="admin-close" aria-label="Close">×</button></div><div class="admin-dry-run"><b>Dry run only</b><span>No email, push notification, or SMS will leave the system.</span></div><div class="admin-form-grid"><label>Wind asset<select name="turbine_id" required>${points.map(point => `<option value="${point.id}">${safe(point.name)}</option>`).join('')}</select></label><label>Outage date and time<input name="occurred_at" type="datetime-local" value="${localInputTime()}" required></label>${reasonFields()}${audienceFields(recipients, workgroups)}<div class="admin-channel-box admin-form-wide"><label><input name="email" type="checkbox" checked> Preview email</label><label><input name="push" type="checkbox" checked data-push-available="true"> Preview Web Push</label><label><input name="sms" type="checkbox" checked> Preview TextBee SMS</label></div></div><p class="admin-form-error" data-form-error></p><div class="admin-save-row"><span>The test is added to the delivery audit below.</span><button>Run simulation</button></div></form></section>`;

const testSendModal = (points: Point[], recipients: AlertRecipient[], workgroups: AlertWorkgroup[], emailReady: boolean, pushReady: boolean, smsReady: boolean) => `<section class="admin-modal-backdrop"><form class="admin-modal admin-simulation-modal" data-test-send-form><div class="admin-panel-heading"><div><p class="eyebrow">LIVE PROVIDER TEST</p><h2>Send an actual multi-channel test</h2></div><button type="button" class="admin-close" aria-label="Close">×</button></div><div class="admin-live-send-warning"><b>This sends real messages</b><span>Gmail contacts email recipients, encrypted Web Push contacts subscribed browsers, and TextBee sends SMS through the paired Android phone and its SIM.</span></div><div class="admin-form-grid"><label>Wind asset<select name="turbine_id" required>${points.map(point => `<option value="${point.id}">${safe(point.name)}</option>`).join('')}</select></label><label>Outage date and time<input name="occurred_at" type="datetime-local" value="${localInputTime()}" required></label>${reasonFields()}${audienceFields(recipients, workgroups)}<div class="admin-channel-box admin-form-wide"><label><input name="email" type="checkbox" ${emailReady ? 'checked' : 'disabled'}> Send email${emailReady ? '' : ' (not configured)'}</label><label><input name="push" type="checkbox" ${pushReady ? 'checked' : 'disabled'} data-push-available="${pushReady}"> Send Web Push${pushReady ? '' : ' (not configured)'}</label><label><input name="sms" type="checkbox" ${smsReady ? 'checked' : 'disabled'}> Send TextBee SMS${smsReady ? '' : ' (not configured)'}</label></div><label class="admin-confirm-send admin-form-wide"><input name="confirm_delivery" type="checkbox" required><span>I confirm that actual messages should be sent to the selected audience using the enabled routes.</span></label></div><p class="admin-form-error" data-form-error></p><div class="admin-save-row"><span>Protected by administrator access and a 15-second send cooldown.</span><button class="admin-danger-action">Send actual test</button></div></form></section>`;

const alertResultModal = (result: AlertResult) => {
  const live = result.mode === 'live';
  const heading = live ? `${result.summary.sent} sent · ${result.summary.failed} failed` : `${result.summary.simulated} delivery preview${result.summary.simulated === 1 ? '' : 's'} generated`;
  return `<section class="admin-modal-backdrop"><section class="admin-modal admin-result-modal"><div class="admin-panel-heading"><div><p class="eyebrow">${live ? 'TEST DELIVERY COMPLETE' : 'SIMULATION COMPLETE'}</p><h2>${heading}</h2></div><button type="button" class="admin-close" aria-label="Close">×</button></div><p class="admin-result-time">${safe(result.display_time)} · Event ${safe(result.event_id.slice(0, 8))}</p><div class="admin-preview-grid"><article><small>Email content</small><b>${safe(result.subject)}</b><pre>${safe(result.email_preview)}</pre></article><article><small>Web Push content</small><b>${safe(result.subject)}</b><pre>${safe(result.push_preview)}</pre></article><article><small>TextBee SMS content</small><pre>${safe(result.sms_preview)}</pre></article></div><div class="admin-result-deliveries">${result.deliveries.length ? result.deliveries.map(item => `<span>${status(item.status)} ${safe(item.recipient_name)} · ${safe(item.channel.toUpperCase())} · ${safe(item.destination)}${item.error ? ` · ${safe(item.error)}` : ''}</span>`).join('') : '<span>No active contacts or subscribed browsers matched the selected channels.</span>'}</div><div class="admin-save-row"><span>${live ? 'Connections used certificate-validated outbound delivery; no callback listener was opened.' : 'No provider was contacted.'}</span><button type="button" data-action="close-result">Done</button></div></section></section>`;
};

const enhance = async () => {
  if (window.location.pathname !== '/admin') return;
  const host = document.querySelector<HTMLElement>('.workspace .content.admin-host');
  const auth = JSON.parse(localStorage.getItem('zetdc-auth') || '{}');
  if (!host || !auth.t || host.dataset.loading || host.dataset.enhanced) return;
  host.dataset.loading = 'true';
  try {
    const headers = {};
    let active = (() => {
      try {
        const saved = window.sessionStorage.getItem(ADMIN_MODULE_KEY) || '';
        return adminModuleIds.has(saved as typeof modules[number][0]) ? saved : 'dashboard';
      } catch {
        return 'dashboard';
      }
    })();
    let metrics: any = null;
    let points: Point[] = [];
    let users: AdminUser[] = [];
    let forecast: any = null;
    let recipients: AlertRecipient[] = [];
    let workgroups: AlertWorkgroup[] = [];
    let pushDevices: PushDevice[] = [];
    let deliveries: Delivery[] = [];
    let initialAlertStatus: AlertStatus = {
      email: {provider: 'Gmail', configured: false},
      push: {provider: 'Web Push', configured: false, public_key: '', subscribers: 0, encryption: ''},
      sms: {provider: 'TextBee', configured: false, gateway: '', device_selected: false},
      timezone: 'Africa/Harare', live_send_enabled: false,
      transport: {direction: '', minimum_tls: '', certificate_validation: false, inbound_callback: false},
    };
    const loaded = {core: false, users: false, forecast: false, alerts: false};
    const loading = new Set<keyof typeof loaded>();
    let dark = false;
    let collapsed = false;
    let optionStatus = '';
    let dayNightStatus = '';

    const apiRequest = async <T>(path: string, method: string, payload?: unknown): Promise<T> => {
      const response = await fetch(`${API}${path}`, {
        method,
        headers: {...headers, ...(payload === undefined ? {} : {'Content-Type': 'application/json'})},
        body: payload === undefined ? undefined : JSON.stringify(payload),
      });
      if (!response.ok) {
        const body = await response.json().catch(() => ({}));
        throw new Error(body.detail || `Request failed with status ${response.status}`);
      }
      const result = response.status === 204 ? undefined as T : await response.json() as T;
      if (method !== 'GET') {
        if (path.startsWith('/admin/alert-recipients')) {
          invalidateApiData('/admin/alert-recipients', auth.t);
          invalidateApiData('/admin/alert-workgroups', auth.t);
        } else if (path.startsWith('/admin/alert-workgroups')) {
          invalidateApiData('/admin/alert-workgroups', auth.t);
        } else if (path.startsWith('/admin/push-subscriptions')) {
          invalidateApiData('/admin/push-subscriptions', auth.t);
          invalidateApiData('/admin/alerts/status', auth.t);
        } else if (path.startsWith('/admin/alerts/')) {
          invalidateApiData('/admin/alerts/deliveries?limit=20', auth.t);
        } else if (path.startsWith('/admin/preferences')) {
          invalidateApiData('/preferences', auth.t);
        }
      }
      return result;
    };

    const showFormError = (form: HTMLElement, error: unknown) => {
      const target = form.querySelector<HTMLElement>('[data-form-error]');
      if (target) {
        target.textContent = error instanceof Error ? error.message : 'The request could not be completed';
        target.scrollIntoView({ block: 'nearest' });
      }
    };

    const moduleLoadingView = (title: string, detail: string) => `<section class="admin-content-heading"><div><p class="eyebrow">ADMIN CONSOLE</p><h1>${safe(title)}</h1><p>${safe(detail)}</p></div></section><section class="admin-table-card admin-module-loading" aria-busy="true"><div class="admin-module-loading-bar"></div><b>Loading this module…</b><span>The Admin navigation remains available while its data is retrieved.</span></section>`;

    const dashboard = () => {
      if (!loaded.core || !metrics) return moduleLoadingView('Administration dashboard', 'Loading the current wind-point and source summary.');
      const fleet = metrics.fleet;
      const emailRoutes = recipients.filter(item => item.active && item.email_enabled).length;
      const smsRoutes = recipients.filter(item => item.active && item.sms_enabled).length;
      const browserRoutes = pushDevices.filter(item => item.active).length;
      const routeTotal = loaded.alerts ? emailRoutes + smsRoutes + browserRoutes : null;
      return `<section class="admin-content-heading admin-dashboard-heading"><div><p class="eyebrow">MEASURED-DATA ADMINISTRATION</p><h1>Administration dashboard</h1><p>Current source, forecast, notification, and access status for the eight imported wind points.</p></div></section><section class="admin-kpi-grid"><article><small>Reporting points</small><strong>${fleet.reporting_points} / ${points.length}</strong><span>${fleet.records.toLocaleString()} latest-day records</span></article><article><small>Measured wind</small><strong>${formatWind(fleet.average_wind_speed)}</strong><span>${formatWindRange(fleet.min_wind_speed, fleet.max_wind_speed)}</span></article><article><small>Alert routes</small><strong>${routeTotal ?? '…'}</strong><span>${loaded.alerts ? 'active email, SMS, and browser routes' : 'open Outage alerts to load notification totals'}</span></article></section><section class="admin-dashboard-grid"><article class="admin-fleet-card"><div class="admin-panel-heading"><div><p class="eyebrow">SOURCE PORTFOLIO</p><h2>Wind measurement network</h2></div><button data-module="points">View points</button></div><dl><div><dt>Archive</dt><dd>${safe(metrics.source.archive)}</dd></div><div><dt>CSV files</dt><dd>${metrics.source.csv_file_count}</dd></div><div><dt>Total normalized records</dt><dd>${points.reduce((total, point) => total + point.reading_count, 0).toLocaleString()}</dd></div><div><dt>Latest observation</dt><dd>${fleet.last_reading_at.slice(0, 10)}</dd></div><div><dt>Average temperature</dt><dd>${fleet.average_temperature_c} °C</dd></div><div><dt>Average humidity</dt><dd>${fleet.average_humidity_pct}%</dd></div></dl></article><article class="admin-ai-card"><div class="admin-panel-heading"><div><p class="eyebrow">OUTAGE NOTIFICATIONS</p><h2>Email, TextBee SMS, and Web Push</h2></div><button data-module="alerts">Manage alerts</button></div><div class="admin-ai-metrics admin-alert-metrics"><div><strong>${loaded.alerts ? emailRoutes : '…'}</strong><span>email routes</span></div><div><strong>${loaded.alerts ? smsRoutes : '…'}</strong><span>SMS routes</span></div><div><strong>${loaded.alerts ? browserRoutes : '…'}</strong><span>browser routes</span></div><div><strong>${loaded.alerts ? deliveries.length : '…'}</strong><span>audit entries</span></div></div><p>Outage messages include asset unavailability, the Africa/Harare date and time, and the recorded downtime reason.</p></article></section>`;
    };

    const pointTable = () => loaded.core ? `<section class="admin-content-heading"><div><p class="eyebrow">SOURCE REGISTER</p><h1>Wind-point management</h1><p>Identity and latest measurement status from all eight archive folders.</p></div></section><section class="admin-table-card"><table><thead><tr><th>Wind point</th><th>Folder / logger</th><th>Records</th><th>Measured wind</th><th>Latest record</th><th>Status</th></tr></thead><tbody>${points.map(point => `<tr><td><b>${safe(point.name)}</b><small>${safe(point.locality)}</small></td><td>${safe(point.source_folder)}<small>${safe(point.source_id)}</small></td><td>${point.reading_count.toLocaleString()}</td><td>${formatWind(point.average_wind_speed)}</td><td>${point.last_reading_at.slice(0, 16).replace('T', ' ')}</td><td>${status(point.status)}</td></tr>`).join('')}</tbody></table></section>` : moduleLoadingView('Wind-point management', 'Loading the wind-point register.');
    const dataView = () => loaded.core && metrics ? `<section class="admin-content-heading"><div><p class="eyebrow">DATA PROVENANCE</p><h1>Source-data administration</h1><p>Import coverage, transformations, duplicates, and measurement provenance.</p></div></section><section class="admin-card-grid"><article><small>Source archive</small><strong>${safe(metrics.source.archive)}</strong><span>SHA-256 ${safe(metrics.source.sha256.slice(0, 12))}…</span></article><article><small>Folders / CSV files</small><strong>${metrics.source.folder_count} / ${metrics.source.csv_file_count}</strong><span>validated during import</span></article><article><small>Normalized readings</small><strong>${points.reduce((total, point) => total + point.reading_count, 0).toLocaleString()}</strong><span>${points.reduce((total, point) => total + point.source_file_count, 0)} source files</span></article></section><section class="admin-table-card"><table><thead><tr><th>Folder</th><th>Logger</th><th>First record</th><th>Last record</th><th>CSV files</th><th>Duplicate logger</th></tr></thead><tbody>${points.map(point => `<tr><td>${safe(point.source_folder)}</td><td>${safe(point.source_id)}</td><td>${point.first_reading_at.slice(0, 10)}</td><td>${point.last_reading_at.slice(0, 10)}</td><td>${point.source_file_count}</td><td>${point.shared_logger_folders.length ? `Shared with ${safe(point.shared_logger_folders.join(', '))}` : 'No'}</td></tr>`).join('')}</tbody></table></section>` : moduleLoadingView('Source-data administration', 'Loading source provenance and point coverage.');
    const forecastView = () => loaded.forecast && forecast ? `<section class="admin-content-heading"><div><p class="eyebrow">MODEL PROVENANCE</p><h1>Forecast administration</h1><p>The forecast now retrains from the current imported dataset on every API process start.</p></div></section><section class="admin-card-grid"><article><small>Model version</small><strong>${safe(forecast.model_version)}</strong><span>transparent baseline</span></article><article><small>Training points</small><strong>${forecast.training.wind_points}</strong><span>all wind points</span></article><article><small>Daily site records</small><strong>${forecast.training.daily_site_records}</strong><span>aggregated measurements</span></article><article><small>Backtest MAE</small><strong>${formatWind(forecast.backtest_mae, 3)}</strong><span>holdout error</span></article></section><section class="admin-workspace-card"><div><p class="eyebrow">MODEL BASIS</p><h2>Measured weekday profile</h2><p>${safe(forecast.model_basis)}. Forecasts begin ${safe(forecast.training.forecast_start)}, after the latest imported observation on ${safe(forecast.training.latest_observation)}.</p></div><div class="admin-action-grid"><button data-route="/predictions">Open predictions<span>→</span></button><button data-route="/reports/analytics">Review analytics<span>→</span></button></div></section>` : moduleLoadingView('Forecast administration', 'Loading forecast provenance only for this tab.');
    const usersView = () => loaded.users ? `<section class="admin-content-heading"><div><p class="eyebrow">IDENTITY AND ACCESS</p><h1>User management</h1><p>Persistent accounts with administrator and user access.</p></div><button data-action="create-user">Create user</button></section><section class="admin-user-summary"><article><small>Total users</small><strong>${users.length}</strong><span>directory records</span></article><article><small>Active users</small><strong>${users.filter(user => user.status === 'Active').length}</strong><span>enabled accounts</span></article></section><section class="admin-table-card"><table><thead><tr><th>User</th><th>Username</th><th>Department</th><th>Role</th><th>Status</th><th>Last login</th><th>Access</th></tr></thead><tbody>${users.map(user => `<tr><td><b>${safe(user.name)}</b><small>${safe(user.email)}</small></td><td>${safe(user.external_username || user.ec_number)}<small>${user.auth_source === 'sdi' ? 'SDI-managed' : 'Wind account'}</small></td><td>${safe(user.department || '—')}</td><td>${safe(user.role)}${user.role === 'admin' && user.auth_source !== 'sdi' ? `<small>MFA ${user.mfa_enabled ? 'enabled' : 'pending'}</small>` : ''}</td><td>${status(user.status)}</td><td>${safe(user.last_login)}</td><td>${user.auth_source === 'sdi' ? 'Managed in SDI' : user.role === 'admin' ? 'Protected' : `<button data-toggle-user="${safe(user.ec_number)}">${user.status === 'Active' ? 'Disable' : 'Enable'}</button>`}</td></tr>`).join('')}</tbody></table></section>` : moduleLoadingView('User management', 'Loading the administrator directory.');

    const windMeasureView = () => `<section class="admin-content-heading"><div><p class="eyebrow">SYSTEM-WIDE WIND UNITS</p><h1>Wind Measure</h1><p>Choose how wind measurements are presented throughout the system. Source data and calculations remain in m/s for accuracy.</p></div></section><section class="admin-options-card"><div class="admin-option-copy"><small>CURRENT MEASURE</small><h2>${safe(getWindMeasureName())}</h2><p>This selection applies to summary cards, maps, reports, analytics, history, predictions, administration, and exported files.</p></div><fieldset class="admin-wind-measures"><legend>Wind Measure</legend>${WIND_MEASURES.map(measure => `<label class="${measure.id === getWindMeasure() ? 'selected' : ''}"><input type="radio" name="wind_measure" value="${measure.id}" ${measure.id === getWindMeasure() ? 'checked' : ''}><span><b>${safe(measure.name)}</b><small>${safe(measure.unit)}</small></span><i>${measure.id === getWindMeasure() ? '✓' : ''}</i></label>`).join('')}</fieldset><div class="admin-option-performance"><b>Fast system-wide conversion</b><span>One cached multiplication factor is applied only when a value is displayed or exported. No source records, forecasts, or map datasets are recalculated.</span></div>${optionStatus ? `<p class="admin-option-status" role="status">${safe(optionStatus)}</p>` : ''}</section>`;

    const dayNightView = () => `<section class="admin-content-heading"><div><p class="eyebrow">SYSTEM-WIDE READING PERIOD</p><h1>Day/Night</h1><p>Choose which local-time readings are used throughout the system. Full Day is the default and includes every reading.</p></div></section><section class="admin-options-card"><div class="admin-option-copy"><small>CURRENT PERIOD</small><h2>${safe(getDayPeriodName())}</h2><p>The selected period controls averages, summary cards, fleet and wind maps, reports, analytics, history, predictions, administration, and exports.</p></div><fieldset class="admin-wind-measures admin-day-periods"><legend>Reading period</legend>${DAY_PERIODS.map(period => `<label class="${period.id === getDayPeriod() ? 'selected' : ''}"><input type="radio" name="day_period" value="${period.id}" ${period.id === getDayPeriod() ? 'checked' : ''}><span><b>${safe(period.name)}</b><small>${safe(period.hours)} · ${safe(period.description)}</small></span><i>${period.id === getDayPeriod() ? '✓' : ''}</i></label>`).join('')}</fieldset><div class="admin-option-performance"><b>Cached system-wide filtering</b><span>Day, night, and full-day aggregates are cached centrally. Modules receive compact filtered results instead of rescanning the archive in the browser.</span></div>${dayNightStatus ? `<p class="admin-option-status" role="status">${safe(dayNightStatus)}</p>` : ''}</section>`;

    const alertView = () => {
      if (!loaded.alerts) return moduleLoadingView('Wind-asset outage alerts', 'Loading recipients, providers, subscriptions, and delivery activity only for this tab.');
      const activeRecipients = recipients.filter(item => item.active);
      const activePushDevices = pushDevices.filter(item => item.active);
      const activeSmsRoutes = activeRecipients.filter(item => item.sms_enabled).length;
      const liveReady = initialAlertStatus.live_send_enabled && (
        (initialAlertStatus.sms.configured && activeSmsRoutes > 0)
        || (initialAlertStatus.push.configured && activePushDevices.length > 0)
      );
      const contactRows = recipients.length
        ? recipients.map(item => `<tr><td><b>${safe(item.name)}</b><small>Added ${safe(item.created_at.slice(0, 10))}</small></td><td>${item.email_enabled ? `<b>${safe(item.email)}</b><small>Gmail</small>` : 'Disabled'}</td><td>${item.sms_enabled ? `<b>${safe(item.phone)}</b><small>Zimbabwe · TextBee</small>` : 'Disabled'}</td><td>${status(item.active ? 'Active' : 'Paused')}</td><td><div class="admin-row-actions"><button data-toggle-recipient="${safe(item.id)}">${item.active ? 'Pause' : 'Activate'}</button><button class="danger" data-delete-recipient="${safe(item.id)}">Remove</button></div></td></tr>`).join('')
        : '<tr><td colspan="5"><div class="admin-empty-state"><b>No alert contacts yet</b><span>Onboard a Gmail address, Zimbabwean mobile number, or both.</span></div></td></tr>';
      const pushRows = pushDevices.length
        ? pushDevices.map(item => `<tr><td><b>${safe(item.name)}</b><small>Added ${safe(item.created_at.slice(0, 10))}</small></td><td><b>${safe(item.service)}</b><small>Endpoint and encryption keys are hidden</small></td><td>${status(item.active ? 'Active' : 'Paused')}</td><td><div class="admin-row-actions"><button data-toggle-push="${safe(item.id)}">${item.active ? 'Pause' : 'Activate'}</button><button class="danger" data-delete-push="${safe(item.id)}">Remove</button></div></td></tr>`).join('')
        : '<tr><td colspan="4"><div class="admin-empty-state"><b>No browsers subscribed</b><span>Choose Enable on this browser and grant notification permission.</span></div></td></tr>';
      const auditRows = deliveries.length
        ? deliveries.slice(0, 20).map(item => `<tr><td><b>${safe(item.recipient_name)}</b>${item.asset_name ? `<small>${safe(item.asset_name)}</small>` : ''}</td><td>${safe(item.channel.toUpperCase())}</td><td>${safe(item.destination)}</td><td>${safe(new Date(item.created_at).toLocaleString('en-ZW'))}</td><td>${status(item.status)}${item.error ? `<small>${safe(item.error)}</small>` : ''}</td></tr>`).join('')
        : '<tr><td colspan="5"><div class="admin-empty-state"><b>No delivery activity</b><span>Preview safely or send a confirmed live provider test.</span></div></td></tr>';
      const workgroupCards = workgroups.length
        ? workgroups.map(group => {
          const members = group.recipient_ids.map(id => recipients.find(item => item.id === id)?.name).filter(Boolean) as string[];
          return `<article class="admin-workgroup-card"><div><b>${safe(group.name)}</b><small>${members.length} member${members.length === 1 ? '' : 's'}${members.length ? ` · ${safe(members.join(', '))}` : ' · No recipients'}</small></div><button type="button" data-delete-workgroup="${safe(group.id)}" aria-label="Delete ${safe(group.name)}">×</button></article>`;
        }).join('')
        : '<p class="admin-workgroup-empty">No workgroups created yet.</p>';
      return `<section class="admin-content-heading"><div><p class="eyebrow">OPERATIONAL NOTIFICATIONS</p><h1>Wind-asset outage alerts</h1><p>Manage Gmail, TextBee SMS, and browser push contacts notified when an asset transitions offline. Alerts state unavailability, local date and time, and the reason for downtime.</p></div><div class="admin-heading-actions"><button class="admin-secondary-action" data-action="simulate-alert">Preview alert</button><button class="admin-live-action" data-action="send-test-alert">Send test alert</button><button data-action="enable-push">Enable on this browser</button><button data-action="create-recipient">Add alert contact</button></div></section>
        <section class="admin-alert-summary"><article><small>Active contacts</small><strong>${activeRecipients.length}</strong><span>${recipients.length} total registered</span></article><article><small>Subscribed browsers</small><strong>${activePushDevices.length}</strong><span>${pushDevices.length} devices registered</span></article><article><small>TextBee SMS</small><strong>${initialAlertStatus.sms.configured ? 'Ready' : 'API key needed'}</strong><span>${activeSmsRoutes} active Zimbabwe routes</span></article><article><small>Web Push</small><strong>${initialAlertStatus.push.configured ? 'Ready' : 'Setup needed'}</strong><span>Free · encrypted browser delivery</span></article></section>
        <section class="admin-provider-note"><span class="${liveReady ? 'good-dot' : 'warning-dot'}"></span><div><b>${liveReady ? 'At least one live alert channel is ready' : 'Complete TextBee setup or enable a browser subscription'}</b><small>TextBee uses an outbound HTTPS API and the paired Android SIM · Web Push requires HTTPS in production · no provider callback listener · times use ${safe(initialAlertStatus.timezone)}.</small></div></section>
        <section class="admin-table-card admin-recipient-table"><div class="admin-table-heading"><div><p class="eyebrow">CONTACT DIRECTORY</p><h2>Email and SMS recipients</h2></div><button class="admin-add-workgroup" data-action="create-workgroup">＋ Create workgroup</button></div><div class="admin-workgroup-list">${workgroupCards}</div><table><thead><tr><th>Recipient</th><th>Email channel</th><th>TextBee SMS</th><th>Status</th><th>Actions</th></tr></thead><tbody>${contactRows}</tbody></table></section>
        <section class="admin-table-card admin-recipient-table"><div class="admin-table-heading"><div><p class="eyebrow">PUSH DEVICES</p><h2>Subscribed browsers</h2></div></div><table><thead><tr><th>Device</th><th>Push service</th><th>Status</th><th>Actions</th></tr></thead><tbody>${pushRows}</tbody></table></section>
        <section class="admin-table-card admin-delivery-table"><div class="admin-table-heading"><div><p class="eyebrow">DELIVERY AUDIT</p><h2>Recent tests and alerts</h2></div></div><table><thead><tr><th>Recipient / asset</th><th>Channel</th><th>Destination</th><th>Time</th><th>Result</th></tr></thead><tbody>${auditRows}</tbody></table></section>`;
    };

    const views: Record<string, () => string> = {dashboard, points: pointTable, data: dataView, forecast: forecastView, alerts: alertView, users: usersView, wind_measure: windMeasureView, day_night: dayNightView};
    const activeView = () => (views[active] || dashboard)();
    const healthContent = () => loaded.core && metrics
      ? `<span class="good-dot"></span> Source data connected · ${points.length} points · ${metrics.source.csv_file_count} CSV files`
      : '<span class="good-dot"></span> Admin Console ready · module data loads on demand';

    const renderBody = () => {
      const body = host.querySelector<HTMLElement>('.admin-body');
      if (!body) return;
      body.innerHTML = activeView();
      const health = host.querySelector<HTMLElement>('.admin-health');
      if (health) health.innerHTML = healthContent();
      host.querySelectorAll<HTMLElement>('[data-module]').forEach(button => {
        button.classList.toggle('active', button.dataset.module === active);
      });
      bind();
    };

    const render = () => {
      const view = activeView();
      host!.innerHTML = `<section class="admin-console ${collapsed ? 'collapsed' : ''} ${dark ? 'admin-dark' : ''}"><aside class="admin-side"><div class="admin-side-brand"><span>ADMIN CONSOLE</span><button data-action="collapse" aria-label="Collapse admin navigation">☰</button></div><nav>${modules.map(([id, label, icon]) => `<button class="${active === id ? 'active' : ''}" data-module="${id}"><i>${icon}</i><span>${label}</span></button>`).join('')}</nav></aside><section class="admin-main"><header class="admin-topbar"><label class="admin-search">⌕<input placeholder="Search modules" disabled></label><div class="admin-top-actions"><button data-action="theme" aria-label="Toggle colour theme">${dark ? '☀' : '◐'}</button><button class="admin-profile"><i>${safe(String(auth.u?.name || '').split(' ').map((part: string) => part[0]).join('').slice(0, 2))}</i><span>${safe(auth.u?.name || auth.t)}<small>Administrator</small></span></button></div></header><div class="admin-health">${healthContent()}</div><main class="admin-body">${view}</main></section></section>`;
      host!.dataset.enhanced = 'true';
      bind();
    };

    const loadGroup = async (group: keyof typeof loaded) => {
      if (loaded[group] || loading.has(group)) return;
      loading.add(group);
      try {
        if (group === 'core') {
          [metrics, points] = await Promise.all([
            getApiData<any>('/metrics', auth.t),
            getApiData<Point[]>('/turbines', auth.t),
          ]);
        } else if (group === 'users') {
          users = await getApiData<AdminUser[]>('/admin/users', auth.t);
        } else if (group === 'forecast') {
          forecast = await getApiData<any>('/predictions?days=180', auth.t);
        } else {
          [recipients, workgroups, pushDevices, initialAlertStatus, deliveries] = await Promise.all([
            getApiData<AlertRecipient[]>('/admin/alert-recipients', auth.t, ADMIN_DATA_CACHE_MS),
            getApiData<AlertWorkgroup[]>('/admin/alert-workgroups', auth.t, ADMIN_DATA_CACHE_MS),
            getApiData<PushDevice[]>('/admin/push-subscriptions', auth.t, ADMIN_DATA_CACHE_MS),
            getApiData<AlertStatus>('/admin/alerts/status', auth.t, ADMIN_DATA_CACHE_MS),
            getApiData<Delivery[]>('/admin/alerts/deliveries?limit=20', auth.t, ADMIN_DATA_CACHE_MS),
          ]);
        }
        loaded[group] = true;
        if (document.contains(host)) renderBody();
      } catch (error) {
        if (document.contains(host)) {
          const message = error instanceof Error ? error.message : 'Module data could not be loaded.';
          const target = host.querySelector<HTMLElement>('.admin-module-loading span');
          if (target) target.textContent = message;
        }
      } finally {
        loading.delete(group);
      }
    };

    const loadModule = (module: string) => {
      if (module === 'dashboard') {
        void loadGroup('core');
      } else if (module === 'points' || module === 'data') {
        void loadGroup('core');
      } else if (module === 'forecast') {
        void loadGroup('forecast');
      } else if (module === 'alerts') {
        void loadGroup('core');
        void loadGroup('alerts');
      } else if (module === 'users') {
        void loadGroup('users');
      }
    };

    const closeableModal = (html: string) => {
      host!.insertAdjacentHTML('beforeend', html);
      const modal = host!.querySelector<HTMLElement>('.admin-modal-backdrop:last-child')!;
      modal.querySelector<HTMLButtonElement>('.admin-close')!.onclick = () => modal.remove();
      modal.querySelectorAll<HTMLButtonElement>('[data-action="close-modal"]').forEach(button => button.onclick = () => modal.remove());
      return modal;
    };

    const bindAlertFormControls = (form: HTMLFormElement) => {
      const reasonChoice = form.querySelector<HTMLSelectElement>('[name="reason_choice"]')!;
      const otherReason = form.querySelector<HTMLElement>('[data-other-reason]')!;
      const otherInput = otherReason.querySelector<HTMLTextAreaElement>('textarea')!;
      const audience = form.querySelector<HTMLSelectElement>('[name="audience"]')!;
      const push = form.querySelector<HTMLInputElement>('[name="push"]');
      const updateReason = () => {
        const visible = reasonChoice.value === 'other';
        otherReason.hidden = !visible;
        otherInput.required = visible;
        if (!visible) otherInput.value = '';
      };
      const updateAudience = () => {
        form.querySelectorAll<HTMLElement>('[data-audience-detail]').forEach(detail => {
          const visible = detail.dataset.audienceDetail === audience.value;
          detail.hidden = !visible;
          const select = detail.querySelector<HTMLSelectElement>('select');
          if (select) select.required = visible;
        });
        if (push) {
          const available = push.dataset.pushAvailable === 'true';
          push.disabled = audience.value !== 'all' || !available;
          if (audience.value !== 'all') push.checked = false;
          else if (available) push.checked = true;
        }
      };
      reasonChoice.onchange = updateReason;
      audience.onchange = updateAudience;
      updateReason();
      updateAudience();
    };

    const alertFormValues = (data: FormData) => {
      const audience = String(data.get('audience') || 'all');
      return {
        reason: data.get('reason_choice') === 'other' ? String(data.get('reason_other') || '').trim() : data.get('reason_choice'),
        audience,
        audience_id: audience === 'recipient' ? data.get('recipient_id') : audience === 'workgroup' ? data.get('workgroup_id') : null,
      };
    };

    const bind = () => {
      host!.querySelectorAll<HTMLElement>('[data-module]').forEach(button => button.onclick = () => {
        active = button.dataset.module || 'dashboard';
        try { window.sessionStorage.setItem(ADMIN_MODULE_KEY, active); } catch { /* In-memory navigation still works. */ }
        renderBody();
        loadModule(active);
      });
      host!.querySelectorAll<HTMLButtonElement>('[data-route]').forEach(button => button.onclick = () => navigateApp(button.dataset.route || '/'));
      host!.querySelector<HTMLButtonElement>('[data-action="collapse"]')!.onclick = () => { collapsed = !collapsed; render(); };
      host!.querySelector<HTMLButtonElement>('[data-action="theme"]')!.onclick = () => { dark = !dark; render(); };
      host!.querySelectorAll<HTMLInputElement>('[name="wind_measure"]').forEach(input => input.onchange = async () => {
        const measure = input.value as WindMeasure;
        host!.querySelectorAll<HTMLInputElement>('[name="wind_measure"]').forEach(item => { item.disabled = true; });
        optionStatus = 'Saving system preference…';
        try {
          const saved = await apiRequest<{wind_measure: WindMeasure}>('/admin/preferences', 'PUT', {wind_measure: measure});
          optionStatus = `${WIND_MEASURES.find(item => item.id === saved.wind_measure)?.name || 'Wind measure'} now applies across the system.`;
          setWindMeasure(saved.wind_measure);
        } catch (error) {
          optionStatus = error instanceof Error ? error.message : 'Wind measure could not be saved.';
          renderBody();
        }
      });
      host!.querySelectorAll<HTMLInputElement>('[name="day_period"]').forEach(input => input.onchange = async () => {
        const period = input.value as DayPeriod;
        host!.querySelectorAll<HTMLInputElement>('[name="day_period"]').forEach(item => { item.disabled = true; });
        dayNightStatus = 'Saving system preference…';
        try {
          const saved = await apiRequest<{wind_measure: WindMeasure; day_period: DayPeriod}>('/admin/preferences', 'PUT', {day_period: period});
          dayNightStatus = `${DAY_PERIODS.find(item => item.id === saved.day_period)?.name || 'Reading period'} now applies across the system.`;
          loaded.core = false;
          loaded.forecast = false;
          metrics = null;
          points = [];
          forecast = null;
          setDayPeriod(saved.day_period);
        } catch (error) {
          dayNightStatus = error instanceof Error ? error.message : 'Day/night preference could not be saved.';
          renderBody();
        }
      });

      host!.querySelector<HTMLButtonElement>('[data-action="create-user"]')?.addEventListener('click', () => {
        const modal = closeableModal(userModal());
        const form = modal.querySelector<HTMLFormElement>('[data-user-form]')!;
        form.onsubmit = async event => {
          event.preventDefault();
          try {
            const payload = Object.fromEntries(new FormData(form));
            users = [...users, await apiRequest<AdminUser>('/admin/users', 'POST', payload)];
            modal.remove();
            render();
          } catch (error) { showFormError(form, error); }
        };
      });

      host!.querySelectorAll<HTMLButtonElement>('[data-toggle-user]').forEach(button => button.onclick = async () => {
        const username = button.dataset.toggleUser || '';
        const target = users.find(item => item.ec_number === username);
        if (!target) return;
        button.disabled = true;
        try {
          const updated = await apiRequest<AdminUser>(`/admin/users/${encodeURIComponent(username)}`, 'PATCH', {active: target.status !== 'Active'});
          users = users.map(item => item.ec_number === username ? updated : item);
          invalidateApiData('/admin/users', auth.t);
          render();
        } catch (error) {
          button.disabled = false;
          window.alert(error instanceof Error ? error.message : 'Account update failed.');
        }
      });

      host!.querySelector<HTMLButtonElement>('[data-action="create-recipient"]')?.addEventListener('click', () => {
        const modal = closeableModal(recipientModal());
        const form = modal.querySelector<HTMLFormElement>('[data-recipient-form]')!;
        form.onsubmit = async event => {
          event.preventDefault();
          const data = new FormData(form);
          const payload = {
            name: data.get('name'), email: data.get('email'), phone: data.get('phone'),
            email_enabled: data.has('email_enabled'), sms_enabled: data.has('sms_enabled'), active: true,
          };
          try {
            recipients = [...recipients, await apiRequest<AlertRecipient>('/admin/alert-recipients', 'POST', payload)];
            modal.remove();
            render();
          } catch (error) { showFormError(form, error); }
        };
      });

      host!.querySelector<HTMLButtonElement>('[data-action="create-workgroup"]')?.addEventListener('click', () => {
        const modal = closeableModal(workgroupModal(recipients));
        const form = modal.querySelector<HTMLFormElement>('[data-workgroup-form]')!;
        form.onsubmit = async event => {
          event.preventDefault();
          const data = new FormData(form);
          try {
            workgroups = [...workgroups, await apiRequest<AlertWorkgroup>('/admin/alert-workgroups', 'POST', {
              name: data.get('name'),
              recipient_ids: data.getAll('recipient_ids'),
            })];
            modal.remove();
            render();
          } catch (error) { showFormError(form, error); }
        };
      });

      host!.querySelector<HTMLButtonElement>('[data-action="enable-push"]')?.addEventListener('click', async event => {
        const button = event.currentTarget as HTMLButtonElement;
        button.disabled = true;
        button.textContent = 'Requesting permission…';
        try {
          if (!window.isSecureContext || !('serviceWorker' in navigator) || !('PushManager' in window) || !('Notification' in window)) {
            throw new Error('This browser needs HTTPS (or localhost) and Web Push support');
          }
          if (!initialAlertStatus.push.configured || !initialAlertStatus.push.public_key) {
            throw new Error('Web Push server keys are not configured');
          }
          const permission = await Notification.requestPermission();
          if (permission !== 'granted') throw new Error('Notification permission was not granted');
          const registration = await navigator.serviceWorker.register('/push-worker.js', {scope: '/'});
          await navigator.serviceWorker.ready;
          const existing = await registration.pushManager.getSubscription();
          const subscription = existing || await registration.pushManager.subscribe({
            userVisibleOnly: true,
            applicationServerKey: applicationServerKey(initialAlertStatus.push.public_key),
          });
          const suggestedName = `${navigator.platform || 'Browser'} · ${new Date().toLocaleDateString('en-ZW')}`;
          const name = window.prompt('Name this browser for the alert directory:', suggestedName)?.trim();
          if (!name) throw new Error('A device name is required to register this browser');
          const registered = await apiRequest<PushDevice>('/admin/push-subscriptions', 'POST', {
            name,
            subscription: subscription.toJSON(),
          });
          pushDevices = [...pushDevices.filter(item => item.id !== registered.id), registered];
          initialAlertStatus.push.subscribers = pushDevices.filter(item => item.active).length;
          render();
        } catch (error) {
          button.disabled = false;
          button.textContent = 'Enable on this browser';
          window.alert(error instanceof Error ? error.message : 'Browser notifications could not be enabled');
        }
      });

      host!.querySelector<HTMLButtonElement>('[data-action="simulate-alert"]')?.addEventListener('click', () => {
        const modal = closeableModal(simulationModal(points, recipients, workgroups));
        const form = modal.querySelector<HTMLFormElement>('[data-simulation-form]')!;
        bindAlertFormControls(form);
        form.onsubmit = async event => {
          event.preventDefault();
          const data = new FormData(form);
          const channels = ['email', 'push', 'sms'].filter(channel => data.has(channel));
          try {
            const result = await apiRequest<AlertResult>('/admin/alerts/simulate', 'POST', {
              turbine_id: Number(data.get('turbine_id')),
              occurred_at: data.get('occurred_at'),
              channels,
              ...alertFormValues(data),
            });
            deliveries = [...result.deliveries, ...deliveries].slice(0, 20);
            modal.remove();
            const resultModal = closeableModal(alertResultModal(result));
            resultModal.querySelector<HTMLButtonElement>('[data-action="close-result"]')!.onclick = () => { resultModal.remove(); render(); };
          } catch (error) { showFormError(form, error); }
        };
      });

      host!.querySelector<HTMLButtonElement>('[data-action="send-test-alert"]')?.addEventListener('click', () => {
        const modal = closeableModal(testSendModal(points, recipients, workgroups, initialAlertStatus.email.configured, initialAlertStatus.push.configured, initialAlertStatus.sms.configured));
        const form = modal.querySelector<HTMLFormElement>('[data-test-send-form]')!;
        bindAlertFormControls(form);
        form.onsubmit = async event => {
          event.preventDefault();
          const data = new FormData(form);
          const channels = ['email', 'push', 'sms'].filter(channel => data.has(channel));
          const submit = form.querySelector<HTMLButtonElement>('button[type="submit"], .admin-danger-action');
          if (submit) { submit.disabled = true; submit.textContent = 'Sending securely…'; }
          try {
            const result = await apiRequest<AlertResult>('/admin/alerts/test-send', 'POST', {
              turbine_id: Number(data.get('turbine_id')),
              occurred_at: data.get('occurred_at'),
              channels,
              confirm_delivery: data.has('confirm_delivery'),
              ...alertFormValues(data),
            });
            deliveries = [...result.deliveries, ...deliveries].slice(0, 20);
            modal.remove();
            const resultModal = closeableModal(alertResultModal(result));
            resultModal.querySelector<HTMLButtonElement>('[data-action="close-result"]')!.onclick = () => { resultModal.remove(); render(); };
          } catch (error) {
            if (submit) { submit.disabled = false; submit.textContent = 'Send actual test'; }
            showFormError(form, error);
          }
        };
      });

      host!.querySelectorAll<HTMLButtonElement>('[data-toggle-recipient]').forEach(button => button.onclick = async () => {
        const recipient = recipients.find(item => item.id === button.dataset.toggleRecipient);
        if (!recipient) return;
        button.disabled = true;
        try {
          const updated = await apiRequest<AlertRecipient>(`/admin/alert-recipients/${recipient.id}`, 'PUT', {...recipient, active: !recipient.active});
          recipients = recipients.map(item => item.id === updated.id ? updated : item);
          render();
        } catch (error) {
          button.disabled = false;
          window.alert(error instanceof Error ? error.message : 'Recipient could not be updated');
        }
      });

      host!.querySelectorAll<HTMLButtonElement>('[data-delete-recipient]').forEach(button => button.onclick = async () => {
        const recipient = recipients.find(item => item.id === button.dataset.deleteRecipient);
        if (!recipient || !window.confirm(`Remove ${recipient.name} from outage alerts?`)) return;
        try {
          await apiRequest(`/admin/alert-recipients/${recipient.id}`, 'DELETE');
          recipients = recipients.filter(item => item.id !== recipient.id);
          workgroups = workgroups.map(group => ({...group, recipient_ids: group.recipient_ids.filter(id => id !== recipient.id)}));
          render();
        } catch (error) { window.alert(error instanceof Error ? error.message : 'Recipient could not be removed'); }
      });

      host!.querySelectorAll<HTMLButtonElement>('[data-delete-workgroup]').forEach(button => button.onclick = async () => {
        const workgroup = workgroups.find(item => item.id === button.dataset.deleteWorkgroup);
        if (!workgroup || !window.confirm(`Delete the ${workgroup.name} workgroup? Recipients will not be removed.`)) return;
        try {
          await apiRequest(`/admin/alert-workgroups/${workgroup.id}`, 'DELETE');
          workgroups = workgroups.filter(item => item.id !== workgroup.id);
          render();
        } catch (error) { window.alert(error instanceof Error ? error.message : 'Workgroup could not be removed'); }
      });

      host!.querySelectorAll<HTMLButtonElement>('[data-toggle-push]').forEach(button => button.onclick = async () => {
        const device = pushDevices.find(item => item.id === button.dataset.togglePush);
        if (!device) return;
        button.disabled = true;
        try {
          const updated = await apiRequest<PushDevice>(`/admin/push-subscriptions/${device.id}`, 'PUT', {active: !device.active});
          pushDevices = pushDevices.map(item => item.id === updated.id ? updated : item);
          render();
        } catch (error) {
          button.disabled = false;
          window.alert(error instanceof Error ? error.message : 'Push device could not be updated');
        }
      });

      host!.querySelectorAll<HTMLButtonElement>('[data-delete-push]').forEach(button => button.onclick = async () => {
        const device = pushDevices.find(item => item.id === button.dataset.deletePush);
        if (!device || !window.confirm(`Remove ${device.name} from browser alerts?`)) return;
        try {
          await apiRequest(`/admin/push-subscriptions/${device.id}`, 'DELETE');
          pushDevices = pushDevices.filter(item => item.id !== device.id);
          render();
        } catch (error) { window.alert(error instanceof Error ? error.message : 'Push device could not be removed'); }
      });
    };
    render();
    loadModule(active);
    subscribeWindMeasure(renderBody);
    subscribeDayPeriod(renderBody);
  } finally {
    delete host.dataset.loading;
  }
};

window.addEventListener('zetdc:route-ready', () => { enhance().catch(() => undefined); });

export {};
