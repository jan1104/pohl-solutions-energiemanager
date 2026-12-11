const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const code = fs.readFileSync(require('node:path').join(__dirname, '../custom_components/pohl_solutions_energiemanager/frontend/pohl-panel.js'), 'utf8');
const HISTORY_SHA = 'a'.repeat(64), HISTORY_PROJECT = 'synthetic_project';
const historyLoad = () => ({project_json: JSON.stringify({id: HISTORY_PROJECT}), revision: HISTORY_SHA});
const historyQuery = () => ({expected_revision: HISTORY_SHA, grid_id: 'grid_main', channel_id: 'power_grid',
  start: '2026-12-05T12:00:00.000000+00:00', end: '2026-12-05T13:00:00.000000+00:00', limit: 4});
const historyRow = (extra = {}) => ({record_id: 'sample_1', project_id: HISTORY_PROJECT,
  grid_id: 'grid_main', measurement_id: 'grid_primary', channel_id: 'power_grid',
  source_id: 'synthetic:source', project_revision: 'b'.repeat(64),
  recorded_at: '2026-12-05T12:00:00.000001+00:00', measured_at: '2026-12-05T12:00:00.000000+00:00',
  received_at: '2026-12-05T12:00:00.000001+00:00', power_kw: -2.5, issues: [], ...extra});
const historyPage = (samples = [historyRow()], next_after = null) => ({schema_version: 1,
  project_id: HISTORY_PROJECT, revision: HISTORY_SHA, unit: 'kW', time_basis: 'recorded_at', samples, next_after});
function setup(handler, timers = {}) {
  let Panel; const calls = [], sent = [], listeners = new Map();
  const frameWindow = {postMessage: (data, origin) => sent.push({data, origin})};
  const context = {HTMLElement: class {constructor() {this.style = {}; this.children = []; this.events = [];} append(child) {this.children.push(child);} dispatchEvent(event) {this.events.push(event);}},
    window: {location: {origin: 'https://ha.example'}, addEventListener: (type, fn) => listeners.set(type, fn), removeEventListener: type => listeners.delete(type)},
    customElements: {get: () => undefined, define: (_, cls) => {Panel = cls;}},
    document: {createElement: tag => ({tag, style: {}, contentWindow: frameWindow, children: [], handlers: {}, attributes: {}, append(...children) {this.children.push(...children);}, setAttribute(key, value) {this.attributes[key] = value;}, addEventListener(type, fn) {this.handlers[type] = fn;}})},
    CustomEvent: class {constructor(type, options) {this.type = type; Object.assign(this, options);}},
    getComputedStyle: () => ({getPropertyValue: key => key === '--primary-color' ? '#009688' : ''}), TextEncoder, setTimeout, clearTimeout, ...timers};
  vm.runInNewContext(code, context); const panel = new Panel(); panel.connectedCallback();
  const hass = {auth: {accessToken: 'never-send-this'}, callWS: async request => {calls.push(request); return handler ? handler(request) : {project_json: null, revision: 'empty', has_project: false};}};
  panel.hass = hass;
  const request = (operation, extra = {}, id = 'request-1') => panel._onMessage({origin: 'https://ha.example', source: frameWindow, data: {type: 'pohl-energy-request', id, operation, ...extra}});
  return {panel, hass, calls, sent, request, frameWindow, listeners};
}
test('history operations forward only explicit known fields and never adopt project state', async () => {
  const rows = [historyRow({power_kw: 0, secret: 'must-not-forward'}), historyRow({record_id: 'sample_2',
    recorded_at: '2026-12-05T12:00:00.000002+00:00', measured_at: null, received_at: null,
    power_kw: null, issues: ['missing_time']})];
  const t = setup(req => req.type.endsWith('/prepare') ? {project_id: HISTORY_PROJECT, revision: HISTORY_SHA, secret: 'hidden'} :
    req.type.endsWith('/read') ? {...historyPage(rows), secret: 'hidden'} : historyLoad());
  await t.request('load', {}, 'load'); const epoch = t.panel._projectEpoch;
  await t.request('history_prepare', {expected_revision: HISTORY_SHA, device_write: true}, 'prepare');
  assert.deepEqual(JSON.parse(JSON.stringify(t.calls.at(-1))), {type: 'pohl_energy/history/prepare', expected_revision: HISTORY_SHA});
  assert.deepEqual(JSON.parse(JSON.stringify(t.sent.at(-1).data.data)), {project_id: HISTORY_PROJECT, revision: HISTORY_SHA});
  await t.request('history_read', {...historyQuery(), password: 'never-forward'}, 'read');
  assert.deepEqual(JSON.parse(JSON.stringify(t.calls.at(-1))), {type: 'pohl_energy/history/read', ...historyQuery()});
  const page = t.sent.at(-1).data.data;
  assert.equal(page.samples[0].power_kw, 0); assert.equal(page.samples[1].power_kw, null);
  assert.equal(Object.hasOwn(page, 'secret'), false); assert.equal(Object.hasOwn(page.samples[0], 'secret'), false);
  assert.equal(t.panel._revision, HISTORY_SHA); assert.equal(t.panel._projectEpoch, epoch); assert.equal(t.panel._loaded, true);
});

test('history requires a loaded saved project and exact current SHA before calling backend', async () => {
  const t = setup(() => historyLoad());
  await t.request('history_prepare', {expected_revision: HISTORY_SHA}, 'early');
  assert.equal(t.calls.length, 0);
  await t.request('load', {}, 'load');
  for (const [i, expected_revision] of [null, 'bad', 'A'.repeat(64), 'c'.repeat(64)].entries()) {
    await t.request('history_prepare', {expected_revision}, `bad-${i}`);
    assert.equal(t.sent.at(-1).data.ok, false);
  }
  assert.equal(t.calls.length, 1);
  t.panel.hass = {callWS: async () => ({project_json: null, revision: HISTORY_SHA})};
  await t.request('load', {}, 'empty-load');
  await t.request('history_read', historyQuery(), 'empty-read');
  assert.equal(t.sent.at(-1).data.ok, false);
});

test('history query bounds, exact microsecond ranges and explicit timezone are validated before WS', async () => {
  const mutations = [q => {q.limit = true;}, q => {q.limit = 0;}, q => {q.limit = 257;}, q => {q.limit = 1.5;},
    q => {q.grid_id = '../grid';}, q => {q.channel_id = '';}, q => {q.grid_id = 'grid\n';},
    q => {q.start += '\n';}, q => {q.start = '2026-12-05T12:00:00';},
    q => {q.start = '2026-02-30T12:00:00Z';}, q => {q.start = '2026-12-05T12:00:00+24:00';},
    q => {q.end = q.start;}, q => {q.end = '2027-01-05T12:00:00.000001Z';},
    q => {q.after = null;}, q => {q.after = [];}, q => {q.after = {recorded_at: q.end, record_id: 'sample'};},
    q => {q.after = {recorded_at: '2026-12-05T11:59:59.999999Z', record_id: 'sample'};},
    q => {q.after = {recorded_at: q.start, record_id: '../sample'};}];
  for (const mutate of mutations) {
    const t = setup(req => req.type.endsWith('/read') ? historyPage([]) : historyLoad());
    await t.request('load', {}, 'load'); const query = historyQuery(); mutate(query);
    await t.request('history_read', query, 'bad');
    assert.equal(t.calls.length, 1); assert.equal(t.sent.at(-1).data.ok, false);
  }
  const t = setup(req => req.type.endsWith('/read') ? historyPage([]) : historyLoad());
  await t.request('load', {}, 'load');
  await t.request('history_read', {...historyQuery(), start: '2026-12-05T13:00:00.000000+01:00',
    end: '2026-12-05T12:00:00.000001Z'}, 'microsecond');
  assert.equal(t.sent.at(-1).data.ok, true);
  await t.request('history_read', {...historyQuery(), end: '2027-01-05T12:00:00.000000Z'}, '31-days');
  assert.equal(t.sent.at(-1).data.ok, true);
});

