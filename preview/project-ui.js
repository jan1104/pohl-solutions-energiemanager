/* Standalone offline project editor. Rendering uses textContent exclusively. */
(function () {
  'use strict';
  const M = window.PohlProjectModel, examples = window.PohlProjectExamples;
  const embedded = new URLSearchParams(window.location.search).get('ha') === '1' && window.parent !== window;
  const $ = id => document.getElementById(id), storageKey = 'pohl-energy-project-v1';
  let project, candidate = null, candidateRevision, baseRevision, savedText, migrationPreview, view = 'electrical';
  let measurementGrid, sourceChannel, simulationMeasurement, meterChoices = [];
  let initialLoadPending = false, systemBusy = false, systemLoaded = false, addPanelOpen = false;
  function initialControls(disabled) {
    document.querySelectorAll('button,input,select,textarea').forEach(control => { control.disabled = disabled; });
    // Backend diagnostics remain reachable even if loading the project fails.
    ['section-tab-project', 'section-tab-system', 'section-tab-history', 'system-open-project'].forEach(id => { $(id).disabled = false; });
    $('system-refresh').disabled = !embedded || systemBusy;
    if (!disabled) {
      $('project-object-rename').disabled = !$('project-object').value;
      // Restore mode-specific required controls after the global busy lock.
      if (simulationMeasurement) renderSimulationFields();
    }
  }
  let requestCounter = 0; const pending = new Map();
  function haRequest(operation, fields = {}) {
    return new Promise((resolve, reject) => {
      const id = `project-${Date.now()}-${++requestCounter}`;
      const timer = setTimeout(() => { pending.delete(id); reject(new Error(operation === 'system' ? 'Home Assistant antwortet nicht auf die Statusanfrage. Bitte erneut versuchen.' : 'Home Assistant antwortet nicht. Ihr Entwurf bleibt erhalten.')); }, 18000);
      pending.set(id, {resolve, reject, timer});
      window.parent.postMessage({type: 'pohl-energy-request', id, operation, ...fields}, window.location.origin);
    });
  }
  if (embedded) window.addEventListener('message', event => {
    if (event.origin !== window.location.origin || event.source !== window.parent || !event.data || typeof event.data !== 'object') return;
    const msg = event.data;
    if (msg.type === 'pohl-energy-theme' && msg.colors && typeof msg.colors === 'object') {
      const mapping = {'primary-color': '--teal', 'primary-background-color': '--bg', 'card-background-color': '--white', 'primary-text-color': '--ink', 'secondary-text-color': '--muted', 'divider-color': '--line'};
      for (const [key, value] of Object.entries(msg.colors)) if (mapping[key] && typeof value === 'string' && value.length < 150 && !/[;{}]|url\(/i.test(value)) document.documentElement.style.setProperty(mapping[key], value);
      return;
    }
    if (msg.type !== 'pohl-energy-response' || typeof msg.id !== 'string' || !pending.has(msg.id)) return;
    const task = pending.get(msg.id); pending.delete(msg.id); clearTimeout(task.timer);
    if (msg.ok === true) task.resolve(msg.data); else task.reject(new Error(typeof msg.error === 'string' ? msg.error : 'Projektanfrage fehlgeschlagen.'));
  });
  const labels = {gateway: 'Gateway', meter: 'Messgerät', pv_inverter: 'PV-Wechselrichter', hybrid_inverter: 'Hybrid-Wechselrichter', storage_inverter: 'Speicher-Wechselrichter', battery: 'Batterie', ev_charger: 'Ladestation', heater: 'Heizstab', grid: 'Netzanschluss', branch: 'Zweig', pv_generation: 'PV-Erzeugung', battery_power: 'Batterieleistung', consumer: 'Einzelverbraucher', load: 'Verbrauch'};
  const groups = ['plants', 'grids', 'areas', 'nodes', 'connections', 'devices', 'channels', 'measurements'];
  const groupLabels = {plants: 'Anlage', grids: 'Netzanschluss', areas: 'Bereich', nodes: 'Anschlussknoten', connections: 'Verbindung', devices: 'Gerät', channels: 'Messkanal', measurements: 'Messstelle'};
  function el(tag, text, cls) { const n = document.createElement(tag); if (text !== undefined) n.textContent = text; if (cls) n.className = cls; return n; }
  function renderSystem(data) {
    // The HA wrapper validates and limits this read-only response before forwarding it.
    if (!data || data.planning_only !== true || typeof data.product_version !== 'string' || !data.database || data.database.backend !== 'sqlite' || !Array.isArray(data.modules)) throw new Error('Der Systemstatus ist unvollständig. Bitte die Integration aktualisieren und erneut versuchen.');
    $('system-version').textContent = data.product_version;
    $('system-database').textContent = 'SQLite';
    $('system-schema').textContent = `Speicherformat ${data.database.schema_version}`;
    const storage = data.modules.find(module => module.id === 'storage');
    $('system-persisted').textContent = storage && storage.status !== 'ready' ? 'Derzeit nicht prüfbar' : data.database.project_persisted ? 'Gespeichert' : 'Noch kein Projekt gespeichert';
    const migrations = {not_needed: 'Keine Übernahme älterer Projektdaten erforderlich.', migrated_legacy: 'Vorhandene Projektdaten wurden in die SQLite-Projektablage übernommen.', sqlite_existing: 'Die vorhandene SQLite-Projektablage wird weiterverwendet.'};
    const migration = migrations[data.database.migration_status];
    $('system-migration').hidden = !migration;
    $('system-migration').textContent = migration ? migration + (data.database.legacy_retained ? ' Die bisherige Projektdatei bleibt erhalten.' : '') : '';
    const target = $('system-modules'); target.replaceChildren();
    const statuses = {ready: 'Verfügbar', blocked: 'Voraussetzung fehlt', disabled: 'Deaktiviert', failed: 'Fehler'};
    if (!data.modules.length) target.append(el('p', 'Das Backend meldet derzeit keine Module.', 'project-muted'));
    data.modules.forEach(module => {
      const row = el('article', undefined, 'system-module-row'), title = el('div', undefined, 'system-module-title');
      title.append(el('h3', module.name), el('span', statuses[module.status] || 'Unbekannter Status', `system-module-badge system-module-${module.status}`));
      row.append(title, el('p', `Version ${module.version}`, 'project-muted'));
      if (module.reasons.length) { const list = el('ul'); module.reasons.forEach(reason => list.append(el('li', reason))); row.append(list); }
      target.append(row);
    });
    $('system-planning-note').textContent = 'Konfiguration und Planung. Es werden keine Geräteschaltbefehle gesendet.';
    $('system-details').hidden = false; systemLoaded = true;
  }
  async function refreshSystem() {
    if (!embedded) { $('system-message').textContent = 'Der echte Systemstatus ist nur innerhalb von Home Assistant verfügbar. Es wird kein Datenbank- oder Modulstatus simuliert.'; return; }
    if (systemBusy) return;
    systemBusy = true; $('system-refresh').disabled = true; $('system-error').hidden = true; $('system-message').textContent = 'Systemstatus wird aus Home Assistant geladen …';
    try {
      renderSystem(await haRequest('system'));
      $('system-message').textContent = `Status aktualisiert um ${new Date().toLocaleTimeString('de-DE', {hour: '2-digit', minute: '2-digit'})}.`;
    } catch (err) {
      $('system-error').textContent = `Systemstatus nicht aktualisiert: ${err.message}`; $('system-error').hidden = false;
      $('system-message').textContent = systemLoaded ? 'Die angezeigten Angaben stammen vom letzten erfolgreichen Abruf. Bitte erneut versuchen.' : 'Noch kein bestätigter Systemstatus verfügbar. Bitte erneut versuchen.';
    } finally { systemBusy = false; $('system-refresh').disabled = false; }
  }
  const sections = ['project', 'system', 'history'];
  function openSection(section, loadStatus = true) {
    for (const key of sections) {
      $(key + '-panel').hidden = key !== section;
      const button = $('section-tab-' + key), active = key === section;
      button.setAttribute('aria-selected', String(active)); button.tabIndex = active ? 0 : -1;
    }
    if (section === 'history') refreshHistoryAccess();
    if (section === 'system' && loadStatus && !systemLoaded) return refreshSystem();
  }
  sections.forEach((key, index) => {
    const button = $('section-tab-' + key);
    button.addEventListener('click', () => openSection(key));
    button.addEventListener('keydown', event => {
      if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
      event.preventDefault();
      const next = event.key === 'Home' ? sections[0] : event.key === 'End' ? sections.at(-1) : sections[(index + (event.key === 'ArrowRight' ? 1 : -1) + sections.length) % sections.length];
      openSection(next); $('section-tab-' + next).focus();
    });
  });
  $('system-open-project').addEventListener('click', () => { openSection('project'); $('section-tab-project').focus(); });
  $('system-refresh').addEventListener('click', refreshSystem);
  $('system-refresh').disabled = !embedded;
  if (embedded) $('system-mode-note').textContent = 'Status Ihrer Home-Assistant-Installation.';

  const HISTORY_MAX = 512;
  let historyBusy = false, historyEpoch = 0, historySamples = [], historyCursor = null, historyQuery = null;
  function invalidateHistory() {
    historyEpoch++; historySamples = []; historyCursor = historyQuery = null;
    $('history-results').hidden = $('history-more').hidden = true;
    $('history-rows').replaceChildren(); $('history-chart').replaceChildren();
    $('history-message').textContent = 'Noch keine Werte für diesen Projektstand geladen.';
  }
  function historySaved() {
    return embedded && !initialLoadPending && Boolean(project && savedText && baseRevision) && !candidate &&
      !addPanelOpen && !measurementGrid && !sourceChannel && exportDraft(project) === savedText &&
      $('project-json').value === savedText && $('project-name').value === project.name;
  }
  function requireHistorySaved() {
    if (!historySaved()) throw new Error(embedded ? 'Bitte offene Bearbeitungen übernehmen und das Projekt speichern.' : 'Die Messhistorie ist nur in Home Assistant verfügbar.');
  }
  function refreshHistoryAccess() {
    const prior = $('history-channel').value;
    $('history-channel').replaceChildren(new Option('Bitte wählen', ''));
    for (const m of project?.measurements || []) {
      const node = byId('nodes', m.node_id), channel = byId('channels', m.channel_id), grid = byId('grids', node.grid_id);
      if (channel.quantity === 'active_power' && ['W', 'kW'].includes(channel.unit)) $('history-channel').append(new Option(grid.name + ' · ' + m.name + ' · ' + channel.name, m.id));
    }
    if ([...$('history-channel').options].some(o => o.value === prior)) $('history-channel').value = prior;
    if (historyQuery && historyQuery.expected_revision !== baseRevision) invalidateHistory();
    const available = historySaved();
    $('history-access').textContent = !embedded ? 'Nur in Home Assistant verfügbar. In dieser Vorschau gibt es keine Messhistorie.' : !available ? 'Zuerst Änderungen im Projekt übernehmen und speichern.' : 'Gespeicherter Projektstand. Die Auswahl lädt ausschließlich vorhandene Aufzeichnungen.';
    for (const id of ['history-prepare', 'history-load', 'history-channel', 'history-start', 'history-end']) $(id).disabled = !available || historyBusy;
    $('history-more').disabled = !available || historyBusy;
    if (!available && historySamples.length) invalidateHistory();
  }
  const historyLocal = date => {
    const pad = n => String(n).padStart(2, '0');
    return date.getFullYear() + '-' + pad(date.getMonth() + 1) + '-' + pad(date.getDate()) + 'T' + pad(date.getHours()) + ':' + pad(date.getMinutes());
  };
  const historyNow = new Date();
  $('history-start').value = historyLocal(new Date(historyNow.getTime() - 86400000));
  $('history-end').value = historyLocal(historyNow);
  function historyFields() {
    const m = byId('measurements', $('history-channel').value);
    if (!m) throw new Error('Bitte einen Messkanal auswählen.');
    const start = new Date($('history-start').value), end = new Date($('history-end').value);
    if (!Number.isFinite(start.getTime()) || !Number.isFinite(end.getTime()) || historyLocal(start) !== $('history-start').value || historyLocal(end) !== $('history-end').value || start >= end) throw new Error('Bitte einen gültigen Zeitraum mit Ende nach Beginn angeben.');
    return {expected_revision: baseRevision, grid_id: byId('nodes', m.node_id).grid_id, channel_id: m.channel_id, start: start.toISOString(), end: end.toISOString(), limit: 256};
  }
  function historyTime(value) { return value == null ? '—' : new Date(value).toLocaleString('de-DE', {timeZoneName: 'short'}); }
  const historyPower = value => value.toLocaleString('de-DE', Math.abs(value) >= 1e6 ? {notation: 'scientific', maximumFractionDigits: 3} : {maximumFractionDigits: 6});
  function renderHistory() {
    const rows = $('history-rows'); rows.replaceChildren();
    for (const sample of historySamples) {
      const row = el('tr');
      for (const text of [historyTime(sample.recorded_at), historyTime(sample.measured_at), sample.power_kw === null ? 'Fehlt' : historyPower(sample.power_kw), sample.issues.length ? sample.issues.join(' · ') : 'Ohne gemeldete Hinweise', sample.source_id]) row.append(el('td', text));
      const detail = el('details'), summary = el('summary', 'Details');
      detail.append(summary, el('p', 'Empfangen: ' + historyTime(sample.received_at)), el('p', 'Aufzeichnung: ' + sample.record_id), el('p', 'Projektstand: ' + sample.project_revision));
      row.children[4].append(detail); rows.append(row);
    }
    const target = $('history-chart'); target.replaceChildren();
    const points = historySamples.filter(s => s.power_kw !== null);
    if (points.length) {
      const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
      svg.setAttribute('viewBox', '0 0 760 250'); svg.setAttribute('role', 'img'); svg.setAttribute('aria-label', 'Einzelne Leistungswerte in Kilowatt nach Aufzeichnungszeit. Die Tabelle enthält alle Werte und Qualitätshinweise.');
      const add = (tag, attrs, text) => { const n = document.createElementNS('http://www.w3.org/2000/svg', tag); for (const [k,v] of Object.entries(attrs)) n.setAttribute(k, String(v)); if (text !== undefined) n.textContent = text; svg.append(n); return n; };
      const start = Date.parse(historyQuery.start), end = Date.parse(historyQuery.end);
      let low = Math.min(0, ...points.map(p => p.power_kw)), high = Math.max(0, ...points.map(p => p.power_kw));
      if (high === low) { low -= 1; high += 1; }
      // Normalize before subtraction: two finite endpoints may have an infinite difference.
      const maxAbs = Math.max(Math.abs(low), Math.abs(high));
      const lowNormalized = low / maxAbs, rangeNormalized = high / maxAbs - lowNormalized;
      const y = value => 205 - (value / maxAbs - lowNormalized) / rangeNormalized * 175;
      for (const value of [low, low / 2 + high / 2, high]) {
        add('line', {x1:70,x2:735,y1:y(value),y2:y(value),stroke:'var(--line)'});
        add('text', {x:62,y:y(value)+4,'text-anchor':'end',fill:'var(--muted)','font-size':11}, historyPower(value));
      }
      add('text', {x:15,y:17,fill:'var(--muted)','font-size':11}, 'kW');
      add('text', {x:70,y:235,fill:'var(--muted)','font-size':11}, historyTime(historyQuery.start));
      add('text', {x:735,y:235,'text-anchor':'end',fill:'var(--muted)','font-size':11}, historyTime(historyQuery.end));
      for (const point of points) {
        const circle = add('circle', {cx:70+(Date.parse(point.recorded_at)-start)/(end-start)*665,cy:y(point.power_kw),r:3,fill:'var(--teal)'});
        const title = document.createElementNS('http://www.w3.org/2000/svg', 'title'); title.textContent = historyTime(point.recorded_at) + ': ' + historyPower(point.power_kw) + ' kW'; circle.append(title);
      }
      target.append(svg);
    } else target.append(el('p', historySamples.length ? 'Für diese Aufzeichnungen fehlt ein Leistungswert.' : 'Keine Aufzeichnungen im gewählten Zeitraum.', 'project-muted'));
    $('history-results').hidden = !historySamples.length;
    $('history-more').hidden = !historyCursor || historySamples.length >= HISTORY_MAX;
    $('history-message').textContent = historySamples.length ? historySamples.length + ' Aufzeichnungen angezeigt.' + (historySamples.length >= HISTORY_MAX && historyCursor ? ' Anzeige auf 512 begrenzt. Bitte Zeitraum eingrenzen.' : historyCursor ? ' Weitere Aufzeichnungen können vorhanden sein.' : ' Alle Ergebnisse geladen.') : 'Keine Aufzeichnungen im gewählten Zeitraum. Eine vorbereitete Ablage allein erfasst keine Werte.';
  }
  function checkHistoryPage(data, query) {
    const date = value => typeof value === 'string' && /(?:Z|[+-]\d\d:\d\d)$/.test(value) && Number.isFinite(Date.parse(value));
    if (!data || data.schema_version !== 1 || data.project_id !== project.id || data.revision !== query.expected_revision || data.unit !== 'kW' || data.time_basis !== 'recorded_at' || !Array.isArray(data.samples) || data.samples.length > query.limit) throw new Error('Historienantwort passt nicht zum Projekt oder Zeitraum.');
    const ids = new Set();
    for (const row of data.samples) {
      if (!row || typeof row.record_id !== 'string' || ids.has(row.record_id) || row.project_id !== project.id || row.grid_id !== query.grid_id || row.channel_id !== query.channel_id || !date(row.recorded_at) || Date.parse(row.recorded_at) < Date.parse(query.start) || Date.parse(row.recorded_at) >= Date.parse(query.end) || (row.power_kw !== null && !Number.isFinite(row.power_kw)) || ![row.measured_at,row.received_at].every(t => t === null || date(t)) || !Array.isArray(row.issues) || !row.issues.every(i => typeof i === 'string') || !['measurement_id','source_id','project_revision'].every(k => typeof row[k] === 'string')) throw new Error('Historienantwort enthält ungültige Aufzeichnungen.');
      ids.add(row.record_id);
    }
    if (data.next_after !== null && (!data.next_after || !date(data.next_after.recorded_at) || typeof data.next_after.record_id !== 'string' || !data.samples.length || data.next_after.record_id !== data.samples.at(-1).record_id || data.next_after.recorded_at !== data.samples.at(-1).recorded_at)) throw new Error('Die nächste Ergebnisseite ist ungültig.');
  }
  async function historyAction(more = false, prepare = false) {
    if (historyBusy) return;
    let epoch, snapshot;
    try {
      requireHistorySaved();
      const query = prepare ? {expected_revision: baseRevision} : historyFields();
      if (more && (!historyCursor || !historyQuery || JSON.stringify(query) !== JSON.stringify(historyQuery) || historySamples.length >= HISTORY_MAX)) throw new Error('Bitte den gewählten Zeitraum neu laden.');
      epoch = historyEpoch; snapshot = exportDraft(project);
      const id = project.id;
      historyBusy = true; refreshHistoryAccess(); $('history-error').hidden = true;
      $('history-message').textContent = prepare ? 'Ablage wird vorbereitet …' : 'Aufzeichnungen werden geladen …';
      const data = await haRequest(prepare ? 'history_prepare' : 'history_read', {...query, ...(more ? {after: historyCursor} : {})});
      if (epoch !== historyEpoch || project.id !== id || baseRevision !== query.expected_revision || !historySaved() || exportDraft(project) !== snapshot || (!prepare && JSON.stringify(historyFields()) !== JSON.stringify(query))) {
        invalidateHistory(); $('history-message').textContent = 'Projekt oder Auswahl geändert. Antwort verworfen; bitte erneut laden.'; return;
      }
      if (prepare) {
        if (!data || data.project_id !== id || data.revision !== query.expected_revision) throw new Error('Vorbereitung konnte nicht bestätigt werden.');
        $('history-message').textContent = 'Ablage vorbereitet. Es wurde keine Erfassung gestartet.';
      } else {
        checkHistoryPage(data, query);
        const prior = more ? historySamples : [];
        if (data.samples.some(row => prior.some(old => old.record_id === row.record_id))) throw new Error('Doppelte Aufzeichnungen in der nächsten Seite. Bitte neu laden.');
        historySamples = [...prior, ...data.samples].slice(0, HISTORY_MAX); historyCursor = data.next_after; historyQuery = query;
        renderHistory();
      }
    } catch (err) {
      if (epoch !== undefined && epoch !== historyEpoch) return;
      $('history-error').textContent = err.message; $('history-error').hidden = false;
      $('history-message').textContent = historySamples.length ? 'Abruf fehlgeschlagen. Die bisherigen Ergebnisse bleiben sichtbar.' : 'Keine bestätigten Werte geladen.';
    } finally { historyBusy = false; refreshHistoryAccess(); }
  }
  $('history-prepare').addEventListener('click', () => historyAction(false, true));
  $('history-form').addEventListener('submit', event => { event.preventDefault(); return historyAction(); });
  $('history-more').addEventListener('click', () => historyAction(true));
  for (const id of ['history-channel','history-start','history-end']) $(id).addEventListener('change', () => { invalidateHistory(); });

  function message(text) { $('project-message').textContent = text; $('project-error').hidden = true; }
  function guard(fn) { return async function (...args) { try { await fn(...args); } catch (err) { $('project-error').textContent = `Nicht übernommen: ${err.message}`; $('project-error').hidden = false; $('project-message').textContent = ''; } }; }
  function warningList(target, warnings) {
    target.replaceChildren(); if (!warnings.length) { target.append(el('p', 'Keine zusätzlichen Hinweise aus der Strukturprüfung.', 'project-muted')); return; }
    const list = el('ul'); warnings.forEach(w => list.append(el('li', w))); target.append(list);
  }
  const isV2 = value => value?.schema_version === 2;
  const validate = value => isV2(value) ? M.validateProjectV2(value) : M.validateProject(value);
  const exportDraft = value => isV2(value) ? JSON.stringify(M.validateProjectV2(value)) : M.exportProjectJson(value);
  function ensureGuidedEditorClosed() {
    if (addPanelOpen || measurementGrid || sourceChannel) {
      throw new Error('Bitte die offene Bearbeitung zuerst übernehmen oder schließen.');
    }
  }
  function stage(value, origin, revision, migration) {
    ensureGuidedEditorClosed();
    if (embedded && !migration && revision === undefined && value.schema_version !== project.schema_version) {
      throw new Error('Das Importformat muss zum gespeicherten Projekt passen.');
    }
    const checked = validate(value), summary = M.projectSummary(checked);
    candidate = checked;
    candidateRevision = revision;
    migrationPreview = migration;
    $('project-candidate').hidden = false;
    $('candidate-heading').textContent = migration ? 'Anlagenstruktur übernehmen?' : 'Änderungen übernehmen?';
    $('candidate-migration-note').hidden = !migration;
    $('project-apply').textContent = migration ? 'Umstellen und speichern' : 'Übernehmen';
    $('candidate-summary').textContent = `${origin}: „${checked.name}“ · ${isV2(checked) ? `${summary.counts.plants} Anlagen · ` : ''}${summary.counts.grids} Netzanschlüsse · ${summary.counts.devices} Geräte · ${summary.counts.measurements} Bilanzmessungen. Noch nicht übernommen.`;
    warningList($('candidate-warnings'), summary.warnings); $('project-json').value = exportDraft(checked);
    message('Vorschau geprüft. Bitte prüfen und ausdrücklich übernehmen.');
    $('project-apply').focus();
  }
  function clearCandidate() {
    candidate = null;
    candidateRevision = migrationPreview = undefined;
    $('project-candidate').hidden = true;
  }
  function accept(value, note, revision) {
    project = validate(value);
    invalidateHistory();
    addPanelOpen = false;
    measurementGrid = sourceChannel = simulationMeasurement = undefined;
    if (revision !== undefined) {
      baseRevision = revision;
      savedText = exportDraft(project);
    }
    clearCandidate();
    render(); message(note);
  }
  async function exclusiveProjectRequest(operation, fields) {
    initialControls(true);
    try {
      return await haRequest(operation, fields);
    } finally {
      initialControls(false);
      renderAddForm();
    }
  }
  $('project-migration-preview').addEventListener('click', guard(async () => {
    if (!embedded || isV2(project) || !savedText) throw new Error('Kein gespeichertes Projekt zur Umstellung vorhanden.');
    if (candidate || addPanelOpen || measurementGrid || sourceChannel || simulationMeasurement || exportDraft(project) !== savedText || $('project-json').value !== savedText || $('project-name').value !== project.name) {
      throw new Error('Bitte offene Bearbeitungen zuerst abschließen und den Projektentwurf speichern.');
    }
    const data = await exclusiveProjectRequest('migration_preview', {expected_revision: baseRevision});
    const draft = M.loadProjectDocument(data.project_json);
    if (!isV2(draft) || data.revision !== baseRevision || !Number.isSafeInteger(data.source_revision) || data.source_revision < 1) {
      throw new Error('Die Umstellungsvorschau ist unvollständig. Bitte den gespeicherten Stand neu laden.');
    }
    stage(draft, 'Geplante Anlagenstruktur', undefined, data);
  }));
  function currentArea() { return $('project-area').value; }
  function devicesForArea() { return project.devices.filter(d => !currentArea() || d.area_id === currentArea()); }
  function chip(text) { return el('span', text, 'project-chip'); }
  function byId(group, id) { return (project[group] || []).find(v => v.id === id); }
  function path(container, parts) { const p = el('div', undefined, 'project-path'); parts.forEach(s => p.append(el('span', s))); container.append(p); }
  function gridMeasurement(gridId) {
    return project.measurements.find(m => m.role === 'grid' && byId('nodes', m.node_id).grid_id === gridId);
  }
  function measurementButton(grid) {
    const button = el('button', 'Netzmessung zuordnen', 'button secondary');
    button.type = 'button';
    button.setAttribute('aria-label', `Netzmessung für ${grid.name} zuordnen`);
    button.addEventListener('click', guard(() => openMeasurement(grid.id)));
    return button;
  }
  function renderElectrical(target) {
    const area = byId('areas', currentArea()); const grids = project.grids.filter(g => !area || g.id === area.grid_id);
    function renderNode(node) {
      const item = el('li'); item.append(el('span', node.name, 'project-node-title'));
      const devices = devicesForArea().filter(d => d.node_id === node.id && d.kind !== 'battery');
      for (const d of devices) {
        const row = el('div', undefined, 'project-row'); row.append(el('strong', d.name), el('br'), chip(labels[d.kind]), chip(byId('areas', d.area_id).name));
        if (d.phases) row.append(chip(`${d.phases}-phasig`));
        const batteries = project.devices.filter(b => b.kind === 'battery' && b.parent_id === d.id);
        batteries.forEach(b => row.append(el('p', `↳ ${b.name}${b.capacity_kwh != null ? ` · ${b.capacity_kwh} kWh` : ' · Kapazität offen'}${currentArea() && b.area_id !== currentArea() ? ` · ${byId('areas', b.area_id).name}` : ''}`)));
        item.append(row);
      }
      // A filtered area may contain batteries whose WR belongs to another area.
      devicesForArea().filter(d => d.node_id === node.id && d.kind === 'battery' && currentArea() && byId('devices', d.parent_id).area_id !== currentArea()).forEach(b => item.append(el('p', `${b.name} → zugehöriger WR: ${byId('devices', b.parent_id).name}`, 'project-muted')));
      const children = project.nodes.filter(n => n.parent_id === node.id); if (children.length) { const list = el('ul', undefined, 'project-tree'); children.forEach(n => list.append(renderNode(n))); item.append(list); }
      return item;
    }
    if (isV2(project) && !area) {
      for (const plant of project.plants.filter(p => !p.grid_ids.length)) {
        const row = el('article', undefined, 'project-row');
        row.append(el('strong', plant.name), chip('Netzanschluss offen'));
        target.append(row);
      }
    }
    grids.forEach(g => {
      target.append(el('h2', g.name));
      const root = project.nodes.find(n => n.grid_id === g.id && n.parent_id === null);
      if (isV2(project)) {
        const owners = project.plants.filter(p => p.grid_ids.includes(g.id));
        target.append(el('p', owners.map(p => p.name).join(' · '), 'project-muted'));
        const details = [root.location, root.fuse_a && `${root.fuse_a} A`, root.phases && `${root.phases} ${root.phases === 1 ? 'Phase' : 'Phasen'}`].filter(Boolean);
        if (details.length) target.append(el('p', details.join(' · '), 'project-muted'));
        if (root.description) target.append(el('p', root.description, 'project-muted'));
        const measurement = gridMeasurement(g.id);
        if (!measurement) {
          const actions = el('div', undefined, 'project-toolbar');
          actions.append(measurementButton(g));
          target.append(actions);
        } else if (byId('channels', measurement.channel_id).source.kind === 'unconfigured') {
          target.append(chip('Messquelle offen'));
        }
      }
      const tree = el('ul', undefined, 'project-tree');
      tree.append(renderNode(root)); target.append(tree);
    });
    if (!grids.length) target.append(el('p', 'Noch kein Netzanschluss angelegt.'));
  }
  function renderCommunication(target) {
    target.append(el('h2', 'Verbindung und Herkunft'), el('p', 'Pfeile zeigen vom Gerät über mögliche Gateways zur Verbindung. Dies ist kein elektrischer Energiefluss.', 'project-muted'));
    devicesForArea().forEach(d => {
      const row = el('article', undefined, 'project-row'); row.append(el('strong', d.name), chip(labels[d.kind]));
      const parts = []; const seen = new Set(); let at = d, connection;
      while (at && !seen.has(at.id)) { seen.add(at.id); parts.push(`${at.name}${at.unit_id != null ? ` (Unit-ID ${at.unit_id})` : ''}`); if (at.connection_id) connection = byId('connections', at.connection_id); at = byId('devices', at.via_device_id); }
      parts.push(connection ? `${connection.name} · ${connection.kind}` : 'Verbindung noch offen'); path(row, parts);
      if (connection) row.append(el('p', connection.host ? `${connection.host}${connection.port ? `:${connection.port}` : ''}` : connection.serial_port || 'Endpunkt noch nicht angegeben'));
      row.append(el('p', `Fähigkeiten: ${d.capabilities?.length ? d.capabilities.map(c => ({measure: 'Messen', switch: 'Ein/Aus', set_power: 'Leistungsvorgabe'}[c])).join(', ') : 'noch nicht bestätigt'}`));
      if (d.kind === 'battery') row.append(el('p', `Elektrisch zugehöriger WR: ${byId('devices', d.parent_id).name}`)); target.append(row);
    });
  }
  function renderMeasurements(target) {
    target.append(el('h2', 'Messort und Datenquelle'), el('p', 'Bei Bereichsauswahl werden Messstellen des zugehörigen Netzanschlusses angezeigt. Die Quelle kann in einem anderen Bereich liegen. Enthaltene Geräte werden nicht zusätzlich zur Zweigmessung summiert.', 'project-muted'));
    const area = byId('areas', currentArea());
    if (isV2(project)) {
      for (const grid of project.grids.filter(g => (!area || g.id === area.grid_id) && !gridMeasurement(g.id))) {
        const row = el('article', undefined, 'project-row');
        row.append(el('strong', grid.name), el('p', 'Netzmessung offen'), measurementButton(grid));
        target.append(row);
      }
    }
    // Measurements belong to electrical nodes, not necessarily to the source device area.
    const measurements = project.measurements.filter(m => !area || byId('nodes', m.node_id).grid_id === area.grid_id);
    measurements.forEach(m => {
      const row = el('article', undefined, 'project-row'), channel = byId('channels', m.channel_id), node = byId('nodes', m.node_id);
      row.append(el('strong', m.name), chip(labels[m.role]), chip(channel.unit), el('p', `Messort: ${node.name} · ${byId('grids', node.grid_id).name}`));
      path(row, M.sourceChain(project, channel.id));
      const s = channel.source;
      row.append(el('p', s.kind === 'unconfigured' ? 'Quelle noch nicht konfiguriert · kein Livewert' : s.kind === 'modbus' ? `Lesezuordnung: FC ${s.function_code} · Adresse ${s.address} · ${s.data_type}${s.scale != null ? ` · Faktor ${s.scale}` : ''}` : s.kind === 'mqtt' ? `MQTT: ${s.topic}${s.json_path ? ` · ${s.json_path}` : ''}` : `HA-Entität: ${s.entity_id}`));
      row.append(el('p', `Enthaltene Geräte: ${m.includes_device_ids.length ? m.includes_device_ids.map(id => byId('devices', id).name).join(', ') : 'keine ausdrücklich zugeordnet'}`));
      if (isV2(project)) {
        const actions = el('div', undefined, 'project-toolbar');
        const button = el('button', s.kind === 'unconfigured' ? 'Quelle einrichten' : 'Quelle bearbeiten', 'button secondary');
        button.type = 'button';
        button.addEventListener('click', guard(() => openSource(channel.id)));
        actions.append(button);
        if (embedded && s.kind !== 'unconfigured') {
          const simulate = el('button', 'Mit Testwert prüfen', 'button secondary');
          simulate.type = 'button';
          simulate.addEventListener('click', guard(() => openSimulation(m.id)));
          actions.append(simulate);
        }
        row.append(actions);
      }
      target.append(row);
    });
    if (!measurements.length) target.append(el('p', 'Keine zugeordnete Bilanzmessung in diesem Bereich.'));
  }
  function renderView() {
    const target = $('project-view'); target.replaceChildren(); target.setAttribute('aria-labelledby', `tab-${view}`);
    document.querySelectorAll('[data-view]').forEach(b => { b.setAttribute('aria-selected', String(b.dataset.view === view)); b.tabIndex = b.dataset.view === view ? 0 : -1; });
    ({electrical: renderElectrical, communication: renderCommunication, measurement: renderMeasurements})[view](target);
  }
  function selectedObject() { const [group, id] = $('project-object').value.split(':'); return {group, value: byId(group, id)}; }
  function render() {
    const previousArea = currentArea(); $('project-name').value = project.name; $('project-heading').textContent = project.name;
    $('project-area').replaceChildren(new Option('Alle Bereiche', ''));
    project.areas.forEach(a => $('project-area').append(new Option(`${a.name} · ${byId('grids', a.grid_id).name}`, a.id)));
    $('project-area').value = project.areas.some(a => a.id === previousArea) ? previousArea : '';
    const summary = M.projectSummary(project), counts = $('project-counts'); counts.replaceChildren();
    for (const [key, singular, plural] of [['plants', 'Anlage', 'Anlagen'], ['grids', 'Netzanschluss', 'Netzanschlüsse'], ['areas', 'Bereich', 'Bereiche'], ['devices', 'Gerät', 'Geräte'], ['measurements', 'Messstelle', 'Messstellen']]) { if (!summary.counts[key]) continue; const card = el('article'); card.append(el('strong', summary.counts[key]), el('span', summary.counts[key] === 1 ? singular : plural)); counts.append(card); }
    warningList($('project-warnings'), summary.warnings); $('project-json').value = exportDraft(project);
    $('project-warnings-section').hidden = !summary.warnings.length;
    $('project-warnings-count').textContent = summary.warnings.length ? `(${summary.warnings.length})` : '';
    $('project-object').replaceChildren(); groups.forEach(g => (project[g] || []).forEach(o => $('project-object').append(new Option(`${o.name} (${groupLabels[g]})`, `${g}:${o.id}`))));
    $('project-object-name').value = selectedObject().value?.name || ''; $('project-object-rename').disabled = !$('project-object').value;
    $('project-object-options').hidden = !$('project-object').value;
    $('project-area-filter').hidden = project.areas.length < 2;
    renderProjectLayout();
    renderAddForm(); renderView();
  }
  function firstAction() {
    if (isV2(project) && !project.plants.length) return 'plant';
    return project.grids.length ? null : 'grid';
  }
  function renderProjectLayout() {
    const first = firstAction();
    $('project-empty').hidden = !first || addPanelOpen;
    $('project-overview').hidden = Boolean(first);
    $('project-add-panel').hidden = !addPanelOpen;
    $('project-measure-panel').hidden = !measurementGrid;
    $('project-source-panel').hidden = !sourceChannel;
    $('project-simulation-panel').hidden = !simulationMeasurement;
    $('project-migration-option').hidden = !embedded || isV2(project) || !savedText;
    $('project-start-add').textContent = first === 'plant' ? 'Anlage hinzufügen' : 'Netzanschluss hinzufügen';
    $('empty-heading').textContent = first === 'plant' ? 'Erste Anlage einrichten' : 'Netzanschluss einrichten';
    const onlyPlant = project.plants?.length === 1 ? project.plants[0] : null;
    $('project-empty-copy').textContent = first === 'plant' ? 'Geben Sie Ihrer Anlage einen Namen.'
      : onlyPlant ? `Legen Sie den Netzanschluss für „${onlyPlant.name}“ an.`
      : 'Legen Sie einen Anschluss an. Danach können Sie Geräte und Messstellen ergänzen.';
  }
  function openAdd() {
    ensureGuidedEditorClosed();
    if (candidate) throw new Error('Offene Vorschau zuerst übernehmen oder verwerfen.');
    addPanelOpen = true;
    measurementGrid = sourceChannel = simulationMeasurement = undefined;
    $('add-action').value = firstAction() || (project.areas.length ? 'device' : 'area');
    $('add-details').open = false;
    renderProjectLayout(); renderAddForm(); $('add-name').focus();
  }
  $('project-start-add').addEventListener('click', guard(openAdd));
  $('project-open-add').addEventListener('click', guard(openAdd));
  $('project-add-cancel').addEventListener('click', () => { addPanelOpen = false; renderProjectLayout(); $(firstAction() ? 'project-start-add' : 'project-open-add').focus(); });
  function renderAddForm() {
    const fill = (id, rows, empty) => { const prior = $(id).value; $(id).replaceChildren(); if (empty) $(id).append(new Option(empty, '')); rows.forEach(row => $(id).append(new Option(row.name, row.id))); if ([...$(id).options].some(o => o.value === prior)) $(id).value = prior; };
    const action = $('add-action').value, v2 = isV2(project);
    fill('add-plant', (project.plants || []).filter(p => action !== 'area' || p.grid_ids.length));
    const plant = byId('plants', $('add-plant').value);
    fill('add-grid', v2 ? project.grids.filter(g => plant?.grid_ids.includes(g.id)) : project.grids);
    fill('add-area', project.areas); fill('add-device-connection', project.connections, 'Noch nicht zuordnen');
    const area = byId('areas', $('add-area').value), grid = area?.grid_id;
    fill('add-node', project.nodes.filter(n => n.grid_id === grid));
    fill('add-parent', project.devices.filter(d => ['hybrid_inverter', 'storage_inverter'].includes(d.kind) && byId('nodes', d.node_id).grid_id === grid));
    document.querySelectorAll('[data-add]').forEach(field => { field.hidden = field.dataset.add !== action; });
    $('add-action-field').hidden = Boolean(firstAction());
    $('add-plant-option').hidden = !v2;
    $('add-plant-option').disabled = !v2;
    $('add-plant-field').hidden = !v2 || !['area', 'grid'].includes(action);
    $('add-details').hidden = !v2 || !['plant', 'grid'].includes(action);
    $('add-fuse-field').hidden = $('add-phases-field').hidden = !v2 || action !== 'grid';
    $('add-fuse').disabled = !v2 || action !== 'grid';
    $('add-name').placeholder = action === 'plant' ? 'Zum Beispiel Werkstatt' : action === 'grid' ? 'Zum Beispiel HAK' : '';

    $('project-add-heading').textContent = ({plant: 'Anlage hinzufügen', grid: 'Netzanschluss hinzufügen', area: 'Bereich hinzufügen', connection: 'Verbindung hinzufügen', device: 'Gerät hinzufügen'})[action] || 'Projekt ergänzen';
    const connection = byId('connections', $('add-device-connection').value);
    const modbusDevice = action === 'device' && ['modbus_tcp', 'modbus_tcp_rtu_gateway', 'modbus_rtu_usb', 'rtu_over_tcp'].includes(connection?.kind);
    $('add-unit-field').hidden = !modbusDevice;
    $('add-unit').disabled = !modbusDevice;
    $('add-parent-field').hidden = action !== 'device' || $('add-device-kind').value !== 'battery';
  }
  function renderChannelChoices() {
    const meter = meterChoices.find(choice => choice.id === $('measure-meter').value);
    const select = $('measure-channel');
    select.replaceChildren(new Option('Bitte wählen', ''));
    if (meter) {
      for (const channel of meter.channels) {
        select.append(new Option(`${channel.name} · ${channel.unit}`, channel.id));
      }
      select.append(new Option('Neuen Messkanal anlegen', ':new'));
      if (!meter.channels.length) select.value = ':new';
    }
    select.disabled = !meter;
    renderNewChannelFields();
  }
  function renderNewChannelFields() {
    const create = $('measure-channel').value === ':new';
    $('measure-name-field').hidden = $('measure-unit-field').hidden = $('measure-source-note').hidden = !create;
    $('measure-name').required = $('measure-unit').required = create;
  }
  function openMeasurement(gridId) {
    ensureGuidedEditorClosed();
    if (candidate) throw new Error('Offene Vorschau zuerst übernehmen oder verwerfen.');
    meterChoices = window.PohlProjectActions.gridMeterChoices(project, gridId);
    measurementGrid = gridId;
    sourceChannel = simulationMeasurement = undefined;
    addPanelOpen = false;
    const grid = byId('grids', gridId);
    const area = project.areas.find(a => a.grid_id === gridId);
    $('project-measure-grid').textContent = grid.name;
    $('project-measure-empty').hidden = Boolean(meterChoices.length);
    $('project-measure-form').hidden = !meterChoices.length;
    $('project-measure-add-meter').textContent = area ? 'Messgerät hinzufügen' : 'Bereich hinzufügen';
    const meter = $('measure-meter');
    meter.replaceChildren(new Option('Bitte wählen', ''));
    for (const choice of meterChoices) meter.append(new Option(choice.name, choice.id));
    if (meterChoices.length === 1) meter.value = meterChoices[0].id;
    $('measure-name').value = '';
    $('measure-unit').value = '';
    renderChannelChoices();
    renderProjectLayout();
    $(meterChoices.length ? 'measure-meter' : 'project-measure-add-meter').focus();
  }
  $('measure-meter').addEventListener('change', renderChannelChoices);
  $('measure-channel').addEventListener('change', renderNewChannelFields);
  $('project-measure-cancel').addEventListener('click', () => {
    measurementGrid = undefined;
    renderProjectLayout();
    $('project-open-add').focus();
  });
  $('project-measure-add-meter').addEventListener('click', guard(() => {
    const gridId = measurementGrid;
    if (!gridId) return;
    const area = project.areas.find(a => a.grid_id === gridId);
    measurementGrid = undefined;
    openAdd();
    if (area) {
      $('add-action').value = 'device';
      $('add-area').value = area.id;
      $('add-device-kind').value = 'meter';
      renderAddForm();
      $('add-node').value = project.nodes.find(n => n.grid_id === gridId && n.parent_id === null).id;
    } else {
      $('add-action').value = 'area';
      $('add-plant').value = project.plants.find(p => p.grid_ids.includes(gridId)).id;
      renderAddForm();
      $('add-grid').value = gridId;
    }
  }));
  $('project-measure-form').addEventListener('submit', guard(event => {
    event.preventDefault();
    if (candidate || !measurementGrid) throw new Error('Bitte zuerst die aktuelle Vorschau abschließen.');
    const channelId = $('measure-channel').value;
    const choice = channelId === ':new'
      ? {channelName: $('measure-name').value.trim(), unit: $('measure-unit').value}
      : {channelId};
    const next = window.PohlProjectActions.addGridMeasurement(project, {
      gridId: measurementGrid, meterId: $('measure-meter').value, ...choice,
    });
    view = 'measurement';
    accept(next, 'Netzmessung zugeordnet. Änderungen noch nicht gespeichert.');
    $('tab-measurement').focus();
  }));
  function renderSourceFields() {
    const selected = $('source-kind').value;
    for (const kind of ['modbus', 'mqtt', 'ha']) {
      const group = $(`source-${kind}`);
      group.hidden = group.disabled = selected !== kind;
    }
  }
  function openSource(channelId) {
    ensureGuidedEditorClosed();
    if (candidate) throw new Error('Offene Vorschau zuerst übernehmen oder verwerfen.');
    const channel = byId('channels', channelId);
    if (!channel || !isV2(project)) throw new Error('Messkanal nicht gefunden.');
    sourceChannel = channelId;
    measurementGrid = simulationMeasurement = undefined;
    addPanelOpen = false;
    $('project-source-channel').textContent = `${channel.name} · ${channel.unit} · ${byId('devices', channel.device_id).name}`;
    const source = channel.source;
    const fields = {'source-kind': 'kind', 'source-address': 'address', 'source-function': 'function_code',
      'source-type': 'data_type', 'source-scale': 'scale', 'source-topic': 'topic', 'source-path': 'json_path',
      'source-entity': 'entity_id'};
    for (const [id, key] of Object.entries(fields)) $(id).value = String(source[key] ?? '');
    renderSourceFields();
    renderProjectLayout();
    $('source-kind').focus();
  }
  $('source-kind').addEventListener('change', renderSourceFields);
  $('project-source-cancel').addEventListener('click', () => {
    sourceChannel = undefined;
    renderProjectLayout();
    $('tab-measurement').focus();
  });
  $('project-source-form').addEventListener('submit', guard(event => {
    event.preventDefault();
    if (candidate || !sourceChannel) throw new Error('Bitte zuerst die aktuelle Vorschau abschließen.');
    const kind = $('source-kind').value;
    const source = {kind};
    if (kind === 'modbus') {
      const address = $('source-address').value;
      source.address = address === '' ? NaN : Number(address);
      source.function_code = Number($('source-function').value);
      source.data_type = $('source-type').value;
      if ($('source-scale').value !== '') source.scale = Number($('source-scale').value);
    } else if (kind === 'mqtt') {
      source.topic = $('source-topic').value;
      const path = $('source-path').value;
      if (path) source.json_path = path;
    } else if (kind === 'ha') {
      source.entity_id = $('source-entity').value.trim();
    }
    const next = window.PohlProjectActions.setChannelSource(project, {channelId: sourceChannel, source});
    accept(next, 'Messquelle geändert. Änderungen noch nicht gespeichert.');
    $('tab-measurement').focus();
  }));
  function ensureSimulationSource() {
    if (candidate || addPanelOpen || measurementGrid || sourceChannel) {
      throw new Error('Bitte offene Bearbeitungen zuerst abschließen.');
    }
    if (!savedText || exportDraft(project) !== savedText || $('project-json').value !== savedText) {
      throw new Error('Bitte das Projekt vor dem Test speichern.');
    }
  }
  function renderSimulationFields() {
    const measurement = byId('measurements', simulationMeasurement);
    const channel = measurement && byId('channels', measurement.channel_id);
    const modbus = channel?.source.kind === 'modbus';
    const registers = modbus && $('simulation-mode').value === 'registers';
    $('simulation-mode-field').hidden = !modbus;
    $('simulation-raw-field').hidden = registers;
    $('simulation-raw').disabled = registers;
    for (const [field, input] of [['simulation-register-field', 'simulation-registers'],
      ['simulation-byte-field', 'simulation-byte-order'], ['simulation-word-field', 'simulation-word-order']]) {
      $(field).hidden = !registers;
      $(input).disabled = !registers;
    }
    const count = ['u32', 's32', 'float32'].includes(channel?.source.data_type) ? 2 : 1;
    $('simulation-register-label').textContent = `Registerwerte (dezimal, ${count} ${count === 1 ? 'Wert' : 'Werte'})`;
    $('simulation-result').hidden = true;
  }
  function openSimulation(measurementId) {
    ensureSimulationSource();
    const measurement = byId('measurements', measurementId);
    const channel = byId('channels', measurement.channel_id);
    simulationMeasurement = measurementId;
    $('project-simulation-channel').textContent = `${measurement.name} · ${channel.name}`;
    $('simulation-raw-label').textContent = `Testwert (${channel.unit})`;
    $('simulation-mode').value = 'raw';
    for (const id of ['simulation-raw', 'simulation-registers', 'simulation-byte-order', 'simulation-word-order', 'simulation-polarity']) $(id).value = '';
    renderSimulationFields();
    $('simulation-result').hidden = true;
    renderProjectLayout();
    $('simulation-raw').focus();
  }
  $('project-simulation-cancel').addEventListener('click', () => {
    simulationMeasurement = undefined;
    renderProjectLayout();
    $('tab-measurement').focus();
  });
  $('simulation-raw').addEventListener('input', () => { $('simulation-result').hidden = true; });
  $('simulation-polarity').addEventListener('change', () => { $('simulation-result').hidden = true; });
  $('simulation-mode').addEventListener('change', renderSimulationFields);
  for (const id of ['simulation-registers', 'simulation-byte-order', 'simulation-word-order']) {
    $(id).addEventListener(id === 'simulation-registers' ? 'input' : 'change', () => { $('simulation-result').hidden = true; });
  }
  const formatSimulation = number => number.toLocaleString('de-DE', {
    maximumSignificantDigits: 12,
    notation: Math.abs(number) >= 1e9 || (number !== 0 && Math.abs(number) < 1e-6) ? 'scientific' : 'standard',
  });
  $('project-simulation-form').addEventListener('submit', guard(async event => {
    event.preventDefault();
    ensureSimulationSource();
    if (!simulationMeasurement) return;
    const measurement = byId('measurements', simulationMeasurement);
    const channel = byId('channels', measurement.channel_id);
    const polarity = Number($('simulation-polarity').value);
    if (![-1, 1].includes(polarity)) throw new Error('Ausrichtung angeben.');
    const registerMode = channel.source.kind === 'modbus' && $('simulation-mode').value === 'registers';
    const request = {expected_revision: baseRevision, measurement_id: measurement.id, polarity};
    if (registerMode) {
      const text = $('simulation-registers').value.trim();
      const words = text ? text.split(/[\s,;]+/) : [];
      const count = ['u32', 's32', 'float32'].includes(channel.source.data_type) ? 2 : 1;
      if (words.length !== count || words.some(word => !/^\d{1,5}$/.test(word) || Number(word) > 65535)) {
        throw new Error(`${count} ganze Registerwerte von 0 bis 65535 angeben.`);
      }
      request.registers = words.map(Number);
      request.byte_order = $('simulation-byte-order').value;
      request.word_order = $('simulation-word-order').value;
      if (![request.byte_order, request.word_order].every(order => ['big', 'little'].includes(order))) {
        throw new Error('Byte- und Wort-Reihenfolge ausdrücklich auswählen.');
      }
    } else {
      const text = $('simulation-raw').value;
      request.raw_value = text === '' ? NaN : Number(text);
      if (!Number.isFinite(request.raw_value)) throw new Error('Gültigen Testwert angeben.');
    }
    $('simulation-result').hidden = true;
    const data = await exclusiveProjectRequest('simulate_measurement', request);
    if (data.simulated !== true || data.measurement_id !== measurement.id || data.channel_id !== channel.id ||
        data.raw_unit !== channel.unit || data.polarity !== polarity || !Number.isFinite(data.kw) || !Number.isFinite(data.scale)) {
      throw new Error('Testergebnis passt nicht zur gewählten Messung.');
    }
    $('simulation-kw').textContent = `Simuliert: ${formatSimulation(data.kw)} kW`;
    if (registerMode && (!Number.isFinite(data.decoded_value) || data.source_kind !== 'modbus' ||
        data.byte_order !== request.byte_order || data.word_order !== request.word_order ||
        !Array.isArray(data.registers) || data.registers.length !== request.registers.length ||
        [...data.registers].some((word, i) => word !== request.registers[i]) ||
        typeof data.connection_id !== 'string' || !/^[a-zA-Z0-9_-]{1,80}$/.test(data.connection_id) ||
        !Number.isInteger(data.unit_id) || data.unit_id < 1 || data.unit_id > 247)) {
      throw new Error('Registerergebnis passt nicht zur gewählten Simulation.');
    }
    const raw = registerMode ? data.decoded_value : request.raw_value;
    $('simulation-calculation').textContent = `${registerMode ? 'Dekodierter Rohwert' : 'Testwert'} ${formatSimulation(raw)} ${data.raw_unit} · Faktor ${formatSimulation(data.scale)} · Ausrichtung ${polarity === 1 ? '+1' : '−1'}`;
    $('simulation-route').hidden = !registerMode;
    $('simulation-route').textContent = registerMode ? `Simulierter Leseweg: ${data.connection_id} · Unit-ID ${data.unit_id}` : '';
    $('simulation-direction').textContent = measurement.role === 'grid'
      ? (data.kw > 0 ? 'Netzbezug' : data.kw < 0 ? 'Einspeisung' : 'Keine Nettoleistung') : '';
    $('simulation-direction').hidden = !$('simulation-direction').textContent;
    $('simulation-result').hidden = false;
    message('');
  }));
  const template = value => isV2(project) ? M.migrateProjectV1ToV2(value) : value;
  $('project-new').addEventListener('click', guard(() => stage(template(examples.simple), 'Neue einfache Vorlage')));
  $('project-reference').addEventListener('click', guard(() => stage(template(examples.reference), 'Anonymisiertes Referenzbeispiel')));
  $('project-validate').addEventListener('click', guard(() => stage(M.loadProjectDocument($('project-json').value), 'JSON-Änderungen')));
  $('project-json').addEventListener('input', () => { if (candidate) { clearCandidate(); message('Editor geändert. Vor der Übernahme bitte erneut prüfen.'); } });
  $('project-apply').addEventListener('click', guard(async () => {
    if (!candidate) throw new Error('Keine geprüfte Vorschau vorhanden.');
    if (migrationPreview) {
      const {revision, source_revision} = migrationPreview;
      try {
        const data = await exclusiveProjectRequest('migrate', {expected_revision: revision, source_revision});
        const stored = M.loadProjectDocument(data.project_json);
        if (!isV2(stored)) throw new Error('Der neue Speicherstand konnte nicht bestätigt werden.');
        accept(stored, 'Anlagenstruktur in Home Assistant gespeichert. Der bisherige Stand ist gesichert.', data.revision);
      } catch (err) {
        clearCandidate();
        $('project-json').value = exportDraft(project);
        throw err;
      }
      return;
    }
    accept(candidate, candidateRevision !== undefined ? 'Gespeicherten Stand geladen.' : embedded ? 'Projektentwurf übernommen. Noch nicht in Home Assistant gespeichert.' : 'Projekt übernommen. Noch nicht lokal gespeichert.', candidateRevision);
  }));
  $('project-discard').addEventListener('click', () => { clearCandidate(); $('project-json').value = exportDraft(project); message('Vorschau verworfen. Projekt unverändert.'); });
  $('project-reset-editor').addEventListener('click', () => { clearCandidate(); $('project-json').value = exportDraft(project); message('Editor zurückgesetzt.'); });
  $('project-area').addEventListener('change', renderView);
  document.querySelectorAll('[data-view]').forEach(b => b.addEventListener('click', () => { view = b.dataset.view; renderView(); }));
  document.querySelectorAll('[data-view]').forEach(b => b.addEventListener('keydown', event => {
    if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
    event.preventDefault(); const buttons = [...document.querySelectorAll('[data-view]')], index = buttons.indexOf(b);
    const next = event.key === 'Home' ? 0 : event.key === 'End' ? buttons.length - 1 : (index + (event.key === 'ArrowRight' ? 1 : -1) + buttons.length) % buttons.length;
    view = buttons[next].dataset.view; renderView(); buttons[next].focus();
  }));
  $('project-rename').addEventListener('click', guard(() => { ensureGuidedEditorClosed(); const next = validate(project); next.name = $('project-name').value; accept(next, embedded ? 'Projektname geändert. Noch nicht in Home Assistant gespeichert.' : 'Projektname geändert. Noch nicht lokal gespeichert.'); }));
  $('project-object').addEventListener('change', () => { $('project-object-name').value = selectedObject().value?.name || ''; });
  $('project-object-rename').addEventListener('click', guard(() => { ensureGuidedEditorClosed(); const {group, value} = selectedObject(); if (!value) throw new Error('Objekt auswählen.'); const next = validate(project); next[group].find(v => v.id === value.id).name = $('project-object-name').value; accept(next, embedded ? 'Objektname geändert. Noch nicht in Home Assistant gespeichert.' : 'Objektname geändert. Noch nicht lokal gespeichert.'); }));
  $('project-import').addEventListener('click', () => $('project-file').click());
  $('project-file').addEventListener('change', guard(async event => { const file = event.target.files[0]; event.target.value = ''; if (!file) return; if (file.size > M.MAX_BYTES) throw new Error('Datei überschreitet 2 MiB.'); stage(M.loadProjectDocument(await file.text()), `Import ${file.name}`); }));
  $('project-export').addEventListener('click', guard(() => { const blob = new Blob([exportDraft(project)], {type: 'application/json'}), url = URL.createObjectURL(blob), a = el('a'); a.href = url; a.download = `${project.id}.json`; document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000); message('Übernommenes Projekt exportiert; eine offene Vorschau wird nicht exportiert.'); }));
  $('project-save').addEventListener('click', guard(async () => {
    if (candidate) throw new Error('Offene Vorschau zuerst übernehmen oder verwerfen.');
    if (addPanelOpen || measurementGrid || sourceChannel) {
      throw new Error('Bitte die offene Bearbeitung zuerst übernehmen oder schließen.');
    }
    if ($('project-name').value !== project.name || $('project-json').value !== exportDraft(project)) {
      throw new Error('Bitte die Änderungen in den Projektoptionen zuerst prüfen und übernehmen.');
    }
    const text = exportDraft(project);
    if (embedded) { $('project-save').disabled = true; try { const data = await haRequest('save', {project_json: text, expected_revision: baseRevision}); baseRevision = data.revision; savedText = text; renderProjectLayout(); message(exportDraft(project) === text ? 'Projekt in Home Assistant gespeichert. Keine Gerätesteuerung aktiviert.' : 'Vorherigen Entwurf gespeichert. Neuere Änderungen in dieser Ansicht sind noch nicht gespeichert.'); } finally { $('project-save').disabled = false; } }
    else { window.localStorage.setItem(storageKey, text); message('Übernommenes Projekt in diesem Browser gespeichert.'); }
  }));
  $('project-reload').addEventListener('click', guard(async () => {
    if (embedded) { const data = await haRequest('load'); if (initialLoadPending) { initialLoadPending = false; baseRevision = data.revision; initialControls(false); } if (!data.project_json) { message('In Home Assistant ist noch kein Projekt gespeichert. Ihr Entwurf bleibt erhalten.'); return; } stage(M.loadProjectDocument(data.project_json), 'Aktueller Home-Assistant-Speicherstand', data.revision); }
    else { const raw = window.localStorage.getItem(storageKey); if (!raw) throw new Error('Kein lokaler Stand vorhanden.'); stage(M.loadProjectDocument(raw), 'Lokaler Speicherstand'); }
  }));
  ['add-action', 'add-plant', 'add-area', 'add-device-kind', 'add-device-connection'].forEach(id => $(id).addEventListener('change', renderAddForm));
  $('project-add-form').addEventListener('submit', guard(event => {
    event.preventDefault(); if (candidate) throw new Error('Offene Vorschau zuerst übernehmen oder verwerfen.');
    const A = window.PohlProjectActions; if (!A) throw new Error('Projektfunktionen sind noch nicht verfügbar.');
    const name = $('add-name').value, action = $('add-action').value; let next;
    const v2 = isV2(project), plantId = $('add-plant').value;
    const optional = {};
    for (const key of ['location', 'description']) {
      const value = $(`add-${key}`).value.trim();
      if (value) optional[key] = value;
    }
    if (action === 'plant') next = A.addPlant(project, {name, ...optional});
    if (action === 'grid') {
      const values = v2 ? {name, plantId, ...optional} : {name};
      if (v2 && $('add-fuse').value) values.fuseA = Number($('add-fuse').value);
      if (v2 && $('add-phases').value) values.phases = Number($('add-phases').value);
      next = A.addGrid(project, values);
    }
    if (action === 'area') next = A.addArea(project, {name, gridId: $('add-grid').value, ...(v2 ? {plantId} : {})});
    if (action === 'connection') {
      const values = {name, kind: $('add-connection-kind').value};
      if ($('add-host').value.trim()) values.host = $('add-host').value.trim(); if ($('add-port').value) values.port = Number($('add-port').value); if ($('add-serial').value.trim()) values.serialPort = $('add-serial').value.trim();
      next = A.addConnection(project, values);
    }
    if (action === 'device') {
      const values = {name, areaId: $('add-area').value, nodeId: $('add-node').value, kind: $('add-device-kind').value};
      if ($('add-device-connection').value) values.connectionId = $('add-device-connection').value;
      if (!$('add-unit').disabled && $('add-unit').value !== '') values.unitId = Number($('add-unit').value);
      if (values.kind === 'battery') values.parentId = $('add-parent').value;
      next = A.addDevice(project, values);
    }
    addPanelOpen = false;
    accept(next, 'Hinzugefügt. Änderungen noch nicht gespeichert.');
    for (const id of ['add-name', 'add-location', 'add-description', 'add-fuse', 'add-phases', 'add-unit']) $(id).value = '';
    $(firstAction() ? 'project-start-add' : 'project-open-add').focus();
  }));
  try {
    if (!M || !examples?.simple) throw new Error('Lokale Projektdateien fehlen. Bitte Projektdateien vollständig bereitstellen.');
    const empty = {format: 'pohl-energy-project', schema_version: 1, id: 'energy-project', name: 'Mein Energieprojekt', mode: 'planning_only', grids: [], areas: [], nodes: [], connections: [], devices: [], channels: [], measurements: [], settings: {}};
    if (embedded) {
      document.body.classList.add('ha-embedded'); $('project-save').textContent = 'Speichern'; $('project-reload').textContent = 'Gespeicherten Stand laden';
      $('project-storage-note').textContent = 'Ihr Projekt wird in Home Assistant gespeichert. Änderungen werden erst mit Speichern dauerhaft übernommen.';
      $('project-mode-note').textContent = 'Einrichtung';
      accept(empty, 'Projekt wird aus Home Assistant geladen …'); initialLoadPending = true; initialControls(true);
      haRequest('load').then(data => { if (data.project_json) accept(M.loadProjectDocument(data.project_json), '', data.revision); else { baseRevision = data.revision; message(''); } initialLoadPending = false; initialControls(false); }).catch(err => { $('project-error').hidden = false; $('project-error').textContent = err.message; $('project-reload').disabled = false; });
    } else accept(M.migrateProjectV1ToV2(empty), '');
  }
  catch (err) { $('project-error').hidden = false; $('project-error').textContent = err.message; document.querySelectorAll('button').forEach(b => { b.disabled = true; }); }
})();