test('history response rejects malformed quality, times, scope, order and cursor without changing revision', async () => {
  const mutations = [p => {p.schema_version = true;}, p => {p.unit = 'W';}, p => {p.time_basis = 'measured_at';},
    p => {p.project_id = 'other';}, p => {p.revision = 'c'.repeat(64);},
    p => {p.samples[0].grid_id = 'other';}, p => {p.samples[0].channel_id = 'other';},
    p => {p.samples[0].record_id = '../x';}, p => {p.samples[0].record_id = 'x\n';}, p => {p.samples[0].measurement_id = '';},
    p => {p.samples[0].project_revision = 'bad';}, p => {p.samples[0].project_revision += '\n';}, p => {p.samples[0].source_id = '';},
    p => {p.samples[0].source_id = '\ud800';}, p => {p.samples[0].power_kw = NaN;},
    p => {p.samples[0].power_kw = Infinity;}, p => {p.samples[0].power_kw = false;},
    p => {p.samples[0].power_kw = null;}, p => {p.samples[0].issues = ['stale'];},
    p => {p.samples[0].issues = [''];}, p => {p.samples[0].issues = Array(1);},
    p => {p.samples[0].received_at = null;}, p => {delete p.samples[0].measured_at;},
    p => {p.samples[0].recorded_at = '2026-12-05T12:00:00.000001Z';},
    p => {p.samples[0].recorded_at = '2026-12-05T13:00:00.000000+00:00';},
    p => {p.samples[0].received_at = '2026-12-05T12:00:00.000002+00:00';},
    p => {p.samples.push({...p.samples[0]});}, p => {p.samples = Array(1);},
    p => {p.samples = Array.from({length: 5}, (_, i) => historyRow({record_id: `sample_${i}`}));},
    p => {p.next_after = {recorded_at: p.samples[0].recorded_at, record_id: 'wrong'};},
    p => {delete p.next_after;}];
  for (const mutate of mutations) {
    const page = historyPage(); mutate(page);
    const t = setup(req => req.type.endsWith('/read') ? page : historyLoad());
    await t.request('load', {}, 'load'); await t.request('history_read', historyQuery(), 'bad');
    assert.equal(t.sent.at(-1).data.ok, false); assert.equal(t.panel._revision, HISTORY_SHA);
  }
});

test('history cursor preserves microseconds and permits an empty continuation after a full page', async () => {
  const first = historyRow(), last = historyRow({record_id: 'sample_2', recorded_at: '2026-12-05T12:00:00.000002+00:00'});
  const cursor = {recorded_at: last.recorded_at, record_id: last.record_id};
  const t = setup(req => req.type.endsWith('/read') ? req.after ? historyPage([]) : historyPage([first, last], cursor) : historyLoad());
  await t.request('load', {}, 'load');
  await t.request('history_read', {...historyQuery(), limit: 2}, 'first');
  assert.equal(t.sent.at(-1).data.ok, true);
  await t.request('history_read', {...historyQuery(), limit: 2, after: {...cursor, secret: 'omit'}}, 'second');
  assert.equal(t.sent.at(-1).data.ok, true);
  assert.deepEqual(JSON.parse(JSON.stringify(t.calls.at(-1).after)), cursor);
  t.panel.hass = {callWS: async () => historyPage([last])};
  await t.request('history_read', {...historyQuery(), after: cursor}, 'repeated-cursor');
  assert.equal(t.sent.at(-1).data.ok, false);
  t.panel.hass = {callWS: async () => historyPage([last, first])};
  await t.request('history_read', historyQuery(), 'out-of-order');
  assert.equal(t.sent.at(-1).data.ok, false);
});

test('history quality events keep invalid time order and null power instead of synthesizing zero', async () => {
  const event = historyRow({power_kw: null, issues: ['invalid_time_order'],
    measured_at: '2026-12-05T14:00:00.000000+00:00', received_at: null});
  const t = setup(req => req.type.endsWith('/read') ? historyPage([event]) : historyLoad());
  await t.request('load', {}, 'load'); await t.request('history_read', historyQuery(), 'quality');
  assert.equal(t.sent.at(-1).data.ok, true); assert.equal(t.sent.at(-1).data.data.samples[0].power_kw, null);
});

test('history uses the project busy gate and rejects late results after unload or revision replacement', async () => {
  for (const mutate of [p => {p._loaded = false;}, p => {p._revision = 'c'.repeat(64);}, p => {p._projectEpoch++;}]) {
    let finish;
    const t = setup(req => req.type.endsWith('/read') ? new Promise(resolve => {finish = resolve;}) : historyLoad());
    await t.request('load', {}, 'load'); const pending = t.request('history_read', historyQuery(), 'read');
    await t.request('load', {}, 'overlap-load');
    await t.request('history_prepare', {expected_revision: HISTORY_SHA}, 'overlap-prepare');
    assert.equal(t.calls.length, 2); assert.equal(t.panel._busy, true);
    mutate(t.panel); const revision = t.panel._revision;
    finish(historyPage()); await pending;
    assert.equal(t.sent.at(-1).data.ok, false); assert.equal(t.panel._revision, revision);
    assert.equal(t.panel._busy, false);
  }
});

test('history errors never forward backend secrets or prototype property lookups', async () => {
  for (const code of ['invalid_history_request', 'storage_error', 'conflict', '__proto__', 'constructor', undefined]) {
    const t = setup(req => req.type.endsWith('/read') ? Promise.reject({code, message: 'secret-password /private/source'}) : historyLoad());
    await t.request('load', {}, 'load'); await t.request('history_read', historyQuery(), 'read');
    const reply = t.sent.at(-1).data;
    assert.equal(reply.ok, false); assert.equal(typeof reply.error, 'string');
    assert.doesNotMatch(reply.error, /secret-password|\/private\/source/);
  }
});

test('history timeouts distinguish uncertain preparation from a retryable read', async () => {
  for (const operation of ['history_prepare', 'history_read']) {
    let expire;
    const t = setup(req => req.type.endsWith('/get') ? historyLoad() : new Promise(() => {}),
      {setTimeout: fn => {expire = fn; return 1;}, clearTimeout() {}});
    await t.request('load', {}, 'load');
    const pending = t.request(operation, operation === 'history_read' ? historyQuery() : {expected_revision: HISTORY_SHA}, 'history');
    expire(); await pending;
    assert.equal(t.sent.at(-1).data.ok, false);
    assert.match(t.sent.at(-1).data.error, operation === 'history_prepare' ? /bereits vorbereitet/ : /erneut lesen/);
    assert.doesNotMatch(t.sent.at(-1).data.error, /Speicherstand.*Speichern/);
    assert.equal(t.panel._busy, false);
  }
});

test('HA updates create one iframe and theme messages never contain authentication', () => {
  const t = setup(); t.panel.hass = t.hass; t.panel.hass = {...t.hass};
  assert.equal(t.panel.children.length, 2); assert.equal(t.panel._frame.src, '/pohl-energy-assets/project.html?ha=1&v=0.6.0');
  assert.equal(t.calls.length, 0); assert.ok(t.sent.length > 0); assert.ok(!JSON.stringify(t.sent).includes('never-send-this'));
  assert.ok(t.sent.every(s => s.origin === 'https://ha.example'));
  t.panel.disconnectedCallback(); assert.equal(t.listeners.size, 0);
});
test('narrow HA layout exposes a native navigation button and adapts iframe height', () => {
  const t = setup(); assert.equal(t.panel.narrow, false); assert.equal(t.panel._header.hidden, true); assert.equal(t.panel._frame.style.height, '100vh');
  t.panel.narrow = true; assert.equal(t.panel._header.hidden, false); assert.equal(t.panel._header.style.display, 'flex'); assert.equal(t.panel._frame.style.height, 'calc(100vh - 56px)');
  const menu = t.panel._header.children[0]; assert.equal(menu.attributes['aria-label'], 'HA-Navigation öffnen'); menu.handlers.click();
  assert.equal(t.panel.events.length, 1); assert.equal(t.panel.events[0].type, 'hass-toggle-menu'); assert.equal(t.panel.events[0].bubbles, true); assert.equal(t.panel.events[0].composed, true);
  assert.equal(t.calls.length, 0); t.panel.narrow = false; assert.equal(t.panel._header.hidden, true); assert.equal(t.panel._frame.style.height, '100vh');
});
test('ignores messages from another origin, window or protocol', async () => {
  const t = setup();
  for (const overrides of [{origin: 'https://evil.example'}, {source: {}}, {data: {type: 'other', id: 'x', operation: 'load'}}]) {
    await t.panel._onMessage({origin: 'https://ha.example', source: t.frameWindow, data: {type: 'pohl-energy-request', id: 'x', operation: 'load'}, ...overrides});
  }
  assert.equal(t.calls.length, 0);
});
test('whitelists approved operations only and prevents replay', async () => {
  const t = setup(); await t.request('device/write'); assert.equal(t.calls.length, 0);
  await t.request('load', {}, 'load-1'); await t.request('load', {}, 'load-1');
  assert.equal(t.calls.length, 1); assert.equal(t.calls[0].type, 'pohl_energy/project/get');
  assert.match(t.sent.at(-1).data.error, /bereits/);
});

function systemFixture() {
  return {product_version: '0.5.0', database: {backend: 'sqlite', schema_version: 1, project_persisted: true, migration_status: 'migrated_legacy', legacy_retained: true},
    modules: [{id: 'core', name: 'Grundmodul', version: '0.5.0', status: 'ready', reasons: []}, {id: 'storage', name: 'Konfigurationsspeicher', version: '0.5.0', status: 'ready', reasons: []}, {id: 'project', name: 'Projektverwaltung', version: '0.5.0', status: 'ready', reasons: []}], planning_only: true};
}

test('system read is whitelisted and does not load, replace or authorize a project revision', async () => {
  const t = setup(req => req.type === 'pohl_energy/system/get' ? {...systemFixture(), revision: 'must-not-adopt', secret: 'must-not-forward'} : {project_json: '{}', revision: 'project-r1'});
  await t.request('system', {project_json: '{"ignore":true}', expected_revision: 'ignore', actuator_enabled: true}, 'status-first');
  assert.deepEqual(JSON.parse(JSON.stringify(t.calls[0])), {type: 'pohl_energy/system/get'});
  assert.equal(t.panel._loaded, false); assert.equal(t.panel._revision, null);
  const status = t.sent.at(-1).data.data;
  assert.equal(status.product_version, '0.5.0'); assert.equal(status.database.migration_status, 'migrated_legacy');
  assert.equal(Object.hasOwn(status, 'revision'), false); assert.equal(Object.hasOwn(status, 'secret'), false);
  await t.request('save', {project_json: '{}', expected_revision: 'made-up'}, 'save-without-load'); assert.equal(t.calls.length, 1);
  await t.request('load', {}, 'project-load'); await t.request('system', {}, 'status-after-load');
  assert.equal(t.panel._revision, 'project-r1'); assert.equal(t.panel._loaded, true);
});

test('system responses reject malformed module/database payloads without altering loaded project state', async () => {
  const mutations = [s => {s.planning_only = false;}, s => {s.database.backend = 'unknown';}, s => {s.database.schema_version = 1.5;}, s => {s.database.project_persisted = 'yes';}, s => {s.database.migration_status = 'assumed';}, s => {s.database.legacy_retained = 1;}, s => {s.modules.push({...s.modules[0]});}, s => {s.modules[0].status = 'future-enabled';}, s => {s.modules[0].reasons = ['valid', null];}, s => {s.modules[0].version = null;}];
  for (const mutate of mutations) {
    const status = systemFixture(); mutate(status);
    const t = setup(req => req.type.endsWith('/system/get') ? status : {project_json: '{}', revision: 'keep'});
    await t.request('load', {}, 'load'); await t.request('system', {}, 'system');
    assert.equal(t.sent.at(-1).data.ok, false); assert.equal(t.panel._revision, 'keep'); assert.equal(t.panel._loaded, true);
  }
});

test('status requests can run during a project read but duplicate status reads are rejected', async () => {
  let resolveProject; const t = setup(req => req.type === 'pohl_energy/system/get' ? systemFixture() : new Promise(resolve => {resolveProject = resolve;}));
  const loading = t.request('load', {}, 'load'); await t.request('system', {}, 'status');
  assert.equal(t.calls.length, 2); assert.equal(t.panel._busy, true); assert.equal(t.panel._systemBusy, false);
  resolveProject({project_json: '{}', revision: 'r1'}); await loading; assert.equal(t.panel._revision, 'r1');
  let resolveStatus; t.panel.hass = {callWS: () => new Promise(resolve => {resolveStatus = resolve;})};
  const reading = t.request('system', {}, 'first-status'); await t.request('system', {}, 'second-status');
  assert.match(t.sent.at(-1).data.error, /Statusanfrage läuft bereits/);
  resolveStatus(systemFixture()); await reading; assert.equal(t.panel._revision, 'r1'); assert.equal(t.panel._systemBusy, false);
});

test('failed system read can be retried without changing the project revision', async () => {
  let fail = true; const t = setup(req => req.type !== 'pohl_energy/system/get' ? {project_json: '{}', revision: 'r1'} : fail ? Promise.reject(new Error('Datenbank nicht erreichbar')) : systemFixture());
  await t.request('load', {}, 'load'); await t.request('system', {}, 'failed-status'); assert.equal(t.sent.at(-1).data.ok, false);
  fail = false; await t.request('system', {}, 'retry-status'); assert.equal(t.sent.at(-1).data.ok, true); assert.equal(t.panel._revision, 'r1');
});
test('save requires loaded revision and forwards only permitted fields', async () => {
  let revision = 'r1'; const t = setup(req => ({project_json: req.project_json || null, revision, has_project: req.type.endsWith('/set')}));
  await t.request('save', {project_json: '{}'}, 'early'); assert.equal(t.calls.length, 0);
  await t.request('load', {}, 'get'); revision = 'r2';
  await t.request('save', {project_json: '{}', expected_revision: 'r1', device_write: true}, 'save');
  assert.equal(t.calls.length, 2);
  assert.deepEqual(JSON.parse(JSON.stringify(t.calls[1])), {type: 'pohl_energy/project/set', project_json: '{}', expected_revision: 'r1'});
  assert.equal(t.panel._revision, 'r2'); assert.equal(t.sent.at(-1).data.ok, true);
});
test('conflicts retain loaded revision and report draft preservation', async () => {
  const t = setup(req => {if (req.type.endsWith('/set')) return Promise.reject({code: 'conflict', message: 'changed'}); return {project_json: '{}', revision: 'r1'};});
  await t.request('load', {}, 'get'); await t.request('save', {project_json: '{}', expected_revision: 'r1'}, 'save');
  assert.equal(t.panel._revision, 'r1'); assert.equal(t.sent.at(-1).data.ok, false); assert.match(t.sent.at(-1).data.error, /Versionskonflikt.*Entwurf bleibt/);
});
test('rejects overlapping operations without issuing a second backend request', async () => {
  let resolve; const t = setup(() => new Promise(r => {resolve = r;})); const first = t.request('load', {}, 'first');
  await t.request('load', {}, 'second'); assert.equal(t.calls.length, 1); assert.match(t.sent.at(-1).data.error, /läuft bereits/);
  resolve({project_json: null, revision: 'empty'}); await first; assert.equal(t.panel._busy, false);
});
test('rejects oversized save data and incomplete server responses', async () => {
  const t = setup(() => ({project_json: null, revision: 'empty'})); await t.request('load', {}, 'get');
  await t.request('save', {project_json: 'x'.repeat(2 * 1024 * 1024 + 1), expected_revision: 'empty'}, 'huge'); assert.equal(t.calls.length, 1);
  t.panel.hass = {callWS: async () => ({revision: 123})}; await t.request('load', {}, 'bad-response'); assert.match(t.sent.at(-1).data.error, /Unvollständige/);
});
test('loading a newer revision does not silently change the revision attached to an older draft', async () => {
  let serverRevision = 'r1'; const t = setup(req => {
    if (req.type.endsWith('/set') && req.expected_revision !== serverRevision) return Promise.reject({code: 'conflict'});
    return {project_json: '{}', revision: serverRevision};
  });
  await t.request('load', {}, 'first'); serverRevision = 'r2'; await t.request('load', {}, 'preview');
  await t.request('save', {project_json: '{"name":"old draft"}', expected_revision: 'r1'}, 'save-old');
  assert.equal(t.calls.at(-1).expected_revision, 'r1'); assert.equal(t.sent.at(-1).data.ok, false); assert.match(t.sent.at(-1).data.error, /Versionskonflikt/);
});

// Exercise the actual iframe editor with a minimal DOM: revision ownership must
// follow explicit adoption, not a background read or a discarded preview.
function editorSetup() {
  class Element {
    constructor(tag = 'div') { this.tagName = tag; this.children = []; this.value = ''; this.dataset = {}; this.handlers = new Map(); this.style = {setProperty() {}}; this.classList = {add() {}}; }
    append(...items) { this.children.push(...items); if (this.tagName === 'select' && !this.value && this.children.length) this.value = this.children[0].value; }
    replaceChildren(...items) { this.children = []; if (this.tagName === 'select') this.value = ''; this.append(...items); }
    get options() { return this.children; }
    addEventListener(type, fn) { this.handlers.set(type, fn); }
    setAttribute(name, value) { (this.attributes ||= {})[name] = String(value); } focus() {} remove() {}
  }
  const html = fs.readFileSync(require('node:path').join(__dirname, 'project.html'), 'utf8'), elements = new Map();
  for (const match of html.matchAll(/<([a-z]+)[^>]*\bid="([^"]+)"/g)) elements.set(match[2], new Element(match[1]));
  const tabs = ['electrical', 'communication', 'measurement'].map(id => { const e = elements.get(`tab-${id}`); e.dataset.view = id; return e; });
  elements.get('add-action').value = 'grid'; elements.get('add-device-kind').value = 'hybrid_inverter'; elements.get('add-connection-kind').value = 'modbus_tcp';
  const outgoing = [], listeners = new Map(), parent = {postMessage: data => outgoing.push(data)};
  const document = {getElementById: id => elements.get(id), createElement: tag => new Element(tag), createElementNS: (ns, tag) => new Element(tag), body: new Element('body'), documentElement: new Element('html'), querySelectorAll: selector => selector === '[data-view]' ? tabs : selector === '[data-add]' ? [] : [...elements.values()].filter(e => ['button', 'input', 'select', 'textarea'].includes(e.tagName))};
  const win = {location: {search: '?ha=1', origin: 'https://ha.example'}, parent, addEventListener: (type, fn) => listeners.set(type, fn)};
  const context = vm.createContext({window: win, document, crypto: require('node:crypto').webcrypto, URLSearchParams, TextEncoder, Date, Map, Set, setTimeout, clearTimeout, Option: class extends Element {constructor(name, value) { super('option'); this.textContent = name; this.value = value; }}});
  vm.runInContext(fs.readFileSync(require('node:path').join(__dirname, 'project-model.js'), 'utf8'), context);
  vm.runInContext(fs.readFileSync(require('node:path').join(__dirname, 'project-actions.js'), 'utf8'), context);
  vm.runInContext('window.PohlProjectExamples = {simple: ' + fs.readFileSync(require('node:path').join(__dirname, '../examples/simple-project.json'), 'utf8') + '};', context);
  vm.runInContext(fs.readFileSync(require('node:path').join(__dirname, 'project-ui.js'), 'utf8'), context);
  const reply = (request, data, ok = true) => listeners.get('message')({origin: 'https://ha.example', source: parent, data: {type: 'pohl-energy-response', id: request.id, ok, ...(ok ? {data} : {error: data})}});
  const click = id => elements.get(id).handlers.get('click')({preventDefault() {}});
  return {elements, outgoing, reply, click};
}
test('iframe reload/discard preserves old draft revision; explicit adoption changes it', async () => {
  const t = editorSetup(), fixture = JSON.parse(fs.readFileSync(require('node:path').join(__dirname, '../examples/simple-project.json'), 'utf8'));
  assert.ok(t.outgoing.length, t.elements.get('project-error').textContent);
  t.reply(t.outgoing.at(-1), {project_json: JSON.stringify(fixture), revision: 'r1'}); await Promise.resolve(); await Promise.resolve();
  const newer = {...fixture, name: 'Anderswo geändert'};
  let loading = t.click('project-reload'); t.reply(t.outgoing.at(-1), {project_json: JSON.stringify(newer), revision: 'r2'}); await loading;
  t.click('project-discard');
  let saving = t.click('project-save'); assert.equal(t.outgoing.at(-1).expected_revision, 'r1');
  t.reply(t.outgoing.at(-1), 'Versionskonflikt: Entwurf bleibt erhalten.', false); await saving;
  assert.equal(t.elements.get('project-name').value, fixture.name);
  loading = t.click('project-reload'); t.reply(t.outgoing.at(-1), {project_json: JSON.stringify(newer), revision: 'r2'}); await loading;
  await t.click('project-apply'); assert.equal(t.elements.get('project-name').value, newer.name);
  saving = t.click('project-save'); assert.equal(t.outgoing.at(-1).expected_revision, 'r2');
  t.reply(t.outgoing.at(-1), {project_json: JSON.stringify(newer), revision: 'r3'}); await saving;
  assert.match(t.elements.get('project-message').textContent, /gespeichert/);
});

test('iframe basic-module status uses real backend fields, renders safely and preserves the project draft', async () => {
  const t = editorSetup(), fixture = JSON.parse(fs.readFileSync(require('node:path').join(__dirname, '../examples/simple-project.json'), 'utf8'));
  t.reply(t.outgoing.at(-1), {project_json: JSON.stringify(fixture), revision: 'r1'}); await Promise.resolve(); await Promise.resolve();
  const draft = t.elements.get('project-json').value;
  const reading = t.click('section-tab-system'); assert.equal(t.outgoing.at(-1).operation, 'system');
  const status = systemFixture(); status.modules[0].name = '<img src=x onerror=alert(1)>'; status.modules[0].reasons = ['<script>bad()</script>'];
  t.reply(t.outgoing.at(-1), status); await reading;
  assert.equal(t.elements.get('project-panel').hidden, true); assert.equal(t.elements.get('system-panel').hidden, false);
  assert.equal(t.elements.get('system-version').textContent, '0.5.0'); assert.equal(t.elements.get('system-database').textContent, 'SQLite');
  assert.equal(t.elements.get('system-persisted').textContent, 'Gespeichert'); assert.match(t.elements.get('system-migration').textContent, /bisherige Projektdatei bleibt/);
  const module = t.elements.get('system-modules').children[0];
  assert.equal(module.children[0].children[0].textContent, '<img src=x onerror=alert(1)>'); assert.equal(module.children[0].children[0].children.length, 0);
  assert.equal(t.elements.get('project-json').value, draft);
  t.click('system-open-project'); assert.equal(t.elements.get('project-panel').hidden, false);
  const saving = t.click('project-save'); assert.equal(t.outgoing.at(-1).expected_revision, 'r1');
  t.reply(t.outgoing.at(-1), {project_json: JSON.stringify(fixture), revision: 'r2'}); await saving;
});

test('iframe basic-module errors support retry while keeping stale status explicitly marked', async () => {
  const t = editorSetup(), fixture = JSON.parse(fs.readFileSync(require('node:path').join(__dirname, '../examples/simple-project.json'), 'utf8'));
  t.reply(t.outgoing.at(-1), {project_json: JSON.stringify(fixture), revision: 'r1'}); await Promise.resolve(); await Promise.resolve();
  let reading = t.click('section-tab-system'); t.reply(t.outgoing.at(-1), 'Nicht erreichbar', false); await reading;
  assert.equal(t.elements.get('system-error').hidden, false); assert.equal(t.elements.get('system-refresh').disabled, false);
  assert.match(t.elements.get('system-message').textContent, /Noch kein bestätigter/);
  reading = t.click('system-refresh'); const status = systemFixture(); status.modules[1].status = 'failed'; status.modules[1].reasons = ['Speicher ist nicht erreichbar.']; t.reply(t.outgoing.at(-1), status); await reading;
  assert.equal(t.elements.get('system-error').hidden, true); assert.equal(t.elements.get('system-persisted').textContent, 'Derzeit nicht prüfbar');
  reading = t.click('system-refresh'); t.reply(t.outgoing.at(-1), 'Erneut nicht erreichbar', false); await reading;
  assert.match(t.elements.get('system-message').textContent, /letzten erfolgreichen Abruf/); assert.equal(t.elements.get('system-details').hidden, false);
});

test('basic-module navigation remains available when initial project loading fails', async () => {
  const t = editorSetup(); t.reply(t.outgoing.at(-1), 'Projekt kann nicht geladen werden', false); await Promise.resolve(); await Promise.resolve();
  assert.equal(t.elements.get('section-tab-system').disabled, false); assert.equal(t.elements.get('system-refresh').disabled, false);
  const reading = t.click('section-tab-system'); t.reply(t.outgoing.at(-1), systemFixture()); await reading;
  assert.equal(t.elements.get('system-version').textContent, '0.5.0');
});

function emptyProject() {
  return {format: 'pohl-energy-project', schema_version: 1, id: 'empty', name: 'Mein Energiemanager', mode: 'planning_only', grids: [], areas: [], nodes: [], connections: [], devices: [], channels: [], measurements: [], settings: {}};
}

test('minimal empty project shows one next-step flow and no zero-count map or expert forms', async () => {
  const t = editorSetup(); t.reply(t.outgoing.at(-1), {project_json: JSON.stringify(emptyProject()), revision: 'r1'}); await Promise.resolve(); await Promise.resolve();
  assert.equal(t.elements.get('project-heading').textContent, 'Mein Energiemanager');
  assert.equal(t.elements.get('project-mode-note').textContent, 'Einrichtung'); assert.equal(t.elements.get('project-save').textContent, 'Speichern');
  assert.equal(t.elements.get('project-empty').hidden, false); assert.equal(t.elements.get('project-overview').hidden, true);
  assert.equal(t.elements.get('project-add-panel').hidden, true); assert.equal(t.elements.get('project-counts').children.length, 0);
  assert.equal(t.elements.get('project-object-options').hidden, true); assert.notEqual(t.elements.get('project-options').open, true);
  assert.notEqual(t.elements.get('project-json-options').open, true);
  await t.click('project-start-add'); assert.equal(t.elements.get('project-add-panel').hidden, false); assert.equal(t.elements.get('project-empty').hidden, true);
  assert.equal(t.elements.get('add-action').value, 'grid'); assert.equal(t.elements.get('add-action-field').hidden, true);
  await t.click('project-add-cancel'); assert.equal(t.elements.get('project-add-panel').hidden, true); assert.equal(t.elements.get('project-empty').hidden, false);
});

test('focused first-grid flow reveals topology, closes the form and saves with original CAS revision', async () => {
  const t = editorSetup(); t.reply(t.outgoing.at(-1), {project_json: JSON.stringify(emptyProject()), revision: 'r1'}); await Promise.resolve(); await Promise.resolve();
  await t.click('project-start-add'); t.elements.get('add-name').value = 'Hauptanschluss';
  await t.elements.get('project-add-form').handlers.get('submit')({preventDefault() {}});
  assert.equal(t.elements.get('project-add-panel').hidden, true); assert.equal(t.elements.get('project-empty').hidden, true); assert.equal(t.elements.get('project-overview').hidden, false);
  assert.equal(t.elements.get('project-object-options').hidden, false); assert.notEqual(t.elements.get('project-options').open, true);
  const saving = t.click('project-save'), request = t.outgoing.at(-1);
  assert.equal(request.operation, 'save'); assert.equal(request.expected_revision, 'r1');
  const edited = JSON.parse(request.project_json); assert.equal(edited.grids.length, 1); assert.equal(edited.grids[0].name, 'Hauptanschluss');
  t.reply(request, {project_json: request.project_json, revision: 'r2'}); await saving; assert.match(t.elements.get('project-message').textContent, /gespeichert/);
});


test('v2 guided setup saves the plant and unmetered HAK with the loaded revision', async () => {
  const t = editorSetup(), source = {...emptyProject(), schema_version: 2, plants: []};
  t.reply(t.outgoing.at(-1), {project_json: JSON.stringify(source), revision: 'v2-original'});
  await Promise.resolve(); await Promise.resolve();
  const field = id => t.elements.get(id);
  const submit = () => field('project-add-form').handlers.get('submit')({preventDefault() {}});
  assert.equal(field('project-start-add').textContent, 'Anlage hinzufügen');
  await t.click('project-start-add');
  assert.equal(field('add-action').value, 'plant');
  assert.equal(field('add-details').open, false);
  field('add-name').value = 'Werkstatt';
  await submit();
  assert.equal(field('project-start-add').textContent, 'Netzanschluss hinzufügen');
  assert.match(field('project-empty-copy').textContent, /Werkstatt/);
  await t.click('project-start-add');
  field('add-name').value = 'HAK'; field('add-location').value = 'Technikraum';
  field('add-fuse').value = '63'; field('add-phases').value = '3';
  await submit();
  assert.equal(field('project-overview').hidden, false);
  assert.equal(field('project-add-panel').hidden, true);
  assert.equal(field('project-warnings-section').hidden, false);
  const saving = t.click('project-save'), request = t.outgoing.at(-1);
  assert.equal(request.expected_revision, 'v2-original');
  const saved = JSON.parse(request.project_json);
  assert.equal(saved.schema_version, 2);
  assert.equal(saved.plants[0].name, 'Werkstatt');
  assert.deepEqual(saved.plants[0].grid_ids, [saved.grids[0].id]);
  assert.deepEqual(saved.nodes[0], {id: saved.nodes[0].id, name: 'HAK', grid_id: saved.grids[0].id, parent_id: null, location: 'Technikraum', fuse_a: 63, phases: 3});
  for (const key of ['areas', 'devices', 'channels', 'measurements']) assert.deepEqual(saved[key], []);
  t.reply(request, {project_json: request.project_json, revision: 'v2-saved'}); await saving;
});

test('HA editor rejects changing persisted format through JSON or templates', async () => {
  const t = editorSetup(), source = {...emptyProject(), schema_version: 2, plants: []};
  t.reply(t.outgoing.at(-1), {project_json: JSON.stringify(source), revision: 'v2-original'});
  await Promise.resolve(); await Promise.resolve();
  t.elements.get('project-json').value = JSON.stringify(emptyProject());
  await t.click('project-validate');
  assert.match(t.elements.get('project-error').textContent, /Importformat/);
  assert.equal(t.outgoing.length, 1);
  await t.click('project-new');
  assert.equal(JSON.parse(t.elements.get('project-json').value).schema_version, 2);
  assert.equal(t.elements.get('project-candidate').hidden, false);
});


test('migration bridge requires a loaded revision and forwards only confirmation fields', async () => {
  const source = 'a'.repeat(64), target = 'b'.repeat(64);
  const t = setup(req => req.type.endsWith('/migration_preview')
    ? {revision: source, source_revision: 4, project_json: '{}', secret: 'ignore'}
    : {revision: req.type.endsWith('/migrate') ? target : source, project_json: '{}'});
  await t.request('migration_preview', {expected_revision: source}, 'early');
  assert.equal(t.calls.length, 0);
  await t.request('load', {}, 'load');
  await t.request('migration_preview', {expected_revision: source, project_json: 'ignore'}, 'preview');
  assert.deepEqual(JSON.parse(JSON.stringify(t.calls.at(-1))), {type: 'pohl_energy/project/migration_preview', expected_revision: source});
  assert.deepEqual(JSON.parse(JSON.stringify(t.sent.at(-1).data.data)), {revision: source, source_revision: 4, project_json: '{}'});
  assert.equal(t.panel._revision, source);
  await t.request('migrate', {expected_revision: source, source_revision: true}, 'bad-confirm');
  assert.equal(t.calls.length, 2);
  await t.request('migrate', {expected_revision: source, source_revision: 4, project_json: 'ignore', write_device: true}, 'confirm');
  assert.deepEqual(JSON.parse(JSON.stringify(t.calls.at(-1))), {type: 'pohl_energy/project/migrate', expected_revision: source, source_revision: 4});
  assert.equal(t.panel._revision, target);
});

test('migration preview requires a saved draft and writes only after explicit confirmation', async () => {
  const t = editorSetup(), v1 = emptyProject(), v2 = {...v1, schema_version: 2, plants: []};
  const source = 'a'.repeat(64), target = 'b'.repeat(64);
  const field = id => t.elements.get(id);
  t.reply(t.outgoing.at(-1), {project_json: JSON.stringify(v1), revision: source});
  await Promise.resolve(); await Promise.resolve();
  assert.equal(field('project-migration-option').hidden, false);
  field('project-name').value = 'Ungespeicherter Name';
  await t.click('project-migration-preview');
  assert.equal(t.outgoing.length, 1);
  assert.match(field('project-error').textContent, /Bearbeitungen/);
  field('project-name').value = v1.name;
  async function preview() {
    const reading = t.click('project-migration-preview'), request = t.outgoing.at(-1);
    assert.equal(request.operation, 'migration_preview');
    assert.equal(request.expected_revision, source);
    t.reply(request, {project_json: JSON.stringify(v2), revision: source, source_revision: 1});
    await reading;
    assert.equal(field('project-apply').textContent, 'Umstellen und speichern');
    assert.equal(field('candidate-migration-note').hidden, false);
  }
  await preview();
  await t.click('project-discard');
  assert.equal(t.outgoing.length, 2);
  assert.equal(JSON.parse(field('project-json').value).schema_version, 1);
  await preview();
  let confirming = t.click('project-apply'), request = t.outgoing.at(-1);
  assert.equal(request.operation, 'migrate');
  assert.equal(request.expected_revision, source);
  assert.equal(request.source_revision, 1);
  assert.equal(Object.hasOwn(request, 'project_json'), false);
  t.reply(request, 'Versionskonflikt', false);
  await confirming;
  assert.equal(JSON.parse(field('project-json').value).schema_version, 1);
  assert.equal(field('project-candidate').hidden, true);
  await preview();
  confirming = t.click('project-apply'); request = t.outgoing.at(-1);
  t.reply(request, {project_json: JSON.stringify(v2), revision: target});
  await confirming;
  assert.equal(field('project-start-add').textContent, 'Anlage hinzufügen');
  assert.equal(field('project-migration-option').hidden, true);
  const saving = t.click('project-save');
  assert.equal(t.outgoing.at(-1).expected_revision, target);
  t.reply(t.outgoing.at(-1), {project_json: JSON.stringify(v2), revision: target});
  await saving;
});


for (const create of [false, true]) {
  test(`HA editor assigns ${create ? 'a new draft' : 'an existing'} power channel without device calls`, async () => {
    const t = editorSetup(), field = id => t.elements.get(id);
    const model = require('./project-model.js');
    const v1 = JSON.parse(fs.readFileSync(require('node:path').join(__dirname, '../examples/simple-project.json'), 'utf8'));
    const project = model.migrateProjectV1ToV2(v1);
    project.measurements = [];
    project.channels[0].phase = 'total';
    project.channels.push({...project.channels[0], id: 'phase_1', name: 'L1', phase: 'L1'});
    t.reply(t.outgoing.at(-1), {project_json: JSON.stringify(project), revision: 'measured-r1'});
    await Promise.resolve(); await Promise.resolve();
    const toolbar = field('project-view').children.find(e => e.className === 'project-toolbar');
    await toolbar.children[0].handlers.get('click')();
    assert.equal(field('project-measure-panel').hidden, false);
    assert.equal(field('measure-meter').value, 'meter_grid');
    assert.deepEqual(field('measure-channel').children.map(e => e.value), ['', 'power_grid', ':new']);
    field('measure-channel').value = create ? ':new' : 'power_grid';
    field('measure-channel').handlers.get('change')();
    assert.equal(field('measure-name-field').hidden, !create);
    if (create) {
      field('measure-name').value = 'Netz gesamt';
      field('measure-unit').value = 'W';
    }
    await field('project-measure-form').handlers.get('submit')({preventDefault() {}});
    assert.equal(field('project-measure-panel').hidden, true);
    assert.equal(t.outgoing.length, 1);
    const saving = t.click('project-save'), request = t.outgoing.at(-1);
    assert.equal(request.expected_revision, 'measured-r1');
    const saved = JSON.parse(request.project_json);
    const measurement = saved.measurements[0];
    assert.equal(measurement.node_id, 'main');
    assert.equal(measurement.role, 'grid');
    assert.equal(saved.channels.length, create ? 3 : 2);
    if (create) {
      const channel = saved.channels.find(c => c.id === measurement.channel_id);
      assert.deepEqual({name: channel.name, phase: channel.phase, unit: channel.unit, source: channel.source},
        {name: 'Netz gesamt', phase: 'total', unit: 'W', source: {kind: 'unconfigured'}});
    } else assert.equal(measurement.channel_id, 'power_grid');
    t.reply(request, {project_json: request.project_json, revision: 'measured-r2'}); await saving;
  });
}


test('source editor switches source kind and only persists the selected fields on save', async () => {
  const t = editorSetup(), field = id => t.elements.get(id);
  const model = require('./project-model.js');
  const v1 = JSON.parse(fs.readFileSync(require('node:path').join(__dirname, '../examples/simple-project.json'), 'utf8'));
  const project = model.migrateProjectV1ToV2(v1);
  project.channels[0].source = {kind: 'modbus', address: 0, function_code: 4, data_type: 's32', scale: 0.01};
  t.reply(t.outgoing.at(-1), {project_json: JSON.stringify(project), revision: 'source-r1'});
  await Promise.resolve(); await Promise.resolve();
  await t.click('tab-measurement');
  const row = field('project-view').children.find(e => e.className === 'project-row');
  const actions = row.children.find(e => e.className === 'project-toolbar');
  await actions.children[0].handlers.get('click')();
  assert.equal(field('project-source-panel').hidden, false);
  assert.equal(field('source-address').value, '0');
  assert.equal(field('source-modbus').disabled, false);
  field('source-kind').value = 'mqtt';
  field('source-kind').handlers.get('change')();
  assert.equal(field('source-modbus').disabled, true);
  assert.equal(field('source-mqtt').disabled, false);
  field('source-topic').value = ' synthetic/power ';
  field('source-path').value = 'power';
  await field('project-source-form').handlers.get('submit')({preventDefault() {}});
  assert.equal(field('project-source-panel').hidden, true);
  assert.equal(t.outgoing.length, 1);
  const saving = t.click('project-save'), request = t.outgoing.at(-1);
  assert.equal(request.expected_revision, 'source-r1');
  const saved = JSON.parse(request.project_json);
  assert.deepEqual(saved.measurements, project.measurements);
  assert.deepEqual(saved.channels[0], {...project.channels[0],
    source: {kind: 'mqtt', topic: ' synthetic/power ', json_path: 'power'}});
  t.reply(request, {project_json: request.project_json, revision: 'source-r2'});
  await saving;
});


const simulatedPower = {
  simulated: true, measurement_id: 'grid_primary', channel_id: 'power_grid',
  raw_unit: 'W', scale: 0.5, polarity: -1, kw: -1.25, source_kind: 'modbus',
};

test('measurement simulation bridge validates and forwards only its read-only request fields', async () => {
  const revision = 'a'.repeat(64);
  const t = setup(req => req.type.endsWith('/simulate_measurement')
    ? {...simulatedPower, revision: 'ignore', credentials: 'ignore'}
    : {revision, project_json: '{}'});
  const fields = {expected_revision: revision, measurement_id: 'grid_primary', raw_value: 2500, polarity: -1};
  await t.request('simulate_measurement', fields, 'early');
  assert.equal(t.calls.length, 0);
  await t.request('load', {}, 'load');
  for (const [i, invalid] of [{raw_value: '2500'}, {polarity: 0}, {raw_value: Infinity}].entries()) {
    await t.request('simulate_measurement', {...fields, ...invalid}, `bad-${i}`);
  }
  assert.equal(t.calls.length, 1);
  await t.request('simulate_measurement', {...fields, project_json: 'ignore'}, 'test');
  assert.deepEqual(JSON.parse(JSON.stringify(t.calls.at(-1))), {type: 'pohl_energy/project/simulate_measurement', ...fields});
  assert.deepEqual(JSON.parse(JSON.stringify(t.sent.at(-1).data.data)), simulatedPower);
  assert.equal(t.panel._revision, revision);
  t.panel.hass = {callWS: async () => ({...simulatedPower, simulated: false})};
  await t.request('simulate_measurement', fields, 'not-synthetic');
  assert.equal(t.sent.at(-1).data.ok, false);
});

test('measurement simulation uses the saved configuration and keeps the result out of project data', async () => {
  const t = editorSetup(), field = id => t.elements.get(id);
  const v1 = JSON.parse(fs.readFileSync(require('node:path').join(__dirname, '../examples/simple-project.json'), 'utf8'));
  const fixture = require('./project-model.js').migrateProjectV1ToV2(v1);
  fixture.channels[0].unit = 'W';
  fixture.channels[0].source = {kind: 'modbus', address: 0, function_code: 4, data_type: 's32', scale: 0.5};
  const revision = 'a'.repeat(64);
  t.reply(t.outgoing.at(-1), {project_json: JSON.stringify(fixture), revision});
  await Promise.resolve(); await Promise.resolve();
  await t.click('tab-measurement');
  const row = field('project-view').children.find(e => e.className === 'project-row');
  const action = row.children.find(e => e.className === 'project-toolbar').children.find(e => e.textContent === 'Mit Testwert prüfen');
  await action.handlers.get('click')();
  assert.equal(field('project-simulation-panel').hidden, false);
  const submit = () => field('project-simulation-form').handlers.get('submit')({preventDefault() {}});
  await submit();
  assert.equal(t.outgoing.length, 1);
  field('simulation-raw').value = '2500';
  field('simulation-polarity').value = '-1';
  const reading = submit(), request = t.outgoing.at(-1);
  assert.equal(request.operation, 'simulate_measurement');
  assert.equal(request.expected_revision, revision);
  assert.equal(request.raw_value, 2500);
  assert.equal(request.polarity, -1);
  t.reply(request, simulatedPower); await reading;
  assert.equal(field('simulation-raw').disabled, false);
  for (const id of ['simulation-registers', 'simulation-byte-order', 'simulation-word-order']) assert.equal(field(id).disabled, true);
  assert.equal(field('simulation-kw').textContent, 'Simuliert: -1,25 kW');
  assert.equal(field('simulation-direction').textContent, 'Einspeisung');
  assert.deepEqual(JSON.parse(field('project-json').value), fixture);
  field('simulation-raw').handlers.get('input')();
  assert.equal(field('simulation-result').hidden, true);
  const failed = submit();
  t.reply(t.outgoing.at(-1), 'Synthetic simulation failure', false); await failed;
  assert.equal(field('simulation-raw').disabled, false);
  for (const id of ['simulation-registers', 'simulation-byte-order', 'simulation-word-order']) assert.equal(field(id).disabled, true);
});


test('global save cannot report success while a source edit or unchecked JSON is pending', async () => {
  const t = editorSetup(), field = id => t.elements.get(id);
  const v1 = JSON.parse(fs.readFileSync(require('node:path').join(__dirname, '../examples/simple-project.json'), 'utf8'));
  const project = require('./project-model.js').migrateProjectV1ToV2(v1);
  project.channels[0].source = {kind: 'ha', entity_id: 'sensor.old_power'};
  t.reply(t.outgoing.at(-1), {project_json: JSON.stringify(project), revision: 'r1'});
  await Promise.resolve(); await Promise.resolve();
  await t.click('tab-measurement');
  const row = field('project-view').children.find(e => e.className === 'project-row');
  const actions = row.children.find(e => e.className === 'project-toolbar');
  await actions.children[0].handlers.get('click')();
  field('source-entity').value = 'sensor.new_power';
  await t.click('project-save');
  assert.equal(t.outgoing.length, 1);
  assert.match(field('project-error').textContent, /offene Bearbeitung/);
  assert.equal(field('source-entity').value, 'sensor.new_power');
  await t.click('project-source-cancel');
  field('project-json').value = JSON.stringify({...project, name: 'Pending JSON'});
  await t.click('project-save');
  assert.equal(t.outgoing.length, 1);
  assert.match(field('project-error').textContent, /prüfen und übernehmen/);
});
for (const version of [1, 2]) {
  for (const kind of ['modbus_tcp', 'modbus_tcp_rtu_gateway', 'modbus_rtu_usb', 'rtu_over_tcp', 'mqtt', 'ha', 'solarman']) {
    test(`device setup in format ${version} handles an explicit Unit-ID for ${kind}`, async () => {
      const t = editorSetup(), field = id => t.elements.get(id);
      const v1 = JSON.parse(fs.readFileSync(require('node:path').join(__dirname, '../examples/simple-project.json'), 'utf8'));
      const project = version === 2 ? require('./project-model.js').migrateProjectV1ToV2(v1) : v1;
      project.connections[0].kind = kind;
      t.reply(t.outgoing.at(-1), {project_json: JSON.stringify(project), revision: 'device-r1'});
      await Promise.resolve(); await Promise.resolve();
      await t.click('project-open-add');
      field('add-action').value = 'device';
      field('add-action').handlers.get('change')();
      field('add-name').value = 'Testmessgerät';
      field('add-device-kind').value = 'meter';
      field('add-device-connection').value = 'connection_main';
      field('add-device-connection').handlers.get('change')();
      const modbus = !['mqtt', 'ha', 'solarman'].includes(kind);
      assert.equal(field('add-unit-field').hidden, !modbus);
      assert.equal(field('add-unit').disabled, !modbus);
      assert.equal(field('add-unit').value, ''); // No inferred address.
      const submit = () => field('project-add-form').handlers.get('submit')({preventDefault() {}});
      if (modbus) {
        for (const invalid of ['0', '248', '1.5']) {
          field('add-unit').value = invalid;
          await submit();
          assert.equal(field('project-add-panel').hidden, false);
          assert.equal(field('add-unit').value, invalid);
          assert.equal(t.outgoing.length, 1);
        }
      }
      field('add-unit').value = '247';
      await submit();
      assert.equal(field('project-add-panel').hidden, true);
      assert.equal(field('add-unit').value, '');
      const saving = t.click('project-save'), request = t.outgoing.at(-1);
      const device = JSON.parse(request.project_json).devices.find(d => d.name === 'Testmessgerät');
      assert.equal(device.connection_id, 'connection_main');
      assert.equal(device.unit_id, modbus ? 247 : undefined);
      t.reply(request, {project_json: request.project_json, revision: 'device-r2'});
      await saving;
    });
  }
}

const simulatedRegisters = {...simulatedPower, kw: 1.25, registers: [15606, 65535], decoded_value: -2500,
  connection_id: 'connection_main', unit_id: 2, byte_order: 'little', word_order: 'little'};

test('register simulation bridge rejects ambiguous inputs and forwards only explicit read-only words', async () => {
  const revision = 'a'.repeat(64);
  const fields = {expected_revision: revision, measurement_id: 'grid_primary',
    registers: [15606, 65535], byte_order: 'little', word_order: 'little', polarity: -1};
  const t = setup(req => req.type.endsWith('/simulate_measurement')
    ? {...simulatedRegisters, credentials: 'ignore', revision: 'ignore'} : {revision, project_json: '{}'});
  await t.request('load', {}, 'load');
  for (const [i, invalid] of [{raw_value: 2500}, {registers: []}, {registers: [1, 2, 3]},
    {registers: [true]}, {registers: [65536]}, {registers: [-1]}, {registers: ['1']},
    {registers: [1.5]}, {registers: Array(2)}, {byte_order: ''}, {word_order: 'auto'}].entries()) {
    await t.request('simulate_measurement', {...fields, ...invalid}, `invalid-register-${i}`);
    assert.equal(t.sent.at(-1).data.ok, false);
  }
  await t.request('simulate_measurement', {expected_revision: revision, measurement_id: 'grid_primary',
    raw_value: 2500, polarity: -1, byte_order: 'big'}, 'ambiguous-raw');
  assert.equal(t.calls.length, 1);
  await t.request('simulate_measurement', {...fields, project_json: 'ignore', unit_id: 99}, 'registers');
  assert.deepEqual(JSON.parse(JSON.stringify(t.calls.at(-1))), {type: 'pohl_energy/project/simulate_measurement', ...fields});
  assert.deepEqual(JSON.parse(JSON.stringify(t.sent.at(-1).data.data)), simulatedRegisters);
  assert.equal(t.panel._revision, revision);
  for (const [i, invalid] of [{registers: [65535, 1]}, {decoded_value: Infinity}, {unit_id: 255},
    {source_kind: 'ha'}, {byte_order: 'big'}, {connection_id: '<script>'}].entries()) {
    t.panel.hass = {callWS: async () => ({...simulatedRegisters, ...invalid})};
    await t.request('simulate_measurement', fields, `bad-register-response-${i}`);
    assert.equal(t.sent.at(-1).data.ok, false);
  }
});

test('register form requires configured word count and explicit order, preserves raw mode and never changes project', async () => {
  const t = editorSetup(), field = id => t.elements.get(id);
  const v1 = JSON.parse(fs.readFileSync(require('node:path').join(__dirname, '../examples/simple-project.json'), 'utf8'));
  const fixture = require('./project-model.js').migrateProjectV1ToV2(v1);
  fixture.channels[0].unit = 'W';
  fixture.channels[0].source = {kind: 'modbus', address: 100, function_code: 4, data_type: 's32', scale: 0.5};
  t.reply(t.outgoing.at(-1), {project_json: JSON.stringify(fixture), revision: 'a'.repeat(64)});
  await Promise.resolve(); await Promise.resolve();
  await t.click('tab-measurement');
  const row = field('project-view').children.find(e => e.className === 'project-row');
  const action = row.children.find(e => e.className === 'project-toolbar').children.find(e => e.textContent === 'Mit Testwert prüfen');
  await action.handlers.get('click')();
  assert.equal(field('simulation-mode-field').hidden, false);
  assert.equal(field('simulation-mode').value, 'raw');
  assert.equal(field('simulation-registers').disabled, true);
  assert.equal(field('simulation-raw').disabled, false);
  field('simulation-mode').value = 'registers';
  field('simulation-mode').handlers.get('change')();
  assert.equal(field('simulation-raw').disabled, true);
  assert.equal(field('simulation-registers').disabled, false);
  assert.equal(field('simulation-byte-order').value, '');
  assert.match(field('simulation-register-label').textContent, /2 Werte/);
  field('simulation-polarity').value = '-1';
  const submit = () => field('project-simulation-form').handlers.get('submit')({preventDefault() {}});
  for (const words of ['', '65535', '65535, 65536', '65535, 1.5', '65535, 1e3']) {
    field('simulation-registers').value = words;
    await submit();
    assert.equal(t.outgoing.length, 1);
  }
  field('simulation-registers').value = '15606, 65535';
  await submit();
  assert.equal(t.outgoing.length, 1);
  field('simulation-byte-order').value = field('simulation-word-order').value = 'little';
  const pending = submit(), request = t.outgoing.at(-1);
  assert.deepEqual(JSON.parse(JSON.stringify(request.registers)), [15606, 65535]);
  assert.equal(request.raw_value, undefined);
  assert.equal(request.byte_order, 'little');
  assert.equal(request.word_order, 'little');
  t.reply(request, simulatedRegisters); await pending;
  assert.equal(field('simulation-raw').disabled, true);
  for (const id of ['simulation-registers', 'simulation-byte-order', 'simulation-word-order']) assert.equal(field(id).disabled, false);
  assert.equal(field('simulation-kw').textContent, 'Simuliert: 1,25 kW');
  assert.match(field('simulation-calculation').textContent, /Dekodierter Rohwert -2.500 W/);
  assert.equal(field('simulation-route').textContent, 'Simulierter Leseweg: connection_main · Unit-ID 2');
  assert.equal(field('simulation-route').hidden, false);
  assert.deepEqual(JSON.parse(field('project-json').value), fixture);
  field('simulation-registers').handlers.get('input')();
  assert.equal(field('simulation-result').hidden, true);
  const failed = submit();
  t.reply(t.outgoing.at(-1), 'Synthetic register failure', false); await failed;
  assert.equal(field('simulation-raw').disabled, true);
  for (const id of ['simulation-registers', 'simulation-byte-order', 'simulation-word-order']) assert.equal(field(id).disabled, false);
  field('simulation-mode').value = 'raw';
  field('simulation-mode').handlers.get('change')();
  assert.equal(field('simulation-byte-order').disabled, true);
  assert.equal(field('simulation-registers').disabled, true);
  assert.equal(field('simulation-raw').disabled, false);
});

test('register-answer options stay hidden for a non-Modbus measurement', async () => {
  const t = editorSetup(), field = id => t.elements.get(id);
  const v1 = JSON.parse(fs.readFileSync(require('node:path').join(__dirname, '../examples/simple-project.json'), 'utf8'));
  const fixture = require('./project-model.js').migrateProjectV1ToV2(v1);
  fixture.channels[0].source = {kind: 'ha', entity_id: 'sensor.synthetic_power'};
  t.reply(t.outgoing.at(-1), {project_json: JSON.stringify(fixture), revision: 'a'.repeat(64)});
  await Promise.resolve(); await Promise.resolve();
  await t.click('tab-measurement');
  const row = field('project-view').children.find(e => e.className === 'project-row');
  const action = row.children.find(e => e.className === 'project-toolbar').children.find(e => e.textContent === 'Mit Testwert prüfen');
  await action.handlers.get('click')();
  assert.equal(field('simulation-mode-field').hidden, true);
  assert.equal(field('simulation-register-field').hidden, true);
  assert.equal(field('simulation-registers').disabled, true);
  assert.equal(field('simulation-byte-order').disabled, true);
  assert.equal(field('simulation-word-order').disabled, true);
  assert.equal(field('simulation-raw').disabled, false);
});


async function historyEditor() {
  const t = editorSetup();
  const project = require('./project-model.js').migrateProjectV1ToV2(JSON.parse(fs.readFileSync(require('node:path').join(__dirname, '../examples/simple-project.json'), 'utf8')));
  const revision = 'a'.repeat(64);
  t.reply(t.outgoing.at(-1), {project_json: JSON.stringify(project), revision});
  await Promise.resolve(); await Promise.resolve();
  await t.click('section-tab-history');
  const field = id => t.elements.get(id);
  field('history-channel').value = project.measurements[0].id;
  field('history-start').value = '2026-12-01T00:00'; field('history-end').value = '2026-12-02T00:00';
  const submit = () => field('history-form').handlers.get('submit')({preventDefault() {}});
  const page = (request, samples, next_after = null) => ({schema_version: 1, project_id: project.id, revision, unit:'kW', time_basis:'recorded_at', samples, next_after});
  const sample = (request, record_id, power_kw, issues = []) => ({record_id, project_id:project.id, grid_id:request.grid_id, measurement_id:project.measurements[0].id, channel_id:request.channel_id, source_id:'<script>unsafe</script>',project_revision:revision,recorded_at:new Date(Date.parse(request.start)+60000).toISOString(), measured_at:null,received_at:null,power_kw,issues});
  return {...t, project, revision, field, submit, page, sample};
}
test('history tab performs no implicit prepare/read and only explicit preparation reports the matching project', async () => {
  const t = await historyEditor(), count = t.outgoing.length;
  assert.equal(t.outgoing.length, 1);
  assert.equal(t.field('history-panel').hidden, false);
  const preparing = t.click('history-prepare'), request = t.outgoing.at(-1);
  assert.equal(request.operation,'history_prepare'); assert.equal(request.expected_revision,t.revision);
  assert.equal(t.outgoing.length,count+1);
  t.reply(request,{project_id:t.project.id,revision:t.revision}); await preparing;
  assert.match(t.field('history-message').textContent,/keine Erfassung gestartet/);
});
test('history read retains missing values and negative signs, renders source as text and paginates explicitly', async () => {
  const t = await historyEditor();
  let loading = t.submit(), request = t.outgoing.at(-1);
  assert.equal(request.operation,'history_read'); assert.equal(request.limit,256); assert.equal(Object.hasOwn(request,'after'),false);
  const first=t.sample(request,'sample-1',-1.25), cursor={recorded_at:first.recorded_at,record_id:first.record_id};
  t.reply(request,t.page(request,[first],cursor)); await loading;
  assert.equal(t.field('history-rows').children[0].children[2].textContent,'-1,25');
  assert.equal(t.field('history-rows').children[0].children[4].textContent,'<script>unsafe</script>');
  loading=t.click('history-more'); request=t.outgoing.at(-1);
  assert.deepEqual(JSON.parse(JSON.stringify(request.after)),cursor);
  t.reply(request,t.page(request,[t.sample(request,'sample-2',null,['missing'])])); await loading;
  assert.equal(t.field('history-rows').children.length,2);
  assert.equal(t.field('history-rows').children[1].children[2].textContent,'Fehlt');
  assert.equal(t.field('history-more').hidden,true);
});
test('history rejects pending draft and discards an async answer after project adoption', async () => {
  const t=await historyEditor();
  t.field('project-name').value='Offene Namensänderung'; const before=t.outgoing.length;
  await t.submit(); assert.equal(t.outgoing.length,before); assert.match(t.field('history-error').textContent,/speichern/);
  t.field('project-name').value=t.project.name;
  const loading=t.submit(), request=t.outgoing.at(-1);
  t.field('project-name').value='Neuer Entwurf'; await t.click('project-rename');
  t.reply(request,t.page(request,[t.sample(request,'sample-1',42)])); await loading;
  assert.equal(t.field('history-results').hidden,true); assert.equal(t.field('history-rows').children.length,0);
});
test('history bounds display to 512 samples and clears pagination on filter changes', async () => {
  const t=await historyEditor();
  for(let page=0;page<2;page++) {
    const loading=page ? t.click('history-more') : t.submit(), request=t.outgoing.at(-1);
    const samples=Array.from({length:256},(_,i)=>t.sample(request,'sample-'+(page*256+i),i));
    const last=samples.at(-1);
    t.reply(request,t.page(request,samples,{recorded_at:last.recorded_at,record_id:last.record_id})); await loading;
  }
  assert.equal(t.field('history-rows').children.length,512); assert.equal(t.field('history-more').hidden,true);
  assert.match(t.field('history-message').textContent,/512 begrenzt/);
  t.field('history-start').handlers.get('change')();
  assert.equal(t.field('history-results').hidden,true); assert.equal(t.field('history-rows').children.length,0);
});


test('history chart keeps opposite extreme finite powers and zero at finite coordinates with compact labels', async () => {
  const t = await historyEditor(), loading = t.submit(), request = t.outgoing.at(-1);
  t.reply(request, t.page(request, [-1e308, 0, 1e308].map((value, i) => t.sample(request, 'extreme-' + i, value))));
  await loading;
  const svg = t.field('history-chart').children[0];
  const circles = svg.children.filter(child => child.tagName === 'circle');
  assert.equal(circles.length, 3);
  for (const node of svg.children) {
    for (const key of ['cx', 'cy', 'x', 'y', 'x1', 'x2', 'y1', 'y2']) {
      if (node.attributes?.[key] !== undefined) assert.ok(Number.isFinite(Number(node.attributes[key])), key + '=' + node.attributes[key]);
    }
  }
  assert.deepEqual(circles.map(c => Number(c.attributes.cy)), [205, 117.5, 30]);
  const labels = svg.children.filter(child => child.tagName === 'text').map(child => child.textContent);
  assert.ok(labels.includes('-1E308')); assert.ok(labels.includes('1E308'));
  assert.equal(t.field('history-rows').children[0].children[2].textContent, '-1E308');
});
