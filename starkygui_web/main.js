window.addEventListener('error', (e) => {
  const msg = e && (e.message || e.error) ? (e.message || e.error) : e;
  const pill = document.getElementById('statusPill');
  if (pill) pill.textContent = `Error: ${msg}`;
});
window.addEventListener('unhandledrejection', (e) => {
  const msg = e && e.reason ? e.reason : e;
  const pill = document.getElementById('statusPill');
  if (pill) pill.textContent = `Error: ${msg}`;
});

try {
  const pill = document.getElementById('statusPill');
  if (pill) pill.textContent = 'JS loaded';
} catch {}

const MAX_LOG_LINES = 600;
const MAX_LOG_CHARS = 120000;
const POLL_BASE_DELAY_MS = 800;
const POLL_MAX_DELAY_MS = 10000;
const GUI_BUILD_ID = '2026-01-31-2305';
const POLL_BACKOFF = 1.6;
const RUN_VIEW_DELAY_MS = 3500;
const PANEL_STORAGE_KEY = 'starkygui.openPanels';
const WORKBENCH_SNAPSHOTS_KEY = 'starkygui.workbenchSnapshots';
const WORKBENCH_STARTUP_KEY = 'starkygui.startupSnapshotId';
const WORKBENCH_RESTORE_KEY = 'starkygui.restoreOnLaunch';
const WORKBENCHES_KEY = 'starkygui.workbenches';
const ACTIVE_WORKBENCH_KEY = 'starkygui.workbench.active';
const WORKBENCH_GROUPS_KEY = 'starkygui.workbench.groups';
const WORKBENCH_GROUP_STARTUP_KEY = 'starkygui.workbench.groupStartup';
const GRID_TARGET_KEY = 'starkygui.uiGridTarget';
const STATUS_HISTORY_MAX = 120;
const STATUS_LOG_SKIP = new Set(['Ready', 'Loading.']);
const LOG_HISTORY_MAX = 2000;
const PIPELINE_STAGES = ['queued', 'working', 'done'];
const STAGE_ALIASES = {
  start: 'working',
  plan: 'working',
  generate: 'working',
  install: 'working',
  run: 'working',
  tests: 'working',
  finalize: 'working',
  end: 'done',
};
// Native apps should embed inside Starky by default.
const NATIVE_APP_EMBED_ENABLED = true;
const NATIVE_ATTACH_MAX_WINDOWS = 6;
const NATIVE_ATTACH_STALE_PANEL_MS = 12000;
const NATIVE_MULTI_AUTO_APP_RE = /\b(excel|word|powerpoint|libreoffice|calc|numbers|spreadsheet|sheets?)\b/i;

const state = {
  panels: new Map(),
  pluginPanels: new Map(),
  runPanels: new Map(),
  runViewTimers: new Map(),
  pollers: new Map(),
  runMeta: new Map(),
  layout: 'auto',
  lastPrompt: '',
  latestRunId: null,
  bridge: null,
  host: null,
  baseDir: '',
  appHostUrl: '',
  pendingPrompt: null,
  isRestoringPanels: false,
  lastBrowserUrl: '',
  starkyApps: [],
  nativeApps: [],
  nativeAppCandidates: [],
  nativeFindQuery: '',
  nativeAppsError: '',
  nativeBootAttachDone: false,
  nativeBootAttachBusy: false,
  starkyPlugins: [],
  starkyPluginAssets: [],
  hostSignalsReady: false,
  lastInteractedPanelKey: '',
  mediaController: null,
  nativeRects: new Map(),
  sparrowTrainer: {
    enabled: false,
    pending: null,
  },
  sparrowTrainerUi: null,
  runViewAutoOpen: false,
  runViewToggle: null,
  workbenches: {
    list: [],
    activeId: '',
  },
  workspace: {
    restoreOnLaunch: false,
    startupId: '',
  },
  nativeAttachMonitorId: null,
  nativeAttachHealthBusy: false,
};

const panelStateRegistry = new Map();
const helpRegistry = new Map();
const gridTargetConfigs = new Map();
const GRID_DEFAULT_CONFIG = {
  cols: 12,
  rows: 8,
  auto: true,
  targetCell: 80,
  zoom: {
    enabled: false,
    col: 0,
    row: 0,
    cols: 6,
    rows: 6,
  },
};
const gridState = {
  enabled: false,
  target: 'canvas',
  cols: 12,
  rows: 8,
  auto: true,
  targetCell: 80,
  activeCols: 12,
  activeRows: 8,
  baseCols: 12,
  baseRows: 8,
  activeRect: null,
  zoom: {
    enabled: false,
    col: 0,
    row: 0,
    cols: 6,
    rows: 6,
  },
};

const statusHistory = [];
const logHistory = [];
const logSubscribers = new Set();
let statusPopoverOpen = false;

const adaptiveState = {
  media: {
    active: false,
    playing: false,
    title: '',
    subtitle: '',
    progress: 0,
    positionMs: 0,
    durationMs: 0,
    onPrev: null,
    onNext: null,
    onToggle: null,
    onEnd: null,
  },
  timer: {
    active: false,
    mode: 'timer',
    label: '',
    remainingMs: 0,
    onPause: null,
    onResume: null,
    onStop: null,
    onDismiss: null,
  }
};

const BUILTIN_APPS = [
  { id: 'calculator', name: 'Calculator', url: 'starky://calculator' },
];

const BUILTIN_APP_IDS = new Set(BUILTIN_APPS.map((app) => app.id));
const BUILTIN_APP_NAMES = new Set(BUILTIN_APPS.map((app) => app.name.toLowerCase()));

window.StarkyHelp = {
  register(entry) {
    if (!entry) return false;
    const key = String(entry.panelKey || entry.key || '').trim();
    if (!key) return false;
    helpRegistry.set(key, {
      title: entry.title || '',
      hints: Array.isArray(entry.hints) ? entry.hints.slice(0, 80) : [],
      updatedAt: new Date().toISOString(),
    });
    return true;
  },
  get(panelKey) {
    if (!panelKey) return null;
    return helpRegistry.get(panelKey) || null;
  },
  list() {
    return Array.from(helpRegistry.entries()).map(([key, val]) => ({ key, ...(val || {}) }));
  },
};

function isBuiltinEntry(entry) {
  if (!entry) return false;
  if (entry.id && BUILTIN_APP_IDS.has(entry.id)) return true;
  const name = (entry.name || '').toLowerCase();
  if (name && BUILTIN_APP_NAMES.has(name)) return true;
  return false;
}

function isHiddenAppEntry(entry) {
  if (!entry) return false;
  const name = (entry.name || '').toLowerCase();
  const path = String(entry.path || '').replace(/\\/g, '/').toLowerCase();
  if (name === 'html-animator' || name === 'html animator') return true;
  if (path.includes('/starkygui_apps/saved/html-animator')) return true;
  // Hide deprecated draw studio if lingering in registry
  if (name.includes('starky draw studio') || path.includes('/starkygui_apps/running/starky-draw-studio')) return true;
  return false;
}

function pruneBuiltinApps() {
  if (!state.starkyApps.length) return;
  state.starkyApps = state.starkyApps.filter((app) => !isBuiltinEntry(app) && !isHiddenAppEntry(app));
}

function makeAppId(text) {
  return (text || '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '_')
    .replace(/^_+|_+$/g, '');
}

function baseNameFromPath(path) {
  if (!path) return '';
  const parts = String(path).split(/[\\/]/);
  return parts[parts.length - 1] || '';
}

function normalizeSavedApp(entry, usedIds) {
  if (!entry || !entry.path) return null;
  const name = entry.name || 'app';
  const baseName = baseNameFromPath(entry.path) || name;
  const baseId = makeAppId(baseName) || makeAppId(name) || 'app';
  let id = baseId;
  let counter = 1;
  while (usedIds.has(id)) {
    id = `${baseId}_${counter}`;
    counter += 1;
  }
  usedIds.add(id);
  return {
    id,
    name,
    path: entry.path,
    host_id: makeAppId(baseNameFromPath(entry.path) || name),
    run_cmd: entry.run_cmd || entry.abs_cmd || '',
    abs_cmd: entry.abs_cmd || '',
    running: false,
  };
}

function mergeSavedApps(entries) {
  const existingByPath = new Map(state.starkyApps.map((app) => [app.path, app]));
  const usedIds = new Set(state.starkyApps.map((app) => app.id));
  const additions = [];
  let changed = false;
  for (const entry of entries || []) {
    if (!entry || !entry.path) continue;
    if (isBuiltinEntry(entry)) continue;
    if (isHiddenAppEntry(entry)) continue;
    const existing = existingByPath.get(entry.path);
    if (existing) {
      const nextRun = entry.run_cmd || entry.abs_cmd || '';
      if (nextRun && !existing.run_cmd) {
        existing.run_cmd = nextRun;
        changed = true;
      }
      if (entry.abs_cmd && !existing.abs_cmd) {
        existing.abs_cmd = entry.abs_cmd;
        changed = true;
      }
      if (entry.name && !existing.name) {
        existing.name = entry.name;
        changed = true;
      }
      if (!existing.host_id) {
        const baseName = baseNameFromPath(entry.path) || existing.name || 'app';
        existing.host_id = makeAppId(baseName);
        changed = true;
      }
      continue;
    }
    const app = normalizeSavedApp(entry, usedIds);
    if (!app || isBuiltinEntry(app) || isHiddenAppEntry(app)) continue;
    existingByPath.set(entry.path, app);
    additions.push(app);
  }
  if (additions.length || changed) {
    state.starkyApps = [...additions, ...state.starkyApps];
    pruneBuiltinApps();
    persistStarkyApps();
  }
}

function sanitizeStatusMessage(msg) {
  if (!msg) return msg;
  let out = String(msg);
  if (state.baseDir) {
    const base = state.baseDir.replace(/\/+$/, '') + '/';
    out = out.split(base).join('');
  }
  out = out.replace(/starkygui_apps\/SAVED\/([^\s]+)/g, '$1');
  return out;
}

function sanitizeAppMessage(app, msg) {
  if (!msg) return msg;
  let out = String(msg);
  if (app && app.path) {
    out = out.split(app.path).join(app.name || 'app');
  }
  return sanitizeStatusMessage(out);
}

async function loadSavedAppsRegistry() {
  if (state.savedAppsLoaded) return;
  state.savedAppsLoaded = true;
  try {
    const res = await fetch(`${window.location.origin}/starkyapps/runtime/starky_apps.json`, {
      cache: 'no-store',
    });
    if (!res.ok) return;
    const data = await res.json();
    const entries = Array.isArray(data.apps) ? data.apps : [];
    if (!entries.length) return;
    mergeSavedApps(entries);
  } catch {}
}

// Force-reload the saved apps registry (ignores the savedAppsLoaded guard)
async function reloadSavedAppsRegistry() {
  try {
    const res = await fetch(`${window.location.origin}/starkyapps/runtime/starky_apps.json`, {
      cache: 'no-store',
    });
    if (!res.ok) return;
    const data = await res.json();
    const entries = Array.isArray(data.apps) ? data.apps : [];
    if (!entries.length) return;
    mergeSavedApps(entries);
    if (state.appsRender) {
      try { state.appsRender(); } catch {}
    }
  } catch {}
}

async function loadAppHostState() {
  if (state.appHostUrl) return;
  try {
    const res = await fetch(`${window.location.origin}/starkyapps/runtime/app_host.json`, {
      cache: 'no-store',
    });
    if (!res.ok) return;
    const data = await res.json();
    if (data && data.url) {
      state.appHostUrl = data.url;
      refreshAppEmbeds();
    }
  } catch {}
}

const qs = new URLSearchParams(window.location.search);
state.bridge = {
  url: qs.get('bridge_url') || '',
  token: qs.get('bridge_token') || '',
};

// Simple persisted settings (localStorage)
function loadSetting(key, defVal) {
  try {
    const v = window.localStorage.getItem(key);
    if (v === null || v === undefined) return defVal;
    if (v === 'true') return true;
    if (v === 'false') return false;
    return v;
  } catch { return defVal; }
}
function loadNumberSetting(key, defVal) {
  const v = loadSetting(key, defVal);
  const n = Number(v);
  return Number.isFinite(n) ? n : defVal;
}
function saveSetting(key, val) {
  try { window.localStorage.setItem(key, String(val)); } catch {}
}
state.settings = {
  autorunNewApps: loadSetting('starky.autorunNewApps', true),
  screensaverEnabled: loadSetting('starky.screensaver.enabled', true),
  screensaverIdleMin: loadNumberSetting('starky.screensaver.idleMin', 5),
  displayMode: loadSetting('starky.display.mode', 'single'),
  displayScreen: loadSetting('starky.display.screen', 'primary'),
};
const DEBUG_NATIVE_ZONES = loadSetting('starky.native.debugZones', false);
state.displayInfo = [];
state.nativeZones = [];
state.nativeZoneAssignments = {};
state.nativeZonePicker = null;
state.nativeAttachWindows = {};
state.viewGeometry = null;
state.monitorRegions = [];
state.workspace.restoreOnLaunch = loadSetting(WORKBENCH_RESTORE_KEY, false);
state.workspace.startupId = loadSetting(WORKBENCH_STARTUP_KEY, '');
gridState.target = loadSetting(GRID_TARGET_KEY, 'canvas') || 'canvas';
applyGridConfig(getGridConfig(gridState.target));

function workbenchPanelKeyFor(id) {
  return `${PANEL_STORAGE_KEY}.${id}`;
}

function workbenchSnapshotKeyFor(id) {
  return `${WORKBENCH_SNAPSHOTS_KEY}.${id}`;
}

function loadWorkbenchesFromStorage() {
  try {
    const raw = localStorage.getItem(WORKBENCHES_KEY);
    const items = raw ? JSON.parse(raw) : [];
    return Array.isArray(items) ? items.filter((w) => w && w.id) : [];
  } catch {
    return [];
  }
}

function saveWorkbenchesToStorage(list, activeId) {
  try {
    localStorage.setItem(WORKBENCHES_KEY, JSON.stringify(list || []));
    if (activeId) localStorage.setItem(ACTIVE_WORKBENCH_KEY, String(activeId));
  } catch {}
}

function nextWorkbenchName(list) {
  const names = (list || []).map((w) => String(w.name || '')).filter(Boolean);
  let maxNum = 0;
  for (const name of names) {
    const m = name.match(/desktop\s+(\d+)/i);
    if (m && m[1]) {
      maxNum = Math.max(maxNum, Number(m[1]));
    }
  }
  return `Desktop ${maxNum + 1 || 1}`;
}

function createWorkbenchEntry(list, name) {
  const now = new Date().toISOString();
  return {
    id: `wb_${Date.now()}_${Math.floor(Math.random() * 10000)}`,
    name: name || nextWorkbenchName(list),
    created_at: now,
    updated_at: now,
  };
}

function workbenchHasPanels(id) {
  if (!id) return false;
  try {
    const raw = localStorage.getItem(workbenchPanelKeyFor(id));
    const items = raw ? JSON.parse(raw) : [];
    return Array.isArray(items) && items.length > 0;
  } catch {
    return false;
  }
}

function ensureExtraWorkbench(list) {
  const items = Array.isArray(list) ? [...list] : [];
  if (!items.length) {
    items.push(createWorkbenchEntry(items, 'Desktop 1'));
  }
  const emptyCount = items.filter((w) => !workbenchHasPanels(w.id)).length;
  if (emptyCount === 0 || (items.length === 1 && emptyCount === 1)) {
    items.push(createWorkbenchEntry(items));
  }
  return items;
}

function initWorkbenches() {
  let list = loadWorkbenchesFromStorage();
  let activeId = loadSetting(ACTIVE_WORKBENCH_KEY, '');
  if (!list.length) {
    list = [createWorkbenchEntry(list, 'Desktop 1')];
    activeId = list[0].id;
  }
  list = ensureExtraWorkbench(list);
  if (!activeId || !list.find((w) => w.id === activeId)) {
    activeId = list[0]?.id || '';
  }
  state.workbenches.list = list;
  state.workbenches.activeId = activeId;
  saveWorkbenchesToStorage(list, activeId);
  // Migrate legacy single-workbench storage into the active workbench.
  try {
    const legacyPanels = localStorage.getItem(PANEL_STORAGE_KEY);
    const targetKey = activeId ? workbenchPanelKeyFor(activeId) : '';
    if (legacyPanels && targetKey && !localStorage.getItem(targetKey)) {
      localStorage.setItem(targetKey, legacyPanels);
      localStorage.removeItem(PANEL_STORAGE_KEY);
    }
  } catch {}
  try {
    const legacySnaps = localStorage.getItem(WORKBENCH_SNAPSHOTS_KEY);
    const targetKey = activeId ? workbenchSnapshotKeyFor(activeId) : '';
    if (legacySnaps && targetKey && !localStorage.getItem(targetKey)) {
      localStorage.setItem(targetKey, legacySnaps);
      localStorage.removeItem(WORKBENCH_SNAPSHOTS_KEY);
    }
  } catch {}
}

function getActiveWorkbenchId() {
  return state.workbenches.activeId || state.workbenches.list[0]?.id || '';
}

function setActiveWorkbenchId(id) {
  const next = String(id || '').trim();
  if (!next) return;
  state.workbenches.activeId = next;
  saveWorkbenchesToStorage(state.workbenches.list, next);
}

function loadWorkbenchGroups() {
  try {
    const raw = localStorage.getItem(WORKBENCH_GROUPS_KEY);
    const items = raw ? JSON.parse(raw) : [];
    return Array.isArray(items) ? items : [];
  } catch {
    return [];
  }
}

function saveWorkbenchGroups(items) {
  try {
    localStorage.setItem(WORKBENCH_GROUPS_KEY, JSON.stringify(items || []));
  } catch {}
}

function setStartupWorkbenchGroupId(id) {
  saveSetting(WORKBENCH_GROUP_STARTUP_KEY, id || '');
}

if (window.qt && window.QWebChannel) {
  new QWebChannel(window.qt.webChannelTransport, (channel) => {
    state.host = channel.objects.host || null;
    initBridgeFromHost();
  });
}

const missionInput = document.getElementById('missionInput');
const runBtn = document.getElementById('runBtn');
const statusPill = document.getElementById('statusPill');
const statusPopover = document.getElementById('statusPopover');
const statusMeta = document.getElementById('statusMeta');
const statusLog = document.getElementById('statusLog');
const statusCopy = document.getElementById('statusCopy');
const statusClear = document.getElementById('statusClear');
const statusClose = document.getElementById('statusClose');
const statusStrip = document.getElementById('statusStrip');
const adaptiveBar = document.getElementById('adaptiveBar');
const adaptiveIcon = document.getElementById('adaptiveIcon');
const adaptiveTitle = document.getElementById('adaptiveTitle');
const adaptiveSubtitle = document.getElementById('adaptiveSubtitle');
const adaptiveControls = document.getElementById('adaptiveControls');
const adaptiveProgress = document.getElementById('adaptiveProgress');
const adaptiveProgressFill = document.getElementById('adaptiveProgressFill');
const adaptiveProgressCurrent = document.getElementById('adaptiveProgressCurrent');
const adaptiveProgressDuration = document.getElementById('adaptiveProgressDuration');
const bridgeLabel = document.getElementById('bridgeLabel');
const runLabel = document.getElementById('runLabel');
const panelsBtn = document.getElementById('panelsBtn');
const appsBtn = document.getElementById('appsBtn');
const helpBtn = document.getElementById('helpBtn');
const fullscreenBtn = document.getElementById('fullscreenBtn');
const screensaver = document.getElementById('screensaver');
const screensaverFrame = document.getElementById('screensaverFrame');
const panelsMenu = document.getElementById('panelsMenu');
const appsMenu = document.getElementById('appsMenu');
const appsMenuList = document.getElementById('appsMenuList');
const appsMenuSearch = document.getElementById('appsMenuSearch');
const appsMenuStatus = document.getElementById('appsMenuStatus');
const appsMenuDetach = document.getElementById('appsMenuDetach');
const appsContextMenu = document.getElementById('appsContextMenu');
const canvas = document.getElementById('canvas');
const smartSearch = document.getElementById('smartSearch');
const approvalOverlay = document.getElementById('approvalOverlay');
const approvalCmd = document.getElementById('approvalCmd');
const approvalCwd = document.getElementById('approvalCwd');
const approvalRisk = document.getElementById('approvalRisk');
const approveOnce = document.getElementById('approveOnce');
const approveSession = document.getElementById('approveSession');
const approveAlways = document.getElementById('approveAlways');
const approveDeny = document.getElementById('approveDeny');
const workbenchOverlay = document.getElementById('workbenchOverlay');
const nativeZonesOverlay = document.getElementById('nativeZonesOverlay');
const workbenchOverlayImg = document.getElementById('workbenchOverlayImg');
const gridOverlay = document.getElementById('uiGridOverlay');

if (state.bridge.url) bridgeLabel.textContent = state.bridge.url;

async function submitRun(prompt, options) {
  if (!prompt) return null;
  if (!state.bridge.url || !state.bridge.token) {
    ensureBridgeReady();
    state.pendingPrompt = { prompt, options };
    setStatus('Bridge not configured yet. Waiting for token…');
    return null;
  }
  const runOptions = {
    ui_target: "starky",
    ui_panel: "auto",
    ...(options || {})
  };
  const hasController = Object.prototype.hasOwnProperty.call(runOptions, "controller");
  const hasExplicitController = Object.prototype.hasOwnProperty.call(runOptions, "sparrow")
    || Object.prototype.hasOwnProperty.call(runOptions, "hummingbird");
  if (!hasController && !hasExplicitController) {
    if ((runOptions.ui_target || '').toLowerCase() === 'starky') {
      runOptions.controller = "sparrow";
    } else {
      runOptions.controller = "hummingbird";
    }
  }
  const skipTrainer = Boolean(runOptions.skipTrainer);
  if (Object.prototype.hasOwnProperty.call(runOptions, "skipTrainer")) {
    delete runOptions.skipTrainer;
  }
  if (Object.prototype.hasOwnProperty.call(runOptions, "skipLocal")) {
    delete runOptions.skipLocal;
  }
  const runContext = Object.prototype.hasOwnProperty.call(runOptions, "context")
    ? runOptions.context || ""
    : buildGuiContext();
  if (Object.prototype.hasOwnProperty.call(runOptions, "context")) {
    delete runOptions.context;
  }
  const payload = {
    prompt,
    context: runContext,
    options: runOptions
  };
  const res = await fetch(`${state.bridge.url}/v1/run`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      Authorization: `Bearer ${state.bridge.token}`
    },
    body: JSON.stringify(payload)
  });
  if (!res.ok) {
    setStatus(`Run failed: ${res.status}`);
    return null;
  }
  const obj = await res.json();
  runLabel.textContent = obj.run_id || '-';
  state.latestRunId = obj.run_id || null;
  updateStatusMeta();
  setStatus(`Accepted: ${obj.run_id}`);
  const runId = obj.run_id || 'run';
  state.runMeta.set(runId, {
    prompt,
    controller: String(runOptions.controller || ""),
    actions: [],
    skipTrainer,
    registryBefore: state.starkyApps.length,
    likelyAppGen: /(^\s*\/appgen\b)|\b(make|build|create|generate|design)\b.*\b(app|application|project|game|tool|ui|gui|dashboard|website|web\s*app)\b/i.test(prompt),
  });
  const view = createRunPanel(runId, prompt);
  state.runView = view;
  scheduleRunView(runId, view);
  appendLog(view, 'outputs', `[${new Date().toISOString()}] queued: ${prompt}`);
  updatePipeline(view, 'queued', 'active');
  startPolling(obj.run_id, view);
  setTimeout(() => setStatus('Ready'), 1200);
  return obj.run_id || null;
}

function loadSparrowTrainerState() {
  try {
    const raw = localStorage.getItem('starkygui.sparrowTrainer');
    state.sparrowTrainer.enabled = raw === 'on';
  } catch {}
}

function loadRunViewState() {
  try {
    const raw = localStorage.getItem('starkygui.runViewAutoOpen');
    state.runViewAutoOpen = raw ? raw !== 'off' : false;
  } catch {}
}

function setRunViewAutoOpen(enabled) {
  state.runViewAutoOpen = Boolean(enabled);
  try {
    localStorage.setItem('starkygui.runViewAutoOpen', state.runViewAutoOpen ? 'on' : 'off');
  } catch {}
  if (state.runViewToggle) {
    state.runViewToggle.textContent = `Run view: ${state.runViewAutoOpen ? 'auto' : 'manual'}`;
  }
  if (!state.runViewAutoOpen) {
    for (const panel of state.runPanels.values()) {
      if (panel) panel.style.display = 'none';
    }
  }
}

function setSparrowTrainerEnabled(enabled) {
  state.sparrowTrainer.enabled = Boolean(enabled);
  try {
    localStorage.setItem('starkygui.sparrowTrainer', state.sparrowTrainer.enabled ? 'on' : 'off');
  } catch {}
  renderSparrowTrainerUI();
}

function setSparrowTrainerPending(pending) {
  state.sparrowTrainer.pending = pending || null;
  renderSparrowTrainerUI();
}

function recordSparrowAction(runId, action) {
  if (!runId || !action) return;
  const meta = state.runMeta.get(runId);
  if (!meta) return;
  if ((meta.controller || '') !== 'sparrow') return;
  if (!meta.actions.includes(action)) {
    meta.actions.push(action);
  }
}

function queueSparrowTrainerReview(runId) {
  const meta = state.runMeta.get(runId);
  if (!meta) return;
  if ((meta.controller || '') !== 'sparrow') return;
  if (!state.sparrowTrainer.enabled) return;
  if (meta.skipTrainer) return;
  const prompt = (meta.prompt || '').trim();
  if (!prompt || prompt.toLowerCase().startsWith('learn ')) return;
  if (!meta.actions.length) return;
  const waitForAppgen = meta.actions.some((a) => a.startsWith('/sparrow appgen'));
  if (waitForAppgen) {
    setSparrowTrainerPending({
      prompt,
      actions: meta.actions.slice(),
      waitFor: 'appgen',
    });
    return;
  }
  setSparrowTrainerPending({
    prompt,
    actions: meta.actions.slice(),
    waitFor: null,
  });
}

function formatLearnCommand(prompt, actions) {
  const safePrompt = String(prompt || '').replace(/\"/g, '\\"');
  const joined = actions.join('; ');
  return `learn \"${safePrompt}\" => ${joined}`;
}

function trainSparrowRule(prompt, actions, skipTrainer = true) {
  if (!prompt || !actions.length) return;
  const cmd = formatLearnCommand(prompt, actions);
  submitRun(cmd, {
    controller: "sparrow",
    ui_target: "starky",
    ui_panel: "auto",
    context: "",
    skipTrainer,
  });
}

function renderSparrowTrainerUI() {
  const ui = state.sparrowTrainerUi;
  if (!ui) return;
  const { toggleBtn, status, review, promptEl, actionsList, decisionRow, fixRow, commandsInput } = ui;
  toggleBtn.textContent = `Dev trainer: ${state.sparrowTrainer.enabled ? 'on' : 'off'}`;
  const pending = state.sparrowTrainer.pending;
  if (!state.sparrowTrainer.enabled) {
    status.textContent = 'Trainer off.';
    review.classList.add('hidden');
    decisionRow.classList.add('hidden');
    fixRow.classList.add('hidden');
    return;
  }
  if (!pending) {
    status.textContent = 'Trainer ready. Submit a request to learn.';
    review.classList.add('hidden');
    decisionRow.classList.add('hidden');
    fixRow.classList.add('hidden');
    return;
  }
  if (pending.waitFor === 'appgen') {
    status.textContent = 'Waiting for app generation to finish...';
    review.classList.add('hidden');
    decisionRow.classList.add('hidden');
    fixRow.classList.add('hidden');
    return;
  }
  status.textContent = 'Did Sparrow complete this request correctly?';
  promptEl.textContent = pending.prompt || '—';
  actionsList.innerHTML = '';
  for (const action of pending.actions || []) {
    const row = document.createElement('div');
    row.className = 'list-item';
    row.textContent = action;
    actionsList.appendChild(row);
  }
  commandsInput.value = (pending.actions || []).join('; ');
  review.classList.remove('hidden');
  decisionRow.classList.remove('hidden');
  fixRow.classList.add('hidden');
}

function slugifyPanelTitle(title) {
  return String(title || '')
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '_')
    .replace(/^_+|_+$/g, '');
}

function formatDuration(ms) {
  const total = Math.max(0, Math.floor(ms / 1000));
  const hrs = Math.floor(total / 3600);
  const mins = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  if (hrs > 0) {
    return `${hrs}:${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`;
  }
  return `${mins}:${String(secs).padStart(2, '0')}`;
}

function clearAdaptiveControls() {
  if (!adaptiveControls) return;
  adaptiveControls.innerHTML = '';
}

function updateAdaptiveBar() {
  if (!adaptiveBar) return;
  if (!adaptiveControls) return;
  let mode = null;
  if (adaptiveState.media.active) {
    mode = 'media';
  } else if (adaptiveState.timer.active) {
    mode = 'timer';
  }
  if (!mode) {
    adaptiveBar.classList.add('hidden');
    clearAdaptiveControls();
    return;
  }
  adaptiveBar.classList.remove('hidden');
  clearAdaptiveControls();
  if (mode === 'media') {
    if (adaptiveIcon) adaptiveIcon.textContent = '♪';
    if (adaptiveTitle) adaptiveTitle.textContent = adaptiveState.media.title || 'Now playing';
    if (adaptiveSubtitle) adaptiveSubtitle.textContent = adaptiveState.media.subtitle || '—';
    if (adaptiveProgress) {
      const hasDuration = (adaptiveState.media.durationMs || 0) > 0;
      adaptiveProgress.classList.toggle('hidden', !hasDuration);
    }
    if (adaptiveProgressFill) {
      const pct = Math.max(0, Math.min(1, adaptiveState.media.progress || 0)) * 100;
      adaptiveProgressFill.style.width = `${pct}%`;
    }
    if (adaptiveProgressCurrent) {
      adaptiveProgressCurrent.textContent = formatDuration(adaptiveState.media.positionMs || 0);
    }
    if (adaptiveProgressDuration) {
      adaptiveProgressDuration.textContent = formatDuration(adaptiveState.media.durationMs || 0);
    }
    const prev = document.createElement('button');
    prev.textContent = 'Prev';
    prev.addEventListener('click', () => adaptiveState.media.onPrev && adaptiveState.media.onPrev());
    const toggle = document.createElement('button');
    toggle.textContent = adaptiveState.media.playing ? 'Pause' : 'Play';
    toggle.addEventListener('click', () => adaptiveState.media.onToggle && adaptiveState.media.onToggle());
    const next = document.createElement('button');
    next.textContent = 'Next';
    next.addEventListener('click', () => adaptiveState.media.onNext && adaptiveState.media.onNext());
    const end = document.createElement('button');
    end.textContent = 'End';
    end.addEventListener('click', () => adaptiveState.media.onEnd && adaptiveState.media.onEnd());
    adaptiveControls.appendChild(prev);
    adaptiveControls.appendChild(toggle);
    adaptiveControls.appendChild(next);
    adaptiveControls.appendChild(end);
  } else if (mode === 'timer') {
    if (adaptiveProgress) adaptiveProgress.classList.add('hidden');
    const label = adaptiveState.timer.label || (adaptiveState.timer.mode === 'alarm' ? 'Alarm' : 'Timer');
    if (adaptiveIcon) adaptiveIcon.textContent = adaptiveState.timer.mode === 'alarm' ? '⏰' : '⏱';
    if (adaptiveTitle) adaptiveTitle.textContent = label;
    if (adaptiveSubtitle) adaptiveSubtitle.textContent = formatDuration(adaptiveState.timer.remainingMs);
    if (adaptiveState.timer.mode === 'alarm') {
      const dismiss = document.createElement('button');
      dismiss.textContent = 'Dismiss';
      dismiss.addEventListener('click', () => adaptiveState.timer.onDismiss && adaptiveState.timer.onDismiss());
      adaptiveControls.appendChild(dismiss);
    } else {
      const pause = document.createElement('button');
      pause.textContent = 'Pause';
      pause.addEventListener('click', () => adaptiveState.timer.onPause && adaptiveState.timer.onPause());
      const resume = document.createElement('button');
      resume.textContent = 'Resume';
      resume.addEventListener('click', () => adaptiveState.timer.onResume && adaptiveState.timer.onResume());
      const stop = document.createElement('button');
      stop.textContent = 'Stop';
      stop.addEventListener('click', () => adaptiveState.timer.onStop && adaptiveState.timer.onStop());
      adaptiveControls.appendChild(pause);
      adaptiveControls.appendChild(resume);
      adaptiveControls.appendChild(stop);
    }
  }
}

function registerPluginPanel(panel, title) {
  if (!panel) return;
  const slug = slugifyPanelTitle(title);
  if (!slug) return;
  const key = `plugin_${slug}`;
  panel.dataset.panelKey = key;
  panel.dataset.panelKind = 'plugin';
  state.pluginPanels.set(key, panel);
}

window.Starky = {
  plugins: [],
  registerPlugin(plugin) {
    if (!plugin || !plugin.id) return;
    this.plugins.push(plugin);
  },
  resetPlugins() {
    this.plugins = [];
  },
  addPanel(title, node) {
    const panel = createPanel(title, node);
    registerPluginPanel(panel, title);
    panel.style.left = '100px';
    panel.style.top = '100px';
    panel.style.width = '420px';
    panel.style.height = '260px';
    canvas.appendChild(panel);
    autoArrange(state.layout);
    persistPanels();
    triggerWorkbenchTransition();
  },
  runPrompt(prompt, options) {
    if (tryLocalSparrow(prompt, options || {})) {
      return Promise.resolve('local');
    }
    return submitRun(prompt, options);
  },
  openBrowser(url) {
    ensureStarkyBrowser(url || '');
  },
  openApps() {
    showPanel('apps');
  },
  openApp(app) {
    if (app) openAppInStarky(app);
  },
  openPanel(keyOrName) {
    if (!keyOrName) return null;
    const key = String(keyOrName).toLowerCase();
    return showPanel(key) || resolvePanelByName(keyOrName);
  },
  listPanels() {
    return listPanelDescriptors();
  },
  getPanelHelpContext(panelKey) {
    return getPanelHelpContext(panelKey);
  },
  captureWorkbench() {
    return hostCall('capture_workbench').then((b64) => {
      const raw = String(b64 || '').trim();
      if (!raw) return '';
      return `data:image/png;base64,${raw}`;
    });
  },
  openHelp(request) {
    const req = request || {};
    const panel = showPanel('help') || showPanel('plugins');
    const panels = listPanelDescriptors();
    const requested = String(req.targetKey || req.panelKey || '').trim();
    const hasPanel = (key) => panels.some((p) => p.key === key);
    let target = requested && hasPanel(requested) ? requested : '';
    if (!target && state.lastInteractedPanelKey && hasPanel(state.lastInteractedPanelKey)) {
      target = state.lastInteractedPanelKey;
    }
    if (!target) {
      target = pickBestHelpTarget(panels);
    }
    const payload = {
      ...req,
      targetKey: target,
      panels,
    };
    window.dispatchEvent(new CustomEvent('starky:help-request', { detail: payload }));
    return panel || null;
  },
  getBaseDir() {
    return state.baseDir || '';
  },
  requestFreePort() {
    return requestFreePort();
  },
  launchLocalServer(opts) {
    const cfg = opts || {};
    const path = cfg.path || '';
    const runCmd = cfg.runCmd || '';
    const port = Number(cfg.port || 0);
    if (!path || !runCmd) return false;
    if (!state.host || !state.host.open_app) return false;
    const finalCmd = port ? injectPortIntoRunCmd(runCmd, port) : runCmd;
    state.host.open_app(path, finalCmd);
    return true;
  },
  stopLocalServer(path) {
    if (!path) return false;
    if (!state.host || !state.host.stop_app) return false;
    state.host.stop_app(path);
    return true;
  },
  notify(text) {
    if (!text) return;
    setStatus(text);
    setTimeout(() => setStatus('Ready'), 1600);
  },
  adaptive: {
    setMedia(payload) {
      const data = payload || {};
      adaptiveState.media.active = Boolean(data.active);
      adaptiveState.media.playing = Boolean(data.playing);
      adaptiveState.media.title = data.title || '';
      adaptiveState.media.subtitle = data.subtitle || '';
      adaptiveState.media.progress = Number(data.progress || 0);
      adaptiveState.media.positionMs = Number(data.positionMs || 0);
      adaptiveState.media.durationMs = Number(data.durationMs || 0);
      adaptiveState.media.onPrev = typeof data.onPrev === 'function' ? data.onPrev : null;
      adaptiveState.media.onNext = typeof data.onNext === 'function' ? data.onNext : null;
      adaptiveState.media.onToggle = typeof data.onToggle === 'function' ? data.onToggle : null;
      adaptiveState.media.onEnd = typeof data.onEnd === 'function' ? data.onEnd : null;
      updateAdaptiveBar();
    },
    clearMedia() {
      adaptiveState.media.active = false;
      adaptiveState.media.playing = false;
      adaptiveState.media.progress = 0;
      adaptiveState.media.positionMs = 0;
      adaptiveState.media.durationMs = 0;
      adaptiveState.media.onEnd = null;
      updateAdaptiveBar();
    },
    setTimer(payload) {
      const data = payload || {};
      adaptiveState.timer.active = Boolean(data.active);
      adaptiveState.timer.mode = data.mode || 'timer';
      adaptiveState.timer.label = data.label || '';
      adaptiveState.timer.remainingMs = Number(data.remainingMs || 0);
      adaptiveState.timer.onPause = typeof data.onPause === 'function' ? data.onPause : null;
      adaptiveState.timer.onResume = typeof data.onResume === 'function' ? data.onResume : null;
      adaptiveState.timer.onStop = typeof data.onStop === 'function' ? data.onStop : null;
      adaptiveState.timer.onDismiss = typeof data.onDismiss === 'function' ? data.onDismiss : null;
      updateAdaptiveBar();
    },
    clearTimer() {
      adaptiveState.timer.active = false;
      updateAdaptiveBar();
    },
  },
  logs: {
    getHistory() {
      return logHistory.slice();
    },
    subscribe(cb) {
      if (typeof cb !== 'function') return () => {};
      logSubscribers.add(cb);
      return () => logSubscribers.delete(cb);
    },
    clear() {
      clearLogHistory();
    },
  },
  uiGrid: {
    enable: showGrid,
    disable: hideGrid,
    toggle: () => (gridState.enabled ? hideGrid() : showGrid()),
    setTarget: (target) => setGridTarget(target),
    target: () => gridState.target,
    targets: () => listGridTargets(),
    set: (cols, rows) => setGridConfig(cols, rows),
    density: (targetCell) => setGridDensity(targetCell),
    zoom: (label, cols, rows) => enableGridZoom(label, cols, rows),
    zoomOff: () => disableGridZoom(),
    status: () => ({
      enabled: gridState.enabled,
      target: gridState.target,
      targetLabel: getGridTargetLabel(gridState.target),
      cols: gridState.activeCols,
      rows: gridState.activeRows,
      targetCell: gridState.targetCell,
      zoom: gridState.zoom.enabled ? { ...gridState.zoom } : null,
    }),
    click: (label, subX, subY) => {
      const cell = parseGridLabel(label);
      if (!cell) return false;
      if (cell.col >= gridState.activeCols || cell.row >= gridState.activeRows) return false;
      const pt = gridCellToPoint(cell.col, cell.row, subX, subY);
      return clickAtPoint(pt.x, pt.y);
    },
    clickAt: (x, y) => clickAtPoint(x, y),
    capture: captureGrid,
  },
};

function initBridgeFromHost() {
  if (!state.host) return;
  if (state.host.get_bridge_url) {
    state.host.get_bridge_url((url) => {
      if (url) {
        state.bridge.url = url;
        bridgeLabel.textContent = url;
      }
      updateStatusMeta();
      if (state.bridge.token) healthCheck();
      flushPendingPrompt();
      refreshWebPanelMode();
    });
  }
  if (state.host.get_bridge_token) {
    state.host.get_bridge_token((token) => {
      if (token) state.bridge.token = token;
      updateStatusMeta();
      if (state.bridge.url && state.bridge.token) healthCheck();
      flushPendingPrompt();
      refreshWebPanelMode();
    });
  }
  if (state.host.get_base_dir) {
    state.host.get_base_dir((base) => {
      if (base) state.baseDir = base;
      refreshAppEmbeds();
      loadSavedAppsRegistry();
      loadAppHostState();
      refreshNativeApps().catch(() => {});
      syncFullscreenState().catch(() => {});
      applyDisplaySettings().catch(() => {});
      refreshDisplayInfo().catch(() => {});
    });
  }
  if (state.host.get_app_host_url) {
    state.host.get_app_host_url((url) => {
      if (url) state.appHostUrl = url;
      refreshAppEmbeds();
    });
  }
  attachHostSignals();
}

async function applyDisplaySettings() {
  if (!state.host || !state.host.set_display_mode) return false;
  const mode = state.settings.displayMode || 'single';
  const screen = state.settings.displayScreen || 'primary';
  try {
    return await hostCall('set_display_mode', mode, screen);
  } catch {
    return false;
  }
}

async function setDisplayMode(mode, screen) {
  const m = mode === 'span' ? 'span' : 'single';
  const s = screen || 'primary';
  state.settings.displayMode = m;
  state.settings.displayScreen = s;
  saveSetting('starky.display.mode', m);
  saveSetting('starky.display.screen', s);
  return applyDisplaySettings();
}

async function refreshDisplayInfo() {
  state.viewGeometry = null;
  if (state.host && state.host.get_view_geometry) {
    try {
      const rawView = await hostCall('get_view_geometry');
      const vg = typeof rawView === 'string' ? JSON.parse(rawView || '{}') : rawView;
      if (vg && Number.isFinite(vg.x) && Number.isFinite(vg.y) && Number.isFinite(vg.w) && Number.isFinite(vg.h)) {
        state.viewGeometry = vg;
      }
    } catch {}
  }
  if (!(state.host && state.host.list_displays)) {
    state.displayInfo = [];
    computeNativeZones();
    return [];
  }
  try {
    const raw = await hostCall('list_displays');
    const screens = typeof raw === 'string' ? JSON.parse(raw) : raw;
    state.displayInfo = Array.isArray(screens) ? screens : [];
  } catch {
    state.displayInfo = [];
  }
  computeNativeZones();
  return state.displayInfo;
}

function computeNativeZones() {
  if (!nativeZonesOverlay) return;
  const rect = canvas.getBoundingClientRect();
  if (rect.width <= 1 || rect.height <= 1) return;
  const zones = [];
  const regions = [];
  const screens = Array.isArray(state.displayInfo) ? state.displayInfo : [];
  const viewGeom = state.viewGeometry;
  if (screens.length) {
    const minX = Math.min(...screens.map((s) => s.geometry?.x ?? 0));
    const minY = Math.min(...screens.map((s) => s.geometry?.y ?? 0));
    const maxR = Math.max(...screens.map((s) => (s.geometry?.x ?? 0) + (s.geometry?.w ?? 0)));
    const maxB = Math.max(...screens.map((s) => (s.geometry?.y ?? 0) + (s.geometry?.h ?? 0)));
    const totalW = Math.max(1, maxR - minX);
    const totalH = Math.max(1, maxB - minY);
    const viewX = viewGeom?.x ?? minX;
    const viewY = viewGeom?.y ?? minY;
    const viewW = viewGeom?.w ?? totalW;
    const viewH = viewGeom?.h ?? totalH;
    const scaleX = rect.width / Math.max(1, viewW);
    const scaleY = rect.height / Math.max(1, viewH);
    screens.forEach((scr, idx) => {
      const g = scr.geometry || {};
      const ix = Math.max(g.x, viewX);
      const iy = Math.max(g.y, viewY);
      const ir = Math.min(g.x + g.w, viewX + viewW);
      const ib = Math.min(g.y + g.h, viewY + viewH);
      const iw = Math.max(0, ir - ix);
      const ih = Math.max(0, ib - iy);
      if (iw <= 0 || ih <= 0) return;
      const sx = (ix - viewX) * scaleX;
      const sy = (iy - viewY) * scaleY;
      const sw = iw * scaleX;
      const sh = ih * scaleY;
      regions.push({ id: `scr${idx}`, x: sx, y: sy, w: sw, h: sh, screen: idx });
      const half = sw / 2;
      zones.push({ id: `scr${idx}_left`, x: sx, y: sy, w: half, h: sh, screen: idx, side: 'left' });
      zones.push({ id: `scr${idx}_right`, x: sx + half, y: sy, w: half, h: sh, screen: idx, side: 'right' });
    });
  } else {
    const half = rect.width / 2;
    regions.push({ id: 'scr0', x: 0, y: 0, w: rect.width, h: rect.height, screen: 0 });
    zones.push({ id: 'scr0_left', x: 0, y: 0, w: half, h: rect.height, screen: 0, side: 'left' });
    zones.push({ id: 'scr0_right', x: half, y: 0, w: half, h: rect.height, screen: 0, side: 'right' });
  }
  state.nativeZones = zones;
  state.monitorRegions = regions;
  renderNativeZones();
}

function renderNativeZones() {
  if (!nativeZonesOverlay) return;
  nativeZonesOverlay.innerHTML = '';
  for (const z of state.nativeZones || []) {
    const div = document.createElement('div');
    div.className = 'native-zone';
    div.dataset.zoneId = z.id;
    div.style.left = `${z.x}px`;
    div.style.top = `${z.y}px`;
    div.style.width = `${z.w}px`;
    div.style.height = `${z.h}px`;
    if (DEBUG_NATIVE_ZONES) {
      const label = document.createElement('div');
      label.className = 'native-zone-label';
      label.textContent = `${z.id} (${Math.round(z.x)},${Math.round(z.y)} ${Math.round(z.w)}x${Math.round(z.h)})`;
      div.appendChild(label);
    }
    nativeZonesOverlay.appendChild(div);
  }
}

function getActiveWorkbenchKey() {
  return getActiveWorkbenchId() || 'default';
}

function getZoneAssignments() {
  const key = getActiveWorkbenchKey();
  if (!state.nativeZoneAssignments[key]) state.nativeZoneAssignments[key] = {};
  return state.nativeZoneAssignments[key];
}

function getAssignedZone(key) {
  const assigned = getZoneAssignments();
  const zoneId = assigned[key];
  return zoneId && zoneById(zoneId) ? zoneId : '';
}

function getNextFreeZoneId() {
  const assigned = getZoneAssignments();
  const used = new Set(Object.values(assigned));
  const zones = state.nativeZones || [];
  const free = zones.find((z) => !used.has(z.id));
  return free ? free.id : '';
}

function assignZone(key, zoneId) {
  if (!key || !zoneId) return;
  const assigned = getZoneAssignments();
  assigned[key] = zoneId;
}

function zoneById(zoneId) {
  return (state.nativeZones || []).find((z) => z.id === zoneId) || null;
}

function showNativeZonePicker() {
  if (!nativeZonesOverlay) return Promise.resolve('');
  nativeZonesOverlay.classList.remove('hidden');
  let active = '';
  const setActive = (id) => {
    if (active === id) return;
    active = id;
    for (const node of nativeZonesOverlay.children) {
      const isActive = node.dataset.zoneId === active;
      node.classList.toggle('active', isActive);
    }
  };
  const onMove = (e) => {
    const target = e.target?.closest?.('.native-zone');
    setActive(target?.dataset?.zoneId || '');
  };
  const onClick = (e) => {
    const target = e.target?.closest?.('.native-zone');
    if (target?.dataset?.zoneId) {
      cleanup();
      resolve(target.dataset.zoneId);
    }
  };
  const onContext = (e) => {
    e.preventDefault();
    cleanup();
    resolve('');
  };
  let resolve;
  const cleanup = () => {
    nativeZonesOverlay.classList.add('hidden');
    nativeZonesOverlay.removeEventListener('mousemove', onMove);
    nativeZonesOverlay.removeEventListener('click', onClick);
    nativeZonesOverlay.removeEventListener('contextmenu', onContext);
    for (const node of nativeZonesOverlay.children) node.classList.remove('active');
  };
  nativeZonesOverlay.addEventListener('mousemove', onMove);
  nativeZonesOverlay.addEventListener('click', onClick);
  nativeZonesOverlay.addEventListener('contextmenu', onContext);
  return new Promise((res) => {
    resolve = res;
  });
}

function ensureZoneForKey(key, allowSwitch = true) {
  if (!key) return '';
  const existing = getAssignedZone(key);
  if (existing) return existing;
  let zoneId = getNextFreeZoneId();
  if (!zoneId && allowSwitch) {
    switchWorkbenchByDelta(1);
    computeNativeZones();
    zoneId = getNextFreeZoneId();
  }
  if (zoneId) assignZone(key, zoneId);
  return zoneId;
}

async function pickZoneForKey(key) {
  const existing = getAssignedZone(key);
  if (existing) return existing;
  await refreshDisplayInfo();
  const picked = await showNativeZonePicker();
  if (picked) {
    assignZone(key, picked);
    return picked;
  }
  return '';
}

function placeNativePanelInZone(panel, zoneId) {
  if (!panel || !zoneId) return;
  const z = zoneById(zoneId);
  if (!z) return;
  panel.dataset.nativeZoneId = zoneId;
  panel.style.left = `${Math.round(z.x)}px`;
  panel.style.top = `${Math.round(z.y)}px`;
  panel.style.width = `${Math.round(z.w)}px`;
  panel.style.height = `${Math.round(z.h)}px`;
  scheduleNativePanelSyncByPanel(panel);
}

async function ensurePanelZone(panel) {
  if (!panel) return '';
  const key = panel.dataset.panelKey || '';
  if (!key) return '';
  let zoneId = getAssignedZone(key);
  if (!zoneId) {
    await refreshDisplayInfo();
    zoneId = await pickZoneForKey(key);
  }
  if (zoneId) {
    assignZone(key, zoneId);
    placeNativePanelInZone(panel, zoneId);
    autoArrange(state.layout);
    scheduleNativePanelSyncByPanel(panel);
  }
  return zoneId;
}

function ensureBridgeReady(retries = 6) {
  if (state.bridge.url && state.bridge.token) return;
  initBridgeFromHost();
  if (retries > 0) {
    setTimeout(() => ensureBridgeReady(retries - 1), 500);
  }
}

function flushPendingPrompt() {
  if (!state.pendingPrompt) return;
  if (!state.bridge.url || !state.bridge.token) return;
  const pending = state.pendingPrompt;
  state.pendingPrompt = null;
  submitRun(pending.prompt, pending.options);
}

function attachHostSignals() {
  if (!state.host || state.hostSignalsReady) return;
  state.hostSignalsReady = true;
  if (state.host.appStatus && state.host.appStatus.connect) {
    state.host.appStatus.connect((msg) => {
      if (msg) setStatus(`App: ${sanitizeStatusMessage(msg)}`);
      handleAppStatusFallback(msg);
    });
  }
  if (state.host.appEvent && state.host.appEvent.connect) {
    state.host.appEvent.connect((projectDir, msg) => {
      handleAppEvent(projectDir, msg);
    });
  }
  if (state.host.appUrl && state.host.appUrl.connect) {
    state.host.appUrl.connect((projectDir, url) => {
      handleAppUrl(projectDir, url);
    });
  }
}

const BASE_GUI_CONTEXT = [
  'This request runs inside StarkyGUI, a mission-first adaptive shell.',
  'Tailor outputs and UI to fit StarkyGUI panels and workflows.',
  'Prefer clear panel separation for multiple apps or views.',
  'Sparrow is the StarkyGUI controller; Hummingbird is the CLI controller.',
  'If the user asks for host/CLI-only actions, tell them to use the "hummingbird:" prefix.',
  'There is a Help panel that provides in-context guidance; open it with "/sparrow panel help".',
  'When generating apps/plugins, add data-starky-help and data-starky-help-section hints to key controls.',
  'Apps can register extra help hints via window.StarkyHelp.register({ panelKey, hints: [...] }).'
].join(' ');

const SPARROW_COMMANDS = [
  '/sparrow panel PANEL',
  '/sparrow panel move PANEL X Y',
  '/sparrow panel resize PANEL W H',
  '/sparrow arrange auto|side|stack|grid',
  '/sparrow web QUERY|URL',
  '/sparrow browser QUERY|URL',
  '/sparrow apps list',
  '/sparrow apps open NAME',
  '/sparrow apps delete NAME',
  '/sparrow appgen PROMPT',
  '/sparrow plugins open',
  '/sparrow plugins reload',
  '/sparrow panel help',
  '/sparrow panel projects',
  '/sparrow help QUESTION',
  '/sparrow help PANEL QUESTION',
  '/sparrow screen capture',
  '/sparrow media panel|play|pause|stop|next|prev|shuffle|repeat',
  '/sparrow native refresh',
  '/sparrow native find NAME',
  '/sparrow native add NAME',
  '/sparrow native attach NAME',
  '/sparrow native focus NAME',
  '/sparrow native relaunch NAME',
  '/sparrow workspace list',
  '/sparrow workspace save NAME',
  '/sparrow workspace restore NAME|ID',
  '/sparrow notify TEXT',
  '/sparrow grid on|off',
  '/sparrow ui grid on|off|set|density|zoom|unzoom',
  '/sparrow ui click-grid CELL [subX subY]',
  '/sparrow ui click-at relX relY',
  '/sparrow ui click-text TEXT',
  '/sparrow ui type TEXT',
];

function buildGuiContext() {
  const panels = [
    'run', 'runs', 'approvals', 'starky', 'sparrow', 'plugins',
    'help', 'projects', 'apps', 'nativeapps', 'media', 'web', 'workspace',
  ];
  const pluginNames = state.starkyPlugins.map((p) => p.name || p.id).filter(Boolean);
  const builtins = BUILTIN_APPS.map((app) => app.name).filter(Boolean);
  const generated = state.starkyApps.map((app) => app.name).filter(Boolean);
  const lines = [
    BASE_GUI_CONTEXT,
    `Sparrow commands: ${SPARROW_COMMANDS.join(' | ')}`,
    `Panels: ${panels.join(', ')}`,
    builtins.length ? `Built-in apps: ${builtins.join(', ')}` : '',
    generated.length ? `Generated apps: ${generated.join(', ')}` : '',
    pluginNames.length ? `Starky plugins: ${pluginNames.join(', ')}` : '',
  ].filter(Boolean);
  return lines.join(' ');
}

function notifyLogSubscribers(entry) {
  for (const cb of logSubscribers) {
    try { cb(entry); } catch {}
  }
}

function recordLogEntry(entry) {
  if (!entry || !entry.message) return;
  const payload = {
    ts: entry.ts || new Date().toISOString(),
    runId: entry.runId || '',
    stage: entry.stage || 'log',
    level: entry.level || statusLevelFromMessage(entry.message),
    message: String(entry.message || '').trim(),
  };
  if (!payload.message) return;
  logHistory.push(payload);
  if (logHistory.length > LOG_HISTORY_MAX) {
    logHistory.shift();
  }
  notifyLogSubscribers(payload);
}

function clearLogHistory() {
  logHistory.length = 0;
  notifyLogSubscribers({ ts: new Date().toISOString(), runId: '', stage: 'system', level: 'info', message: 'Log cleared' });
}

function statusLevelFromMessage(message) {
  const low = String(message || '').toLowerCase();
  if (!low) return 'info';
  if (low.startsWith('error') || low.includes('failed') || low.includes('traceback')) {
    return 'error';
  }
  if (low.includes('warn') || low.includes('missing') || low.includes('retry')) {
    return 'warn';
  }
  return 'info';
}

function updateStatusMeta() {
  if (!statusMeta) return;
  const runId = state.latestRunId || '-';
  const meta = runId && state.runMeta ? state.runMeta.get(runId) : null;
  const controller = meta && meta.controller ? meta.controller : '-';
  const bridge = state.bridge && state.bridge.url ? state.bridge.url : '-';
  statusMeta.textContent = `Bridge: ${bridge} | Run: ${runId} | Controller: ${controller}`;
}

function renderStatusPopover() {
  if (!statusPopover || !statusLog) return;
  updateStatusMeta();
  statusLog.innerHTML = '';
  if (!statusHistory.length) {
    const empty = document.createElement('div');
    empty.className = 'status-empty';
    empty.textContent = 'No status activity yet.';
    statusLog.appendChild(empty);
    return;
  }
  for (let i = statusHistory.length - 1; i >= 0; i -= 1) {
    const entry = statusHistory[i];
    const row = document.createElement('div');
    row.className = `status-line ${entry.level || 'info'}`;
    const time = document.createElement('div');
    time.className = 'status-time';
    try {
      time.textContent = new Date(entry.ts).toLocaleTimeString();
    } catch {
      time.textContent = entry.ts;
    }
    const msg = document.createElement('div');
    msg.className = 'status-message';
    msg.textContent = entry.message;
    row.appendChild(time);
    row.appendChild(msg);
    statusLog.appendChild(row);
  }
}

function recordStatus(message, level) {
  const msg = String(message || '').trim();
  if (!msg) return;
  if (STATUS_LOG_SKIP.has(msg)) return;
  const lvl = level || statusLevelFromMessage(msg);
  const last = statusHistory[statusHistory.length - 1];
  if (last && last.message === msg && last.level === lvl) return;
  statusHistory.push({ ts: new Date().toISOString(), message: msg, level: lvl });
  if (statusHistory.length > STATUS_HISTORY_MAX) {
    statusHistory.shift();
  }
  if (statusPopoverOpen) {
    renderStatusPopover();
  }
}

function toggleStatusPopover(force) {
  if (!statusPopover) return;
  const shouldOpen = typeof force === 'boolean' ? force : statusPopover.classList.contains('hidden');
  statusPopoverOpen = shouldOpen;
  if (statusPill) statusPill.setAttribute('aria-expanded', shouldOpen ? 'true' : 'false');
  statusPopover.classList.toggle('hidden', !shouldOpen);
  if (shouldOpen) {
    renderStatusPopover();
  }
}

function setStatus(text) {
  const msg = String(text || '');
  statusPill.textContent = msg;
  updateStatusMeta();
  recordStatus(msg);
}

if (statusPill) {
  statusPill.addEventListener('click', (e) => {
    e.stopPropagation();
    toggleStatusPopover();
  });
  statusPill.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      toggleStatusPopover();
    }
  });
}
if (statusClose) {
  statusClose.addEventListener('click', () => toggleStatusPopover(false));
}
if (statusClear) {
  statusClear.addEventListener('click', () => {
    statusHistory.length = 0;
    renderStatusPopover();
  });
}
if (statusCopy) {
  statusCopy.addEventListener('click', async () => {
    const lines = statusHistory.map((entry) => `${entry.ts} ${entry.level}: ${entry.message}`);
    try {
      await navigator.clipboard.writeText(lines.join('\n'));
      setStatus('Status log copied.');
    } catch {
      setStatus('Copy failed.');
    }
  });
}
document.addEventListener('click', (e) => {
  if (!statusPopoverOpen) return;
  if (!statusPopover || !statusPill) return;
  const target = e.target;
  if (statusPopover.contains(target) || statusPill.contains(target)) return;
  toggleStatusPopover(false);
});
document.addEventListener('click', (e) => {
  const target = e.target;
  if (appsMenu && !appsMenu.classList.contains('hidden')) {
    if (appsMenu.contains(target) || appsBtn.contains(target)) return;
    appsMenu.classList.add('hidden');
  }
  if (appsContextMenu && !appsContextMenu.classList.contains('hidden')) {
    if (appsContextMenu.contains(target)) return;
    appsContextMenu.classList.add('hidden');
  }
});
document.addEventListener('keydown', (e) => {
  if (e.key !== 'Escape') return;
  if (!statusPopoverOpen) return;
  toggleStatusPopover(false);
});
document.addEventListener('keydown', (e) => {
  if (e.key !== 'Escape') return;
  if (appsMenu && !appsMenu.classList.contains('hidden')) appsMenu.classList.add('hidden');
  if (appsContextMenu && !appsContextMenu.classList.contains('hidden')) appsContextMenu.classList.add('hidden');
});

let workbenchOverlayTimer = null;
function triggerWorkbenchTransition() {
  if (!workbenchOverlay || !workbenchOverlayImg) return;
  if (!(state.host && state.host.capture_workbench)) return;
  state.host.capture_workbench((data) => {
    if (!data) return;
    workbenchOverlayImg.src = `data:image/png;base64,${data}`;
    workbenchOverlay.classList.remove('hidden');
    workbenchOverlay.classList.add('active');
    if (workbenchOverlayTimer) clearTimeout(workbenchOverlayTimer);
    workbenchOverlayTimer = setTimeout(() => {
      workbenchOverlay.classList.remove('active');
      workbenchOverlay.classList.add('hidden');
    }, 700);
  });
}

function snapshotGridConfig() {
  return {
    cols: gridState.cols,
    rows: gridState.rows,
    auto: gridState.auto,
    targetCell: gridState.targetCell,
    zoom: { ...gridState.zoom },
  };
}

function applyGridConfig(cfg) {
  if (!cfg) return;
  gridState.cols = Math.max(1, Number(cfg.cols) || gridState.cols);
  gridState.rows = Math.max(1, Number(cfg.rows) || gridState.rows);
  gridState.auto = typeof cfg.auto === 'boolean' ? cfg.auto : gridState.auto;
  gridState.targetCell = Math.max(60, Number(cfg.targetCell) || gridState.targetCell);
  if (cfg.zoom) {
    gridState.zoom = {
      enabled: Boolean(cfg.zoom.enabled),
      col: Number(cfg.zoom.col || 0),
      row: Number(cfg.zoom.row || 0),
      cols: Math.max(2, Number(cfg.zoom.cols || 6)),
      rows: Math.max(2, Number(cfg.zoom.rows || 6)),
    };
  }
}

function getGridConfig(target) {
  if (gridTargetConfigs.has(target)) return gridTargetConfigs.get(target);
  const next = {
    cols: GRID_DEFAULT_CONFIG.cols,
    rows: GRID_DEFAULT_CONFIG.rows,
    auto: GRID_DEFAULT_CONFIG.auto,
    targetCell: GRID_DEFAULT_CONFIG.targetCell,
    zoom: { ...GRID_DEFAULT_CONFIG.zoom },
  };
  gridTargetConfigs.set(target, next);
  return next;
}

function setGridTarget(target) {
  if (!target) return false;
  const nextTarget = String(target).trim();
  if (!nextTarget) return false;
  gridTargetConfigs.set(gridState.target, snapshotGridConfig());
  gridState.target = nextTarget;
  saveSetting(GRID_TARGET_KEY, nextTarget);
  applyGridConfig(getGridConfig(nextTarget));
  if (gridState.enabled) buildGridOverlay();
  if (gridState.target !== 'web') {
    state.host?.hide_web_grid?.();
  }
  return true;
}

function getGridTargetLabel(target) {
  if (target === 'canvas') return 'Workbench';
  if (target === 'web') return 'Web panel';
  const panel = state.panels.get(target) || state.pluginPanels.get(target);
  if (panel) {
    const title = panel.querySelector('.panel-title');
    const text = (title?.textContent || '').trim();
    if (text) return text;
  }
  return target;
}

function listGridTargets() {
  const targets = [{ id: 'canvas', label: 'Workbench' }];
  if (state.panels.has('web')) targets.push({ id: 'web', label: 'Web panel' });
  for (const [key, panel] of state.panels.entries()) {
    if (!panel || !panel.isConnected) continue;
    if (key === 'web') continue;
    const title = panel.querySelector('.panel-title');
    const label = (title?.textContent || '').trim() || key;
    targets.push({ id: key, label });
  }
  for (const [key, panel] of state.pluginPanels.entries()) {
    if (!panel || !panel.isConnected) continue;
    const title = panel.querySelector('.panel-title');
    const label = (title?.textContent || '').trim() || key;
    targets.push({ id: key, label });
  }
  return targets;
}

function resolveGridTarget(name) {
  const raw = (name || '').trim().toLowerCase();
  if (!raw) return '';
  if (['canvas', 'workbench', 'desktop', 'board'].includes(raw)) return 'canvas';
  if (['web', 'browser'].includes(raw)) return 'web';
  const panel = resolvePanelByName(raw);
  if (panel) {
    if (panel.dataset && panel.dataset.panelKey) return panel.dataset.panelKey;
    for (const [key, node] of state.pluginPanels.entries()) {
      if (node === panel) return key;
    }
    for (const [key, node] of state.panels.entries()) {
      if (node === panel) return key;
    }
  }
  return '';
}

function getGridTargetRect() {
  const canvasRect = canvas.getBoundingClientRect();
  let rect = canvasRect;
  if (gridState.target !== 'canvas') {
    const panel = state.panels.get(gridState.target) || state.pluginPanels.get(gridState.target);
    if (!panel || panel.style.display === 'none') return null;
    if (gridState.target === 'web') {
      const frame = panel.querySelector('#webFrame');
      rect = frame?.getBoundingClientRect?.() || panel.querySelector('.panel-body')?.getBoundingClientRect?.() || panel.getBoundingClientRect();
    } else if (gridState.target.startsWith('app_') || gridState.target.startsWith('builtin_')) {
      const frame = panel.querySelector('.app-frame');
      rect = frame?.getBoundingClientRect?.() || panel.querySelector('.panel-body')?.getBoundingClientRect?.() || panel.getBoundingClientRect();
    } else if (gridState.target.startsWith('native_')) {
      const hostArea = NATIVE_APP_EMBED_ENABLED ? panel.querySelector('.native-host') : null;
      rect = hostArea?.getBoundingClientRect?.() || panel.querySelector('.panel-body')?.getBoundingClientRect?.() || panel.getBoundingClientRect();
    } else {
      rect = panel.querySelector('.panel-body')?.getBoundingClientRect?.() || panel.getBoundingClientRect();
    }
  }
  if (!rect) return null;
  const local = {
    left: rect.left - canvasRect.left,
    top: rect.top - canvasRect.top,
    width: rect.width,
    height: rect.height,
  };
  return { rect, local, canvasRect };
}

let gridOverlayTimer = null;
function scheduleGridOverlay() {
  if (!gridState.enabled) return;
  if (gridOverlayTimer) return;
  gridOverlayTimer = setTimeout(() => {
    gridOverlayTimer = null;
    buildGridOverlay();
  }, 60);
}

function getGridCounts(rect) {
  const box = rect || canvas.getBoundingClientRect();
  let cols = Math.max(1, gridState.cols);
  let rows = Math.max(1, gridState.rows);
  if (gridState.auto) {
    cols = Math.max(6, Math.ceil(box.width / gridState.targetCell));
    rows = Math.max(4, Math.ceil(box.height / gridState.targetCell));
  }
  cols = Math.min(cols, 60);
  rows = Math.min(rows, 36);
  return { cols, rows };
}

function buildGridOverlay() {
  if (!gridOverlay) return;
  const targetInfo = getGridTargetRect();
  if (!targetInfo) {
    if (gridState.target !== 'canvas') {
      setGridTarget('canvas');
    }
    return;
  }
  const { rect: targetRect, local: targetLocal, canvasRect } = targetInfo;
  const { cols: baseCols, rows: baseRows } = getGridCounts(targetRect);
  gridState.baseCols = baseCols;
  gridState.baseRows = baseRows;
  let cols = baseCols;
  let rows = baseRows;
  if (gridState.zoom.enabled) {
    cols = gridState.zoom.cols;
    rows = gridState.zoom.rows;
    const cellW = targetRect.width / baseCols;
    const cellH = targetRect.height / baseRows;
    const left = gridState.zoom.col * cellW;
    const top = gridState.zoom.row * cellH;
    gridOverlay.style.left = `${targetLocal.left + left}px`;
    gridOverlay.style.top = `${targetLocal.top + top}px`;
    gridOverlay.style.width = `${cellW}px`;
    gridOverlay.style.height = `${cellH}px`;
    gridState.activeRect = {
      left: targetRect.left + left,
      top: targetRect.top + top,
      width: cellW,
      height: cellH,
    };
  } else {
    gridOverlay.style.left = `${targetLocal.left}px`;
    gridOverlay.style.top = `${targetLocal.top}px`;
    gridOverlay.style.width = `${targetLocal.width}px`;
    gridOverlay.style.height = `${targetLocal.height}px`;
    gridState.activeRect = targetRect;
  }
  gridState.activeCols = cols;
  gridState.activeRows = rows;
  gridOverlay.style.gridTemplateColumns = `repeat(${cols}, 1fr)`;
  gridOverlay.style.gridTemplateRows = `repeat(${rows}, 1fr)`;
  gridOverlay.innerHTML = '';
  for (let r = 0; r < rows; r += 1) {
    for (let c = 0; c < cols; c += 1) {
      const cell = document.createElement('div');
      cell.className = 'cell';
      cell.textContent = `${gridLabel(c)}${r + 1}`;
      gridOverlay.appendChild(cell);
    }
  }
  syncHostWebGridOverlay();
}

function syncHostWebGridOverlay() {
  if (!(state.host && state.host.set_web_grid_rect && state.host.set_web_grid_config)) return;
  if (!gridState.enabled || gridState.target !== 'web') {
    state.host.hide_web_grid?.();
    return;
  }
  if (!gridState.activeRect) return;
  const rect = gridState.activeRect;
  state.host.set_web_grid_rect(
    Math.round(rect.left),
    Math.round(rect.top),
    Math.round(rect.width),
    Math.round(rect.height)
  );
  state.host.set_web_grid_config(
    Math.round(gridState.activeCols || gridState.cols),
    Math.round(gridState.activeRows || gridState.rows)
  );
  state.host.show_web_grid?.();
}

function gridLabel(idx) {
  const letters = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ';
  if (idx < letters.length) return letters[idx];
  const first = letters[Math.floor(idx / letters.length) - 1] || 'A';
  const second = letters[idx % letters.length] || 'A';
  return `${first}${second}`;
}

function parseGridLabel(text) {
  const match = String(text || '').trim().toUpperCase().match(/^([A-Z]+)(\d+)$/);
  if (!match) return null;
  const letters = match[1];
  const row = Number(match[2]) - 1;
  let col = 0;
  for (let i = 0; i < letters.length; i += 1) {
    col *= 26;
    col += letters.charCodeAt(i) - 64;
  }
  col -= 1;
  if (row < 0 || col < 0) return null;
  return { col, row };
}

function showGrid() {
  if (!gridOverlay) return;
  gridState.enabled = true;
  buildGridOverlay();
  gridOverlay.classList.remove('hidden');
}

function hideGrid() {
  if (!gridOverlay) return;
  gridState.enabled = false;
  gridOverlay.classList.add('hidden');
  if (state.host && state.host.hide_web_grid) {
    state.host.hide_web_grid();
  }
}

function setGridConfig(cols, rows) {
  gridState.cols = Math.max(1, Number(cols) || gridState.cols);
  gridState.rows = Math.max(1, Number(rows) || gridState.rows);
  gridState.auto = false;
  gridTargetConfigs.set(gridState.target, snapshotGridConfig());
  if (gridState.enabled) buildGridOverlay();
}

function setGridDensity(targetCell) {
  gridState.targetCell = Math.max(60, Number(targetCell) || gridState.targetCell);
  gridState.auto = true;
  gridTargetConfigs.set(gridState.target, snapshotGridConfig());
  if (gridState.enabled) buildGridOverlay();
}

function enableGridZoom(label, cols = 6, rows = 6) {
  const cell = parseGridLabel(label);
  if (!cell) return false;
  const target = getGridTargetRect();
  const { cols: baseCols, rows: baseRows } = getGridCounts(target?.rect);
  if (cell.col >= baseCols || cell.row >= baseRows) return false;
  gridState.zoom.enabled = true;
  gridState.zoom.col = cell.col;
  gridState.zoom.row = cell.row;
  gridState.zoom.cols = Math.max(2, Number(cols) || 6);
  gridState.zoom.rows = Math.max(2, Number(rows) || 6);
  gridTargetConfigs.set(gridState.target, snapshotGridConfig());
  showGrid();
  return true;
}

function disableGridZoom() {
  gridState.zoom.enabled = false;
  gridState.activeRect = null;
  gridTargetConfigs.set(gridState.target, snapshotGridConfig());
  if (gridState.enabled) buildGridOverlay();
}

function gridCellToPoint(col, row, subX = 0.5, subY = 0.5) {
  const rect = gridState.activeRect || canvas.getBoundingClientRect();
  const cols = gridState.activeCols || gridState.cols;
  const rows = gridState.activeRows || gridState.rows;
  const cellW = rect.width / cols;
  const cellH = rect.height / rows;
  const x = rect.left + (col + Math.min(Math.max(subX, 0), 1)) * cellW;
  const y = rect.top + (row + Math.min(Math.max(subY, 0), 1)) * cellH;
  return { x, y };
}

function dispatchSyntheticClick(target, clientX, clientY) {
  if (!target) return false;
  const opts = { bubbles: true, cancelable: true, clientX, clientY };
  target.dispatchEvent(new MouseEvent('pointerdown', opts));
  target.dispatchEvent(new MouseEvent('pointerup', opts));
  target.dispatchEvent(new MouseEvent('click', opts));
  return true;
}

function clickAppFrameAt(x, y) {
  const frames = document.querySelectorAll('.app-frame');
  for (const frame of frames) {
    const rect = frame.getBoundingClientRect();
    if (x < rect.left || x > rect.right || y < rect.top || y > rect.bottom) continue;
    const localX = x - rect.left;
    const localY = y - rect.top;
    try {
      const doc = frame.contentWindow?.document;
      const el = doc?.elementFromPoint?.(localX, localY);
      if (dispatchSyntheticClick(el, localX, localY)) return true;
    } catch {
      return false;
    }
  }
  return false;
}

function clickWebPanelAt(x, y) {
  const panel = state.panels.get('web');
  if (!panel) return false;
  const frame = panel.querySelector('#webFrame');
  if (!frame) return false;
  const rect = frame.getBoundingClientRect();
  if (x < rect.left || x > rect.right || y < rect.top || y > rect.bottom) return false;
  const localX = Math.round(x - rect.left);
  const localY = Math.round(y - rect.top);
  if (state.host && state.host.web_panel_click) {
    state.host.web_panel_click(localX, localY);
    return true;
  }
  return false;
}

function clickAtPoint(x, y) {
  const wasVisible = gridOverlay && !gridOverlay.classList.contains('hidden');
  if (wasVisible) gridOverlay.classList.add('hidden');
  if (clickWebPanelAt(x, y)) {
    if (wasVisible) gridOverlay.classList.remove('hidden');
    return true;
  }
  if (clickAppFrameAt(x, y)) {
    if (wasVisible) gridOverlay.classList.remove('hidden');
    return true;
  }
  const target = document.elementFromPoint(x, y);
  const ok = dispatchSyntheticClick(target, x, y);
  if (wasVisible) gridOverlay.classList.remove('hidden');
  return ok;
}

async function captureGrid() {
  if (!(state.host && state.host.capture_workbench)) return null;
  const wasEnabled = gridState.enabled;
  if (!wasEnabled) showGrid();
  return new Promise((resolve) => {
    state.host.capture_workbench((data) => {
      if (!wasEnabled) hideGrid();
      resolve({
        image: data || '',
        cols: gridState.activeCols,
        rows: gridState.activeRows,
        zoom: gridState.zoom.enabled ? { ...gridState.zoom } : null,
        target: gridState.target,
        rect: gridState.activeRect || canvas.getBoundingClientRect(),
      });
    });
  });
}

let webPanelSyncTimer = null;
function syncWebPanelRect() {
  if (!(state.host && state.host.set_web_panel_rect && state.host.show_web_panel)) return;
  const panel = state.panels.get('web');
  if (!panel || panel.style.display === 'none') {
    state.host.hide_web_panel?.();
    state.host.hide_web_grid?.();
    return;
  }
  const frame = panel.querySelector('#webFrame');
  const rect = frame?.getBoundingClientRect?.();
  if (!rect) return;
  state.host.set_web_panel_rect(
    Math.round(rect.left),
    Math.round(rect.top),
    Math.round(rect.width),
    Math.round(rect.height)
  );
  state.host.show_web_panel();
  if (gridState.enabled && gridState.target === 'web') scheduleGridOverlay();
}

function scheduleWebPanelSync() {
  if (webPanelSyncTimer) return;
  webPanelSyncTimer = setTimeout(() => {
    webPanelSyncTimer = null;
    syncWebPanelRect();
  }, 16);
}

const nativePanelSyncTimers = new Map();
const nativePanelVisibility = new Map();

function setNativePanelHidden(appId, attachId, key) {
  const k = String(key || attachId || appId || '');
  if (!k) return;
  if (nativePanelVisibility.get(k) === false) return;
  if (attachId && state.host?.hide_native_panel_multi) {
    state.host.hide_native_panel_multi(attachId);
  } else if (appId) {
    state.host.hide_native_panel?.(appId);
  }
  nativePanelVisibility.set(k, false);
}

function setNativePanelShown(appId, attachId, key) {
  const k = String(key || attachId || appId || '');
  if (!k) return;
  nativePanelVisibility.set(k, true);
}

function syncNativePanelRect(appId, panelOverride = null) {
  const panel = panelOverride || (appId ? state.panels.get(`native_${appId}`) : null);
  if (!panel) return;
  if (!(state.host && state.host.set_native_rect)) return;
  const attachId = panel.dataset.nativeAttachId || '';
  const key = attachId || appId || panel.dataset.panelKey || '';
  if (!NATIVE_APP_EMBED_ENABLED) {
    setNativePanelHidden(appId, attachId, key);
    return;
  }
  const attached = panel.dataset.nativeAttached === 'true';
  if (!attached) {
    setNativePanelHidden(appId, attachId, key);
    return;
  }
  if (panel.style.display === 'none') {
    setNativePanelHidden(appId, attachId, key);
    return;
  }
  const hostArea = panel.querySelector('.native-host');
  const rect = hostArea?.getBoundingClientRect?.();
  if (!rect || rect.width <= 0 || rect.height <= 0) return;
  const nx = Math.round(rect.left);
  const ny = Math.round(rect.top);
  const nw = Math.round(rect.width);
  const nh = Math.round(rect.height);
  const prev = state.nativeRects.get(key) || {};
  if (prev.x === nx && prev.y === ny && prev.w === nw && prev.h === nh) {
    return;
  }
  state.nativeRects.set(key, { x: nx, y: ny, w: nw, h: nh });
  if (attachId && state.host.set_native_rect_multi) {
    state.host.set_native_rect_multi(attachId, nx, ny, nw, nh);
    setNativePanelShown(appId, attachId, key);
  } else if (appId) {
    state.host.set_native_rect(appId, nx, ny, nw, nh);
    state.host.show_native_panel?.(appId);
    setNativePanelShown(appId, attachId, key);
  }
}

function scheduleNativePanelSync(appId) {
  if (!NATIVE_APP_EMBED_ENABLED) return;
  if (!appId) return;
  if (nativePanelSyncTimers.get(appId)) return;
  // Use requestAnimationFrame to wait for paint, then wait for layout
  // Then use a longer timeout to ensure CSS has been applied
  const timer = setTimeout(() => {
    nativePanelSyncTimers.delete(appId);
    requestAnimationFrame(() => {
      syncNativePanelRect(appId);
    });
  }, 100);
  nativePanelSyncTimers.set(appId, timer);
}

function scheduleNativePanelSyncByPanel(panel) {
  if (!NATIVE_APP_EMBED_ENABLED) return;
  if (!panel) return;
  const key = panel.dataset.panelKey || panel.dataset.nativeAttachId || '';
  if (nativePanelSyncTimers.get(key)) return;
  const timer = setTimeout(() => {
    nativePanelSyncTimers.delete(key);
    requestAnimationFrame(() => {
      syncNativePanelRect(panel.dataset.nativeAppId || '', panel);
    });
  }, 100);
  nativePanelSyncTimers.set(key, timer);
}

// Periodically ensure native apps stay attached (handles Excel opening new windows)
async function nativeAttachHealthCheck() {
  if (!NATIVE_APP_EMBED_ENABLED) return;
  if (state.nativeAttachHealthBusy) return;
  state.nativeAttachHealthBusy = true;
  try {
    const apps = state.nativeApps || [];
    if (!apps.length) return;
    for (const app of apps) {
      if (!app || !app.id || app.status !== 'running') continue;
      let windowsRaw = [];
      try { windowsRaw = await listNativeWindows(app.id); } catch { windowsRaw = []; }
      const windows = listAttachableNativeWindows(windowsRaw, app, 10);
      let changed = false;
      let panels = nativePanelsForApp(app.id);
      if (!panels.length) {
        const canonical = ensureNativeAppPanel(app);
        if (canonical) panels = [canonical];
      }
      const multiAllowed = supportsNativeAutoMulti(app);
      if (!multiAllowed) {
        if (detachExtraNativeAttachPanels(app.id)) changed = true;
        const canonical = state.panels.get(`native_${app.id}`) || panels.find((p) => p.dataset.panelKey === `native_${app.id}`);
        const target = pickBestNativeWindow(windows, app) || windows[0] || null;
        if (canonical && target) {
          const attached = canonical.dataset.nativeAttached === 'true';
          const currentWin = canonical.dataset.nativeWindowId || '';
          if (!attached || currentWin !== target.id) {
            const ok = await attemptAttachNative(app, canonical, target.id, { tries: 6, delay: 250 });
            if (ok) changed = true;
          }
        } else if (canonical && canonical.dataset.nativeAttached === 'true') {
          canonical.dataset.nativeAttached = 'false';
          canonical.dataset.nativeWindowId = '';
          updateNativeModeBadge(canonical, app);
          changed = true;
        }
        if (changed) persistPanels();
        continue;
      }
      const stale = [];
      const assigned = new Set();
      for (const panel of panels) {
        const winId = panel.dataset.nativeWindowId || '';
        const attached = panel.dataset.nativeAttached === 'true';
        if (attached && winId && windows.find((w) => w.id === winId)) {
          assigned.add(winId);
          continue;
        }
        if (attached && winId && !windows.find((w) => w.id === winId)) {
          stale.push(panel);
          panel.dataset.nativeAttached = 'false';
          panel.dataset.nativeWindowId = '';
          changed = true;
        }
      }

      const unassigned = windows.filter((w) => w?.id && !assigned.has(w.id));
      const maxPanels = Math.max(1, Math.min(8, Math.max(unassigned.length, 1) + 1));
      for (const win of unassigned) {
        let targetPanel = panels.find((p) => p.dataset.nativeAttached !== 'true' && p.dataset.nativeAttachPending !== 'true');
        if (!targetPanel) {
          if (panels.length >= maxPanels) continue;
          const attachId = `${app.id}:${Date.now()}:${Math.random().toString(36).slice(2, 8)}`;
          targetPanel = createNativeAttachPanel(app, attachId);
          if (!targetPanel) continue;
          targetPanel.dataset.nativePanelCreatedAt = String(Date.now());
          targetPanel.style.display = '';
          const canonical = state.panels.get(`native_${app.id}`);
          if (canonical && canonical !== targetPanel) {
            targetPanel.style.left = `${Math.max(0, canonical.offsetLeft + 24)}px`;
            targetPanel.style.top = `${Math.max(0, canonical.offsetTop + 24)}px`;
            targetPanel.style.width = `${Math.max(260, canonical.offsetWidth)}px`;
            targetPanel.style.height = `${Math.max(200, canonical.offsetHeight)}px`;
          }
          panels.push(targetPanel);
          changed = true;
        }
        const ok = await attemptAttachNative(app, targetPanel, win.id, { tries: 6, delay: 250 });
        if (ok) {
          const attachId = targetPanel.dataset.nativeAttachId || '';
          if (attachId) state.nativeAttachWindows[attachId] = win.id;
          changed = true;
        }
      }

      const canonical = state.panels.get(`native_${app.id}`);
      if (canonical && canonical.dataset.nativeAttached !== 'true') {
        const replacement = panels.find((p) => p !== canonical && p.dataset.nativeAttached === 'true');
        if (replacement) {
          promoteNativePanelToCanonical(app.id, replacement);
          const staleAttachId = canonical.dataset.nativeAttachId || '';
          if (staleAttachId && state.host?.detach_native_window_multi) {
            await hostCall('detach_native_window_multi', staleAttachId);
            delete state.nativeAttachWindows[staleAttachId];
          }
          canonical.remove();
          changed = true;
        }
      }

      for (const panel of stale) {
        const key = panel.dataset.panelKey || '';
        if (!key || key === `native_${app.id}`) continue;
        const attachId = panel.dataset.nativeAttachId || '';
        if (attachId && state.host?.detach_native_window_multi) {
          await hostCall('detach_native_window_multi', attachId);
          delete state.nativeAttachWindows[attachId];
        }
        panel.remove();
        state.panels.delete(key);
        try { state.nativeRects.delete(key); } catch {}
        try {
          const assignedMap = getZoneAssignments();
          delete assignedMap[key];
        } catch {}
        changed = true;
      }

      const now = Date.now();
      for (const panel of panels) {
        const key = panel.dataset.panelKey || '';
        if (!key.startsWith('native_attach_')) continue;
        if (panel.dataset.nativeAttached === 'true') continue;
        if (panel.dataset.nativeAttachPending === 'true') continue;
        const attachId = panel.dataset.nativeAttachId || '';
        const createdAt = Number(panel.dataset.nativePanelCreatedAt || 0);
        const ageMs = createdAt ? now - createdAt : Number.MAX_SAFE_INTEGER;
        const mappedWindowId = attachId ? String(state.nativeAttachWindows[attachId] || '') : '';
        const mappedAlive = mappedWindowId ? windows.some((w) => w.id === mappedWindowId) : false;
        if (mappedAlive) continue;
        if (ageMs < NATIVE_ATTACH_STALE_PANEL_MS) continue;
        if (attachId && state.host?.detach_native_window_multi) {
          await hostCall('detach_native_window_multi', attachId);
          delete state.nativeAttachWindows[attachId];
        }
        panel.remove();
        state.panels.delete(key);
        try { state.nativeRects.delete(key); } catch {}
        try {
          const assignedMap = getZoneAssignments();
          delete assignedMap[key];
        } catch {}
        changed = true;
      }

      if (changed) {
        persistPanels();
      }
    }
  } catch {} finally {
    state.nativeAttachHealthBusy = false;
  }
}

function startNativeAttachMonitor() {
  if (!NATIVE_APP_EMBED_ENABLED) return;
  if (state.nativeAttachMonitorId) return;
  // Keep it responsive for Office window transitions without thrashing.
  state.nativeAttachMonitorId = setInterval(() => {
    nativeAttachHealthCheck();
  }, 800);
}

function nativePanelsForApp(appId) {
  const panels = [];
  for (const [key, panel] of state.panels.entries()) {
    if (!panel || !panel.isConnected) continue;
    if (!String(key || '').startsWith('native_')) continue;
    if (panel?.dataset?.nativeAppId !== appId) continue;
    panels.push(panel);
  }
  return panels;
}

function promoteNativePanelToCanonical(appId, panel) {
  if (!appId || !panel) return;
  const canonicalKey = `native_${appId}`;
  const oldKey = panel.dataset.panelKey || '';
  if (!oldKey || oldKey === canonicalKey) return;
  const current = state.panels.get(canonicalKey);
  if (current && current !== panel) {
    const oldAttachId = current.dataset.nativeAttachId || '';
    if (oldAttachId && state.host?.detach_native_window_multi) {
      hostCall('detach_native_window_multi', oldAttachId);
    }
    current.remove();
    state.panels.delete(canonicalKey);
  }
  state.panels.delete(oldKey);
  panel.dataset.panelKey = canonicalKey;
  state.panels.set(canonicalKey, panel);
  try {
    const assigned = getZoneAssignments();
    if (assigned[oldKey] && !assigned[canonicalKey]) assigned[canonicalKey] = assigned[oldKey];
    delete assigned[oldKey];
  } catch {}
}

function showError(err) {
  const msg = err && err.message ? err.message : String(err);
  setStatus(`Error: ${msg}`);
  if (state.runView) {
    appendLog(state.runView, 'outputs', `Error: ${msg}`);
  }
}

function hostCall(method, ...args) {
  return new Promise((resolve) => {
    if (!state.host || typeof state.host[method] !== 'function') {
      resolve(null);
      return;
    }
    try {
      state.host[method](...args, resolve);
    } catch {
      resolve(null);
    }
  });
}

function updateFullscreenButton(active) {
  if (!fullscreenBtn) return;
  const isActive = Boolean(active);
  fullscreenBtn.textContent = isActive ? 'Windowed' : 'Full';
  fullscreenBtn.classList.toggle('active', isActive);
  fullscreenBtn.setAttribute('aria-pressed', isActive ? 'true' : 'false');
}

async function syncFullscreenState() {
  try {
    if (state.host && typeof state.host.is_fullscreen === 'function') {
      const active = await hostCall('is_fullscreen');
      updateFullscreenButton(Boolean(active));
      return;
    }
  } catch {}
  const docActive = Boolean(document.fullscreenElement);
  updateFullscreenButton(docActive);
}

async function toggleFullscreen() {
  try {
    if (state.host && typeof state.host.toggle_fullscreen === 'function') {
      // If we're already in fullscreen/maximized, force a true windowed state.
      const isActive = await hostCall('is_fullscreen');
      if (isActive && state.host.force_windowed) {
        await hostCall('force_windowed', 1400, 900);
        updateFullscreenButton(false);
        return;
      }
      const active = await hostCall('toggle_fullscreen');
      updateFullscreenButton(Boolean(active));
      return;
    }
  } catch {}
  const el = document.documentElement;
  try {
    if (!document.fullscreenElement && el?.requestFullscreen) {
      await el.requestFullscreen();
    } else if (document.fullscreenElement && document.exitFullscreen) {
      await document.exitFullscreen();
    }
  } catch {}
  syncFullscreenState().catch(() => {});
}

document.addEventListener('fullscreenchange', () => {
  syncFullscreenState().catch(() => {});
});

let screensaverActive = false;
let screensaverLastActivity = Date.now();
let screensaverTicker = null;

function screensaverIdleMs() {
  const minutes = Number(state.settings?.screensaverIdleMin ?? 5);
  const safeMinutes = Number.isFinite(minutes) ? Math.max(1, minutes) : 5;
  return safeMinutes * 60 * 1000;
}

function showScreensaver() {
  if (!screensaver || screensaverActive) return;
  if (!state.settings?.screensaverEnabled) return;
  screensaverActive = true;
  screensaver.classList.remove('hidden');
  screensaver.setAttribute('aria-hidden', 'false');
  if (screensaverFrame) {
    const src = screensaverFrame.getAttribute('src') || '/starkyplugins/starky_about/about.html';
    screensaverFrame.src = src;
  }
}

function hideScreensaver() {
  if (!screensaver || !screensaverActive) return;
  screensaverActive = false;
  screensaver.classList.add('hidden');
  screensaver.setAttribute('aria-hidden', 'true');
}

function recordScreensaverActivity() {
  screensaverLastActivity = Date.now();
  if (screensaverActive) hideScreensaver();
}

function startScreensaverWatcher() {
  if (screensaverTicker) return;
  screensaverLastActivity = Date.now();
  const events = ['mousemove', 'mousedown', 'keydown', 'wheel', 'touchstart', 'pointerdown'];
  for (const ev of events) {
    window.addEventListener(ev, recordScreensaverActivity, { passive: true });
  }
  if (screensaver) {
    screensaver.addEventListener('click', () => recordScreensaverActivity());
  }
  screensaverTicker = setInterval(() => {
    if (!state.settings?.screensaverEnabled) {
      if (screensaverActive) hideScreensaver();
      return;
    }
    const idleFor = Date.now() - screensaverLastActivity;
    if (idleFor >= screensaverIdleMs()) {
      showScreensaver();
    }
  }, 1000);
}

function inferPanelKeyFromText(text) {
  const low = String(text || '').toLowerCase();
  if (!low) return '';
  for (const app of state.starkyApps || []) {
    const name = String(app?.name || '').toLowerCase();
    if (name && low.includes(name)) return `app_${app.id}`;
  }
  for (const app of state.nativeApps || []) {
    const name = String(app?.name || '').toLowerCase();
    if (name && low.includes(name)) return `native_${app.id}`;
  }
  const panels = [
    { key: 'media', re: /\b(media|player|music|video|song|queue|playlist)\b/ },
    { key: 'nativeapps', re: /\b(native app|native apps|native)\b/ },
    { key: 'apps', re: /\b(apps|app list|applications)\b/ },
    { key: 'web', re: /\b(web|browser|internet|page|site)\b/ },
    { key: 'plugins', re: /\b(plugin|plugins|extension|extensions)\b/ },
    { key: 'projects', re: /\b(project|projects)\b/ },
    { key: 'workspace', re: /\b(workspace|workbench|snapshot)\b/ },
    { key: 'about', re: /\b(about|logo|wordmark)\b/ },
    { key: 'help', re: /\b(help|guide|how to|how do i)\b/ },
  ];
  const hit = panels.find((p) => p.re.test(low));
  return hit ? hit.key : '';
}

function findNativeAppByName(name) {
  const items = state.nativeApps || [];
  if (!items.length) return null;
  const needle = String(name || '').trim().toLowerCase();
  const running = items.filter((a) => a.status === 'running');
  if (needle) {
    const exact = running.find((a) => String(a.name || '').toLowerCase() === needle)
      || items.find((a) => String(a.name || '').toLowerCase() === needle);
    if (exact) return exact;
    const partial = running.find((a) => String(a.name || '').toLowerCase().includes(needle))
      || items.find((a) => String(a.name || '').toLowerCase().includes(needle));
    if (partial) return partial;
  }
  return running[0] || items[0] || null;
}

function pickBestNativeCandidate(query, hits) {
  const needle = String(query || '').trim().toLowerCase();
  const items = Array.isArray(hits) ? hits : [];
  if (!needle || !items.length) return items[0] || null;
  const exact = items.find((h) => String(h?.name || '').toLowerCase() === needle);
  if (exact) return exact;
  const partial = items.find((h) => String(h?.name || '').toLowerCase().includes(needle));
  if (partial) return partial;
  const pathMatch = items.find((h) => String(h?.path || '').toLowerCase().includes(needle));
  return pathMatch || items[0] || null;
}

async function attachNativeApp(app, preferredWindowId = '') {
  if (!app) return false;
  const refreshed = (state.nativeApps || []).find((a) => a.id === app.id) || app;
  if (!supportsNativeAutoMulti(refreshed)) {
    if (detachExtraNativeAttachPanels(refreshed.id)) {
      persistPanels();
    }
  }
  const panel = ensureNativeAppPanel(refreshed);
  panel.style.display = '';
  const panelKey = panel.dataset.panelKey || `native_${refreshed.id}`;
  setLastInteractedPanelKey(panelKey);
  if (NATIVE_APP_EMBED_ENABLED) {
    const runAttach = async (targetApp) => {
      const appRef = targetApp || refreshed;
      const fallbackAttach = () => {
        return attemptAttachNative(appRef, panel, preferredWindowId || appRef.last_window_id, { tries: 16, delay: 450 });
      };
      return listNativeWindows(appRef.id).then((wins) => {
        const windows = listAttachableNativeWindows(wins, appRef, 12);
        const chosen = preferredWindowId
          || appRef.last_window_id
          || windows[0]?.id
          || '';
        return attemptAttachNative(appRef, panel, chosen, { tries: 16, delay: 450 });
      }).catch(() => fallbackAttach());
    };
    if (refreshed.status !== 'running') {
      await hostCall('relaunch_native_app', refreshed.id);
      await refreshNativeApps();
      const latest = (state.nativeApps || []).find((a) => a.id === refreshed.id) || refreshed;
      updateNativePanelHeader(panel, latest);
      return !!(await runAttach(latest));
    }
    return !!(await runAttach(refreshed));
  }
  if (refreshed.status !== 'running') {
    await hostCall('relaunch_native_app', refreshed.id);
    await refreshNativeApps();
    const latest = (state.nativeApps || []).find((a) => a.id === refreshed.id) || refreshed;
    updateNativePanelHeader(panel, latest);
    hostCall('focus_native_app', latest.id);
    return true;
  }
  hostCall('focus_native_app', refreshed.id);
  updateNativePanelHeader(panel, refreshed);
  return true;
}

function localSparrowActionsFromText(text) {
  const t = (text || '').trim();
  if (!t) return [];
  const low = t.toLowerCase();
  if (low.startsWith('/sparrow ')) return [t];
  if (low.startsWith('/appgen') || low.startsWith('/openapp') || low.startsWith('/web')) {
    return [];
  }
  const nativeMention = /\b(native app|native apps|native app list|native list|native launcher|native)\b/i.test(t);
  const nativeAdd = nativeMention && /\b(add|register|save|remember|pin)\b/i.test(t);
  const nativeFind = nativeMention && /\b(find|scan|search|locate|discover|lookup|look up)\b/i.test(t);
  if (nativeAdd || nativeFind) {
    const verb = nativeAdd ? 'add' : 'find';
    let query = t.replace(/^.*\b(add|register|save|remember|pin|find|scan|search|locate|discover|lookup|look up)\b/i, '').trim();
    query = query.replace(/\b(to|into|in)\b.*\bnative app(s)?\b.*$/i, '').trim();
    query = query.replace(/\bnative app(s)?\b.*$/i, '').trim() || query;
    if (!query) query = t;
    return [`/sparrow native ${verb} ${query}`.trim()];
  }
  if (/\b(search|search for|look up|lookup|find|google|bing)\b/.test(low)) {
    const m = t.match(/\b(?:search for|search|look up|lookup|find|google|bing)\b\s*(.*)$/i);
    const query = (m && m[1] ? m[1] : '').trim() || t;
    return [`/sparrow web ${query}`];
  }
  if (/\b(help|guide|walk me through|walkthrough|how do i|how to)\b/i.test(t)) {
    return [`/sparrow help ${t}`];
  }
  const controlWords = /\b(play|pause|stop|next|prev|previous|back|shuffle|repeat|loop|skip)\b/i.test(t);
  if (controlWords) {
    const mediaWords = /\b(media|music|video|player|track|song|playlist|queue)\b/i.test(t);
    const knownNames = [
      ...(state.starkyApps || []).map((a) => String(a?.name || '').toLowerCase()).filter(Boolean),
      ...(state.nativeApps || []).map((a) => String(a?.name || '').toLowerCase()).filter(Boolean),
    ];
    const mentionsApp = knownNames.some((name) => name && low.includes(name));
    if (mediaWords || (state.mediaController && !mentionsApp)) {
      let cmd = 'play';
      if (/\bpause\b/i.test(t)) cmd = 'pause';
      else if (/\bstop\b|\bend\b/i.test(t)) cmd = 'stop';
      else if (/\bnext\b|\bskip\b/i.test(t)) cmd = 'next';
      else if (/\bprev\b|\bprevious\b|\bback\b/i.test(t)) cmd = 'prev';
      else if (/\bshuffle\b/i.test(t)) cmd = 'shuffle';
      else if (/\brepeat\b|\bloop\b/i.test(t)) cmd = 'repeat';
      return [`/sparrow media ${cmd}`];
    }
  }
  if (/\bnative\b/i.test(t) && /\brefresh|reload|rescan\b/i.test(t)) {
    return ['/sparrow native refresh'];
  }
  if (/\battach\b/i.test(t)) {
    const nativeNames = (state.nativeApps || [])
      .map((a) => ({ id: a.id, name: String(a?.name || '').trim() }))
      .filter((a) => a.name);
    const hit = nativeNames.find((a) => low.includes(a.name.toLowerCase()));
    if (hit || /\bnative\b/i.test(t)) {
      return [hit ? `/sparrow native attach ${hit.name}` : '/sparrow panel nativeapps'];
    }
  }
  if (/^(who|what|when|where|why|how)\b/i.test(t)) {
    return [`/sparrow web ${t}`];
  }
  if (/\b(appgen)\b/i.test(t) || /\b(make|build|create|generate|design)\b.*\b(app|application|project)\b/i.test(t)) {
    return [`/sparrow appgen ${t}`];
  }
  // Treat common build intents (games, tools, UIs, websites) as app generation for Starky
  if (/\b(make|build|create|generate|design)\b/i.test(t)
      && /\b(game|tool|utility|ui|gui|dashboard|website|web\s*app|client|app)\b/i.test(t)) {
    return [`/sparrow appgen ${t}`];
  }
  if (/\b(delete|remove)\b.*\b(app|application)\b/i.test(t)) {
    const m = t.match(/\b(?:delete|remove)\b.*\b(?:app|application)\b\s*(.*)$/i);
    const name = (m && m[1] ? m[1] : '').trim();
    if (name) return [`/sparrow apps delete ${name}`];
  }
  if (/\bbackup\b/i.test(t)) {
    const m = t.match(/\b(?:schedule|install|set up)\b.*\bbackup\b.*\b(?:at)?\s*(\d{1,2}:\d{2})/i);
    if (m && m[1]) {
      return [`/sparrow backup schedule ${m[1]}`];
    }
    if (/\b(nightly|daily)\b/i.test(t) && /\bbackup\b/i.test(t)) {
      return ['/sparrow backup schedule'];
    }
    if (/\b(cancel|remove|uninstall)\b.*\bbackup\b/i.test(t)) {
      return ['/sparrow backup cancel'];
    }
    if (/\b(now|run|create|make|do|start)\b.*\bbackup\b/i.test(t) || /^backup$/i.test(t)) {
      return ['/sparrow backup now'];
    }
  }
  if (/\binstall\b/i.test(t)) {
    const m = t.match(/\binstall\b\s+(.+)$/i);
    if (m && m[1]) {
      return [`/sparrow install ${m[1].trim()}`];
    }
  }
  if (/\b(sysinfo|system info|system status|system details)\b/i.test(t)) {
    if (/\b(full|detailed)\b/i.test(t)) {
      return ['/sparrow system full'];
    }
    return ['/sparrow system sysinfo'];
  }
  if (/\b(do not disturb|dnd)\b/i.test(t)) {
    if (/\b(on|enable)\b/i.test(t)) return ['/sparrow system dnd on'];
    if (/\b(off|disable)\b/i.test(t)) return ['/sparrow system dnd off'];
  }
  if (/\b(wifi|wi-fi)\b/i.test(t)) {
    if (/\b(list|scan)\b/i.test(t)) return ['/sparrow system wifi list'];
    if (/\b(on|enable)\b/i.test(t)) return ['/sparrow system wifi on'];
    if (/\b(off|disable)\b/i.test(t)) return ['/sparrow system wifi off'];
  }
  if (/\bbluetooth\b/i.test(t)) {
    if (/\b(on|enable)\b/i.test(t)) return ['/sparrow system bluetooth on'];
    if (/\b(off|disable)\b/i.test(t)) return ['/sparrow system bluetooth off'];
  }
  if (/\bbrightness\b/i.test(t)) {
    const m = t.match(/\bbrightness\b.*?(\d{1,3})/i);
    if (m && m[1]) return [`/sparrow system brightness ${m[1]}`];
  }
  if (/\btools\b/i.test(t)) {
    if (/\b(list)\b/i.test(t)) return ['/sparrow tools list'];
    if (/\b(scan)\b/i.test(t)) return ['/sparrow tools scan'];
    if (/\b(setup|install)\b/i.test(t)) return ['/sparrow tools setup'];
  }
  if (/\b(email|mail)\b/i.test(t)) {
    const m = t.match(/\b(?:email|mail)\b.*\b(setup|inbox)\b\s*(.*)$/i);
    if (m) {
      const sub = (m[1] || '').toLowerCase();
      const alias = (m[2] || '').trim();
      return [`/sparrow mail ${sub} ${alias}`.trim()];
    }
  }
  if (/\bcalendar\b/i.test(t)) {
    const m = t.match(/\bcalendar\b.*\b(setup|today|week)\b\s*(.*)$/i);
    if (m) {
      const sub = (m[1] || '').toLowerCase();
      const alias = (m[2] || '').trim();
      return [`/sparrow calendar ${sub} ${alias}`.trim()];
    }
  }
  if (/\b(open|show)\b.*\b(dashboard)\b/i.test(t)) {
    return ['/sparrow dashboard'];
  }
  if (/\b(open|show)\b.*\b(backup|installer|system|tools|mail|calendar|dashboard|ui control|uicontrol|appgen|help|about)\b/i.test(t)) {
    const m = t.match(/\b(open|show)\b.*\b(backup|installer|system|tools|mail|calendar|dashboard|ui control|uicontrol|appgen|help|about)\b/i);
    if (m && m[2]) {
      const name = m[2].replace(/\s+/g, ' ').trim();
      const panelName = name === 'ui control' || name === 'uicontrol' ? 'ui control' : name;
      return [`/sparrow panel ${panelName}`];
    }
  }
  if (/\b(open|show)\b.*\b(apps|apps panel|app list)\b/i.test(t)) {
    return ['/sparrow panel apps'];
  }
  if (/\b(open|show)\b.*\b(browser|web)\b/i.test(t)) {
    return ['/sparrow panel web'];
  }
  if (/\b(open|show)\b.*\b(plugins)\b/i.test(t)) {
    return ['/sparrow panel plugins'];
  }
  if (/\b(open|launch|start|run)\b/i.test(t)) {
    const m = t.match(/\b(?:open|launch|start|run)\b\s+(?:the\s+)?(.+)$/i);
    if (m && m[1]) {
      return [`/sparrow apps open ${m[1].trim()}`];
    }
  }
  if (/\b(save|snapshot)\b.*\b(workbench|workspace|desktop)\b/i.test(t)) {
    const m = t.match(/\b(?:save|snapshot)\b.*\b(?:as|named|called)\b\s+(.+)$/i);
    const name = (m && m[1] ? m[1] : '').trim() || 'workbench';
    return [`/sparrow workspace save ${name}`];
  }
  if (/\b(restore|load|open)\b.*\b(workbench|workspace|desktop)\b/i.test(t)) {
    const m = t.match(/\b(?:restore|load|open)\b.*\b(?:named|called)\b\s+(.+)$/i);
    const name = (m && m[1] ? m[1] : '').trim();
    return [name ? `/sparrow workspace restore ${name}` : '/sparrow workspace list'];
  }
  return [];
}

function runLocalSparrow(prompt, actions) {
  const runId = `local_${Date.now()}`;
  state.latestRunId = runId;
  const view = createRunPanel(runId, prompt);
  state.runView = view;
  state.runMeta.set(runId, {
    prompt,
    controller: 'sparrow',
    actions: [],
    skipTrainer: false,
  });
  const started = new Date().toISOString();
  appendLog(view, 'console', `[${started}] local: ${prompt}`);
  updatePipeline(view, 'queued', 'complete');
  updatePipeline(view, 'working', 'active');
  for (const action of actions) {
    handleSparrowCommand(action);
    recordSparrowAction(runId, action);
    appendLog(view, 'console', `[${new Date().toISOString()}] action: ${action}`);
    updatePlanFromLog(view, action);
  }
  updatePipeline(view, 'working', 'complete');
  updatePipeline(view, 'done', 'complete');
  queueSparrowTrainerReview(runId);
  return true;
}

function tryLocalSparrow(prompt, options) {
  const opts = options || {};
  if (opts.skipLocal) return false;
  const controller = (opts.controller || '').toLowerCase();
  if (controller && controller !== 'sparrow') return false;
  const actions = localSparrowActionsFromText(prompt);
  if (!actions.length) return false;
  // Always allow /sparrow appgen to go through its handler (bridge).
  if (actions.some((a) => a.startsWith('/sparrow appgen'))) {
    return runLocalSparrow(prompt, actions);
  }
  return runLocalSparrow(prompt, actions);
}

async function healthCheck() {
  if (!state.bridge.url || !state.bridge.token) {
    setStatus('Bridge not configured');
    return;
  }
  try {
    const res = await fetch(`${state.bridge.url}/v1/runs`, {
      headers: { Authorization: `Bearer ${state.bridge.token}` }
    });
    if (!res.ok) {
      setStatus(`Bridge error: ${res.status} (${res.url})`);
      return;
    }
    setStatus('Ready');
  } catch (err) {
    showError(err);
  }
}

function toggleMenu() {
  panelsMenu.classList.toggle('hidden');
  if (!panelsMenu.classList.contains('hidden') && appsMenu) {
    appsMenu.classList.add('hidden');
  }
}

panelsBtn.addEventListener('click', toggleMenu);
function toggleAppsMenu(force) {
  if (!appsMenu) {
    showPanel('apps');
    return;
  }
  const shouldOpen = force === true || (force !== false && appsMenu.classList.contains('hidden'));
  if (shouldOpen) {
    appsMenu.classList.remove('hidden');
    panelsMenu.classList.add('hidden');
    renderAppsMenu();
    if (appsMenuSearch) appsMenuSearch.focus();
    return;
  }
  appsMenu.classList.add('hidden');
}

appsBtn.addEventListener('click', (e) => {
  e.stopPropagation();
  toggleAppsMenu();
});
if (appsMenuSearch) {
  appsMenuSearch.addEventListener('input', () => renderAppsMenu());
}
if (appsMenuDetach) {
  appsMenuDetach.addEventListener('click', () => {
    appsMenu.classList.add('hidden');
    showPanel('apps');
  });
}

if (helpBtn) {
  helpBtn.addEventListener('click', () => {
    panelsMenu.classList.add('hidden');
    if (appsMenu) appsMenu.classList.add('hidden');
    window.Starky?.openHelp?.({ autoRun: false });
  });
}

if (fullscreenBtn) {
  fullscreenBtn.setAttribute('data-starky-help', 'Toggle the StarkyGUI window fullscreen (F11)');
  fullscreenBtn.addEventListener('click', () => { toggleFullscreen().catch(() => {}); });
  syncFullscreenState().catch(() => {});
}

panelsMenu.addEventListener('click', (e) => {
  const btn = e.target.closest('button');
  if (!btn) return;
  const panel = btn.getAttribute('data-panel');
  const arrange = btn.getAttribute('data-arrange');
  if (panel) showPanel(panel);
  if (arrange) autoArrange(arrange);
});

function resolveRunRequest(raw) {
  const trimmed = (raw || '').trim();
  if (!trimmed) return { prompt: "", options: {} };
  const match = trimmed.match(/^(?:hummingbird:|\/hummingbird|cli:|\/cli)\s*(.+)$/i);
  if (match) {
    const prompt = (match[1] || '').trim();
    return {
      prompt,
      options: {
        controller: "hummingbird",
        ui_target: "cli",
        ui_panel: "hummingbird",
        context: ""
      }
    };
  }
  return {
    prompt: trimmed,
    options: {
      controller: "sparrow",
      ui_target: "starky",
      ui_panel: "auto"
    }
  };
}

runBtn.addEventListener('click', async () => {
  const { prompt, options } = resolveRunRequest(missionInput.value);
  if (!prompt) return;
  state.lastPrompt = prompt;
  setStatus('Submitting request…');
  missionInput.value = '';
  try {
    if (!tryLocalSparrow(prompt, options)) {
      await submitRun(prompt, options);
    }
  } catch (err) {
    showError(err);
  }
});

missionInput.addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault();
    runBtn.click();
  }
});
missionInput.addEventListener('input', () => updateSmartSearch());
window.addEventListener('keydown', (e) => {
  const target = e.target;
  const isTyping = target && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.isContentEditable);
  if (e.altKey && e.shiftKey && (e.key === 'ArrowRight' || e.key === 'ArrowLeft')) {
    if (isTyping) return;
    e.preventDefault();
    switchWorkbenchByDelta(e.key === 'ArrowRight' ? 1 : -1);
    return;
  }
  if (e.key === 'F11') {
    e.preventDefault();
    toggleFullscreen().catch(() => {});
  }
});

function setLastInteractedPanelKey(key) {
  const next = String(key || '').trim();
  if (!next) return;
  if (next === 'help' || next === 'plugin_help') return;
  state.lastInteractedPanelKey = next;
}

function panelKeyFromRoot(root) {
  try {
    return root?.closest?.('.panel')?.dataset?.panelKey || '';
  } catch {
    return '';
  }
}

function pickBestHelpTarget(panels) {
  if (!Array.isArray(panels) || !panels.length) return '';
  const blocked = new Set(['help', 'plugin_help', 'workspace', 'plugin_workspace']);
  const visible = panels.filter((p) => p && p.visible && !blocked.has(p.key));
  if (!visible.length) return '';
  const nonSystem = visible.find((p) => !['runs', 'approvals', 'plugins', 'starky', 'hummingbird'].includes(p.key));
  return (nonSystem || visible[0]).key || '';
}

function addPanelHelpButton(container, opts = {}) {
  if (!container) return null;
  const btn = document.createElement('button');
  btn.textContent = opts.label || 'Help';
  btn.setAttribute('data-starky-help', opts.hint || 'Open Help for this panel');
  btn.addEventListener('click', () => {
    const root = opts.root || container;
    const targetKey = opts.panelKey || panelKeyFromRoot(root);
    window.Starky?.openHelp?.({
      targetKey,
      question: opts.question || '',
      autoRun: false,
    });
  });
  container.appendChild(btn);
  return btn;
}

function createPanel(title, contentNode) {
  const template = document.getElementById('panelTemplate');
  const node = template.content.firstElementChild.cloneNode(true);
  node.querySelector('.panel-title').textContent = title;
  const body = node.querySelector('.panel-body');
  body.appendChild(contentNode);
  const closeBtn = node.querySelector('.panel-close');
  closeBtn.addEventListener('pointerdown', (e) => e.stopPropagation());
  closeBtn.addEventListener('click', (e) => {
    e.stopPropagation();
    const key = node.dataset.panelKey;
    if (key && gridState.target === key) {
      setGridTarget('canvas');
    }
    if (key && key.startsWith('plugin_')) {
      node.style.display = 'none';
      return;
    }
    if (key && state.panels.has(key)) {
      state.panels.delete(key);
    }
    if (key === 'web' && state.host && state.host.hide_web_panel) {
      state.host.hide_web_panel();
    }
    if (key && key.startsWith('native_')) {
      if (NATIVE_APP_EMBED_ENABLED) {
        const attachId = node.dataset.nativeAttachId || '';
        if (attachId && state.host.detach_native_window_multi) {
          try { state.host.detach_native_window_multi(attachId); } catch {}
          try { state.host.hide_native_panel_multi?.(attachId); } catch {}
          try { delete state.nativeAttachWindows[attachId]; } catch {}
          try { nativePanelVisibility.delete(attachId); } catch {}
        } else {
          const appId = key.slice('native_'.length);
          try { state.host.detach_native_window?.(appId); } catch {}
          try { state.host.hide_native_panel?.(appId); } catch {}
          try { nativePanelVisibility.delete(appId); } catch {}
        }
        // Clear cached rect to avoid stale resize
        try { state.nativeRects.delete(key); } catch {}
      }
      try {
        const assigned = getZoneAssignments();
        delete assigned[key];
      } catch {}
    }
    node.remove();
    persistPanels();
  });

  // Track the last interacted panel so Help can auto-target it.
  node.addEventListener('pointerdown', () => {
    setLastInteractedPanelKey(node.dataset.panelKey);
  }, true);

  const titleBar = node.querySelector('.panel-titlebar');
  let dragStart = null;
  titleBar.addEventListener('pointerdown', (e) => {
    if (node.dataset.locked === 'true') return;
    if (e.target && e.target.closest && e.target.closest('.panel-close')) {
      return;
    }
    dragStart = { x: e.clientX, y: e.clientY, left: node.offsetLeft, top: node.offsetTop };
    titleBar.setPointerCapture(e.pointerId);
  });
  titleBar.addEventListener('pointermove', (e) => {
    if (!dragStart) return;
    node.style.left = `${dragStart.left + (e.clientX - dragStart.x)}px`;
    node.style.top = `${dragStart.top + (e.clientY - dragStart.y)}px`;
    if (node.dataset.panelKey === 'web') scheduleWebPanelSync();
    if (node.dataset.panelKey && node.dataset.panelKey.startsWith('native_') && !node.dataset.panelKey.startsWith('native_attach_')) {
      scheduleNativePanelSync(node.dataset.panelKey.slice('native_'.length));
    }
    if (node.dataset.nativeAttachId) scheduleNativePanelSyncByPanel(node);
    if (gridState.enabled) scheduleGridOverlay();
  });
  titleBar.addEventListener('pointerup', () => {
    dragStart = null;
    persistPanels();
    if (node.dataset.panelKey === 'web') scheduleWebPanelSync();
    if (node.dataset.panelKey && node.dataset.panelKey.startsWith('native_') && !node.dataset.panelKey.startsWith('native_attach_')) {
      scheduleNativePanelSync(node.dataset.panelKey.slice('native_'.length));
    }
    if (node.dataset.nativeAttachId) scheduleNativePanelSyncByPanel(node);
    if (gridState.enabled) scheduleGridOverlay();
  });

  const resizeHandle = node.querySelector('.panel-resize');
  let resizeStart = null;
  resizeHandle.addEventListener('pointerdown', (e) => {
    if (node.dataset.locked === 'true') return;
    resizeStart = { x: e.clientX, y: e.clientY, w: node.offsetWidth, h: node.offsetHeight };
    resizeHandle.setPointerCapture(e.pointerId);
  });
  resizeHandle.addEventListener('pointermove', (e) => {
    if (!resizeStart) return;
    node.style.width = `${Math.max(260, resizeStart.w + (e.clientX - resizeStart.x))}px`;
    node.style.height = `${Math.max(200, resizeStart.h + (e.clientY - resizeStart.y))}px`;
    if (node.dataset.panelKey === 'web') scheduleWebPanelSync();
    if (node.dataset.panelKey && node.dataset.panelKey.startsWith('native_') && !node.dataset.panelKey.startsWith('native_attach_')) {
      scheduleNativePanelSync(node.dataset.panelKey.slice('native_'.length));
    }
    if (node.dataset.nativeAttachId) scheduleNativePanelSyncByPanel(node);
    if (gridState.enabled) scheduleGridOverlay();
  });
  resizeHandle.addEventListener('pointerup', () => {
    resizeStart = null;
    persistPanels();
    if (node.dataset.panelKey === 'web') scheduleWebPanelSync();
    if (node.dataset.panelKey && node.dataset.panelKey.startsWith('native_') && !node.dataset.panelKey.startsWith('native_attach_')) {
      scheduleNativePanelSync(node.dataset.panelKey.slice('native_'.length));
    }
    if (node.dataset.nativeAttachId) scheduleNativePanelSyncByPanel(node);
    if (gridState.enabled) scheduleGridOverlay();
  });

  return node;
}

function showPanel(kind) {
  const pluginKey = `plugin_${slugifyPanelTitle(kind || '')}`;
  if (pluginKey && state.pluginPanels.has(pluginKey)) {
    const panel = state.pluginPanels.get(pluginKey);
    panel.style.display = '';
    if (gridState.enabled) scheduleGridOverlay();
    return panel;
  }
  if (state.panels.has(kind)) {
    const panel = state.panels.get(kind);
    panel.style.display = '';
    if (kind === 'web') scheduleWebPanelSync();
    if (gridState.enabled) scheduleGridOverlay();
    return panel;
  }
  let content;
  let title;
  if (kind === 'run') {
    if (state.latestRunId && state.runPanels.has(state.latestRunId)) {
      const panel = state.runPanels.get(state.latestRunId);
      panel.style.display = '';
      return;
    }
    content = document.getElementById('runPanelTemplate').content.firstElementChild.cloneNode(true);
    title = 'Run view';
    setupRunPanel(content, state.lastPrompt);
  } else if (kind === 'runs') {
    content = document.getElementById('runsPanelTemplate').content.firstElementChild.cloneNode(true);
    title = 'Runs';
  } else if (kind === 'approvals') {
    content = document.getElementById('approvalsPanelTemplate').content.firstElementChild.cloneNode(true);
    title = 'Approvals';
    setupApprovalsPanel(content);
  } else if (kind === 'audit') {
    content = document.getElementById('auditPanelTemplate').content.firstElementChild.cloneNode(true);
    title = 'Audit';
    setupAuditPanel(content);
  } else if (kind === 'starky') {
    content = document.getElementById('starkyPanelTemplate').content.firstElementChild.cloneNode(true);
    title = 'Starky';
    setupStarkyPanel(content);
  } else if (kind === 'hummingbird') {
    content = document.getElementById('hummingbirdPanelTemplate').content.firstElementChild.cloneNode(true);
    title = 'Sparrow';
    setupHummingbirdPanel(content);
  } else if (kind === 'apps') {
    content = document.getElementById('appsPanelTemplate').content.firstElementChild.cloneNode(true);
    title = 'Apps';
    setupAppsPanel(content);
  } else if (kind === 'nativeapps') {
    content = document.getElementById('nativeAppsPanelTemplate').content.firstElementChild.cloneNode(true);
    title = 'Native Apps';
    setupNativeAppsPanel(content);
  } else if (kind === 'plugins') {
    content = document.getElementById('pluginsPanelTemplate').content.firstElementChild.cloneNode(true);
    title = 'Plugins';
    setupPluginsPanel(content);
  } else if (kind === 'media') {
    content = document.getElementById('mediaPanelTemplate').content.firstElementChild.cloneNode(true);
    title = 'Media';
    setupMediaPanel(content);
  } else if (kind === 'web') {
    content = document.getElementById('webPanelTemplate').content.firstElementChild.cloneNode(true);
    title = 'Browser';
    setupWebPanel(content);
  } else if (kind === 'about') {
    const wrap = document.createElement('div');
    wrap.className = 'starky-about';
    const frame = document.createElement('iframe');
    frame.title = 'StarkyGUI About';
    frame.src = '/starkyplugins/starky_about/about.html';
    wrap.appendChild(frame);
    content = wrap;
    title = 'About';
  } else if (kind === 'help') {
    const plugin = window.Starky?.plugins?.find?.((p) => p.id === 'starky_help' || slugifyPanelTitle(p.name) === 'help');
    if (plugin && typeof plugin.onLoad === 'function') {
      plugin.onLoad();
      const existing = state.pluginPanels.get('plugin_help');
      if (existing) {
        existing.style.display = '';
        return existing;
      }
    }
    const wrap = document.createElement('div');
    wrap.className = 'panel-inner';
    const titleEl = document.createElement('div');
    titleEl.className = 'section-title';
    titleEl.textContent = 'Help';
    const msg = document.createElement('div');
    msg.className = 'muted';
    msg.textContent = 'Loading Help plugin...';
    const btnRow = document.createElement('div');
    btnRow.className = 'controls';
    const reloadBtn = document.createElement('button');
    reloadBtn.textContent = 'Reload plugins';
    reloadBtn.addEventListener('click', () => reloadStarkyPlugins());
    btnRow.appendChild(reloadBtn);
    wrap.appendChild(titleEl);
    wrap.appendChild(msg);
    wrap.appendChild(btnRow);
    content = wrap;
    title = 'Help';
  } else if (kind === 'projects') {
    content = document.getElementById('projectsPanelTemplate').content.firstElementChild.cloneNode(true);
    title = 'Projects';
    setupProjectsPanel(content);
  } else if (kind === 'workspace') {
    content = document.getElementById('workspacePanelTemplate').content.firstElementChild.cloneNode(true);
    title = 'Workspace';
    setupWorkspacePanel(content);
  } else {
    // Try to open a plugin panel by slug or plugin id/name.
    const slug = slugifyPanelTitle(kind || '');
    const plugin = window.Starky?.plugins?.find?.((p) => {
      const pname = slugifyPanelTitle(p.name || p.id || '');
      return p.id === kind || pname === slug || p.id === slug;
    });
    if (plugin && typeof plugin.onLoad === 'function') {
      plugin.onLoad();
      const created = state.pluginPanels.get(pluginKey);
      if (created) {
        created.style.display = '';
        if (!state.isRestoringPanels) {
          autoArrange(state.layout);
          persistPanels();
          triggerWorkbenchTransition();
        }
        return created;
      }
    }
    return;
  }
  const panel = createPanel(title, content);
  panel.dataset.panelKey = kind;
  if (kind === 'web') {
    panel.classList.add('panel-web');
    if (state.host && state.host.load_web_panel && state.host.set_web_panel_rect) {
      panel.classList.add('hosted');
    }
  }
  panel.style.left = '80px';
  panel.style.top = '80px';
  panel.style.width = '520px';
  panel.style.height = '420px';
  canvas.appendChild(panel);
  state.panels.set(kind, panel);
  if (kind === 'web') scheduleWebPanelSync();
  if (!state.isRestoringPanels) {
    autoArrange(state.layout);
    persistPanels();
    triggerWorkbenchTransition();
  }
  return panel;
}

function setupRunPanel(root, promptText) {
  const outputs = root.querySelector('#outputs');
  const consoleEl = root.querySelector('#console');
  const pipeline = root.querySelector('#pipeline');
  const promptDisplay = root.querySelector('#promptDisplay');
  const runTimer = root.querySelector('#runTimer');
  const planList = root.querySelector('#planList');
  const tabs = root.querySelectorAll('.tabs button');
  tabs.forEach((tab) => {
    tab.addEventListener('click', () => {
      tabs.forEach((t) => t.classList.remove('active'));
      tab.classList.add('active');
      const mode = tab.getAttribute('data-tab');
      outputs.classList.toggle('hidden', mode !== 'outputs');
      consoleEl.classList.toggle('hidden', mode !== 'console');
    });
  });
  if (promptDisplay) {
    promptDisplay.textContent = promptText || '—';
  }
  const view = {
    outputs,
    consoleEl,
    pipeline,
    promptDisplay,
    runTimer,
    planList,
    planSteps: [],
    planCapture: false,
    outputsBuffer: [],
    consoleBuffer: [],
    pipelineChips: new Map(),
    pipelineState: {},
    timerId: null,
    timerStart: null,
  };
  initPipeline(view);
  initPlan(view);
  return view;
}

function trimLogBuffer(lines) {
  let totalChars = lines.reduce((acc, line) => acc + line.length, 0);
  while (lines.length > MAX_LOG_LINES || totalChars > MAX_LOG_CHARS) {
    const removed = lines.shift();
    if (removed) totalChars -= removed.length;
  }
}

function appendLog(view, target, text) {
  const lines = text.split('\n').filter((l) => l.length);
  const buffer = target === 'console' ? view.consoleBuffer : view.outputsBuffer;
  buffer.push(...lines.map((l) => `${l}\n`));
  trimLogBuffer(buffer);
  const el = target === 'console' ? view.consoleEl : view.outputs;
  if (el) el.textContent = buffer.join('');
}

function updatePipeline(view, stage, status) {
  if (!view.pipeline) return;
  let chip = view.pipelineChips.get(stage);
  if (!chip) return;
  if (status) chip.dataset.state = status;
  view.pipelineState[stage] = status || 'active';
}

function initPipeline(view) {
  if (!view.pipeline) return;
  view.pipeline.innerHTML = '';
  view.pipelineChips.clear();
  for (const stage of PIPELINE_STAGES) {
    const chip = document.createElement('span');
    chip.className = 'chip';
    chip.textContent = stage === 'queued' ? 'Queued' : stage === 'working' ? 'Working' : 'Done';
    view.pipeline.appendChild(chip);
    view.pipelineChips.set(stage, chip);
    view.pipelineState[stage] = 'idle';
  }
}

function initPlan(view) {
  if (!view.planList) return;
  view.planSteps = [];
  view.planCapture = false;
  renderPlan(view);
}

function renderPlan(view) {
  if (!view.planList) return;
  if (!view.planSteps.length) {
    view.planList.textContent = 'No plan yet.';
    view.planList.classList.add('muted');
    return;
  }
  view.planList.classList.remove('muted');
  view.planList.innerHTML = '';
  for (const step of view.planSteps) {
    const row = document.createElement('div');
    row.className = 'plan-step';
    row.dataset.state = step.state || 'planned';
    row.textContent = step.text || '…';
    view.planList.appendChild(row);
  }
}

function updatePlanFromLog(view, message) {
  if (!view || !message) return;
  const line = String(message).trim();
  if (!line) return;
  if (line === 'Plan:' || line.startsWith('Plan:')) {
    view.planSteps = [];
    view.planCapture = true;
    renderPlan(view);
    return;
  }
  if (view.planCapture && line.startsWith('- ')) {
    view.planSteps.push({ text: line.slice(2).trim(), state: 'planned' });
    renderPlan(view);
    return;
  }
  if (view.planCapture && !line.startsWith('- ')) {
    view.planCapture = false;
  }
  const stepMatch = line.match(/^Task\s+\d+\s+step\s+(\d+)\/(\d+):\s*(.+)$/i);
  if (stepMatch) {
    const idx = Math.max(0, Number(stepMatch[1]) - 1);
    const total = Math.max(1, Number(stepMatch[2]) || idx + 1);
    const text = stepMatch[3] ? stepMatch[3].trim() : '';
    while (view.planSteps.length < total) {
      view.planSteps.push({ text: '…', state: 'planned' });
    }
    view.planSteps.forEach((step, i) => {
      if (i < idx) step.state = 'done';
    });
    view.planSteps[idx] = { text: text || view.planSteps[idx]?.text || '…', state: 'active' };
    renderPlan(view);
    return;
  }
  if (/^Task\s+\d+\s+complete\./i.test(line)) {
    view.planSteps = view.planSteps.map((step) => ({ ...step, state: 'done' }));
    renderPlan(view);
    return;
  }
  if (line.includes('STARKY_UI_ACTION')) {
    const data = parseStarkyKeyValues(line, 'STARKY_UI_ACTION', ['action']);
    if (data.action) {
      const action = decodeURIComponent(data.action.replace(/\+/g, ' '));
      view.planSteps.push({ text: action, state: 'done' });
      renderPlan(view);
    }
  }
  const actionLine = line.startsWith('action:') ? line.replace(/^action:\s*/i, '') : line;
  if (actionLine.startsWith('/')) {
    const idx = view.planSteps.findIndex((step) => step.state !== 'done' && actionLine.includes(step.text));
    if (idx !== -1) {
      view.planSteps[idx].state = 'done';
      renderPlan(view);
    }
  }
}

function setupMediaPanel(root) {
  const addBtn = root.querySelector('#mediaAdd');
  const clearBtn = root.querySelector('#mediaClear');
  const saveBtn = root.querySelector('#mediaSave');
  const hostBtn = root.querySelector('#mediaHostOpen');
  const actionsBar = root.querySelector('.media-actions');
  const controlsRow = root.querySelector('.media-controls');
  const fileInput = root.querySelector('#mediaFileInput');
  const list = root.querySelector('#mediaList');
  const search = root.querySelector('#mediaSearch');
  const status = root.querySelector('#mediaStatus');
  const tabs = Array.from(root.querySelectorAll('[data-media-tab]'));
  const title = root.querySelector('#mediaTitle');
  const meta = root.querySelector('#mediaMeta');
  const artImg = root.querySelector('#mediaArtImg');
  const prevBtn = root.querySelector('#mediaPrev');
  const playBtn = root.querySelector('#mediaPlay');
  const pauseBtn = root.querySelector('#mediaPause');
  const nextBtn = root.querySelector('#mediaNext');
  const shuffleBtn = root.querySelector('#mediaShuffle');
  const repeatBtn = root.querySelector('#mediaRepeat');
  const stopBtn = root.querySelector('#mediaStop');
  const seek = root.querySelector('#mediaSeek');
  const timeCurrent = root.querySelector('#mediaTimeCurrent');
  const timeDuration = root.querySelector('#mediaTimeDuration');
  const progressWrap = root.querySelector('.media-progress');
  const video = root.querySelector('#mediaVideo');
  const audio = root.querySelector('#mediaAudio');
  const image = root.querySelector('#mediaImage');
  const pdf = root.querySelector('#mediaPdf');
  const empty = root.querySelector('#mediaEmpty');

  if (actionsBar) {
    addPanelHelpButton(actionsBar, {
      root,
      hint: 'Open Help for the Media Center',
      question: 'Guide me through the media player controls, queue, shuffle, and repeat.',
    });
  }
  // Add explicit help hints so the Help panel can guide users better.
  if (controlsRow) {
    controlsRow.setAttribute('data-starky-help-section', 'Playback controls');
  }
  addBtn?.setAttribute('data-starky-help', 'Add files to the media library');
  clearBtn?.setAttribute('data-starky-help', 'Clear the media library');
  saveBtn?.setAttribute('data-starky-help', 'Save a playlist snapshot');
  hostBtn?.setAttribute('data-starky-help', 'Open the system media player');
  prevBtn?.setAttribute('data-starky-help', 'Play the previous item');
  playBtn?.setAttribute('data-starky-help', 'Play the current item');
  pauseBtn?.setAttribute('data-starky-help', 'Pause playback');
  nextBtn?.setAttribute('data-starky-help', 'Play the next item');
  shuffleBtn?.setAttribute('data-starky-help', 'Toggle shuffle mode');
  repeatBtn?.setAttribute('data-starky-help', 'Toggle repeat mode');
  stopBtn?.setAttribute('data-starky-help', 'Stop playback and reset progress');
  search?.setAttribute('data-starky-help', 'Filter the media library');
  seek?.setAttribute('data-starky-help', 'Scrub through the current track');

  let items = [];
  let activeTab = 'all';
  let currentId = null;
  let playOrder = [];
  let playIndex = -1;
  let shuffle = false;
  let repeatMode = 'off';
  let mediaSessionActive = false;
  let seeking = false;
  let dragId = null;

  const kindLabels = {
    audio: 'Music',
    video: 'Video',
    image: 'Photo',
    pdf: 'Document',
    other: 'File'
  };

  const extKind = {
    audio: new Set(['mp3', 'wav', 'ogg', 'm4a', 'flac', 'aac']),
    video: new Set(['mp4', 'webm', 'mkv', 'mov']),
    image: new Set(['png', 'jpg', 'jpeg', 'gif', 'webp', 'bmp', 'tiff']),
    pdf: new Set(['pdf']),
  };

  function classifyFile(file) {
    const type = (file.type || '').toLowerCase();
    if (type.startsWith('audio/')) return 'audio';
    if (type.startsWith('video/')) return 'video';
    if (type.startsWith('image/')) return 'image';
    if (type === 'application/pdf') return 'pdf';
    const name = (file.name || '').toLowerCase();
    const ext = name.includes('.') ? name.split('.').pop() : '';
    for (const [kind, set] of Object.entries(extKind)) {
      if (set.has(ext)) return kind;
    }
    return 'other';
  }

  function currentItem() {
    return items.find((item) => item.id === currentId) || null;
  }

  function rebuildPlayOrder() {
    playOrder = items.map((item) => item.id);
    if (shuffle) {
      for (let i = playOrder.length - 1; i > 0; i -= 1) {
        const j = Math.floor(Math.random() * (i + 1));
        [playOrder[i], playOrder[j]] = [playOrder[j], playOrder[i]];
      }
    }
    playIndex = currentId ? playOrder.indexOf(currentId) : -1;
  }

  function setPlayIndexById(id) {
    playIndex = playOrder.indexOf(id);
  }

  function allowReorder() {
    const query = (search?.value || '').trim();
    return activeTab === 'all' && !query;
  }

  function updateRepeatButton() {
    if (!repeatBtn) return;
    repeatBtn.classList.toggle('active', repeatMode !== 'off');
    repeatBtn.textContent = repeatMode === 'one' ? 'Repeat One' : repeatMode === 'all' ? 'Repeat All' : 'Repeat Off';
  }

  function getMediaTiming() {
    const item = currentItem();
    if (!item) return { playing: false, positionMs: 0, durationMs: 0, progress: 0 };
    const el = item.kind === 'audio' ? audio : item.kind === 'video' ? video : null;
    if (!el) return { playing: false, positionMs: 0, durationMs: 0, progress: 0 };
    const duration = Number.isFinite(el.duration) ? el.duration : 0;
    const current = Number.isFinite(el.currentTime) ? el.currentTime : 0;
    const progress = duration > 0 ? current / duration : 0;
    return {
      playing: !el.paused,
      positionMs: current * 1000,
      durationMs: duration * 1000,
      progress,
    };
  }

  function updateMediaProgress(positionMs, durationMs) {
    if (seeking) return;
    if (seek) {
      const pct = durationMs > 0 ? Math.round((positionMs / durationMs) * 1000) : 0;
      seek.value = String(pct);
    }
    if (timeCurrent) timeCurrent.textContent = formatDuration(positionMs);
    if (timeDuration) timeDuration.textContent = formatDuration(durationMs);
  }

  function updateAdaptiveMedia(playingOverride) {
    if (!(window.Starky && window.Starky.adaptive && window.Starky.adaptive.setMedia)) return;
    const item = currentItem();
    const titleText = item ? item.name : 'Media';
    const subtitle = item ? (kindLabels[item.kind] || 'Media') : '';
    const timing = getMediaTiming();
    const playing = typeof playingOverride === 'boolean' ? playingOverride : timing.playing;
    window.Starky.adaptive.setMedia({
      active: Boolean(item) && mediaSessionActive,
      playing: Boolean(playing),
      title: titleText,
      subtitle,
      progress: timing.progress,
      positionMs: timing.positionMs,
      durationMs: timing.durationMs,
      onPrev: () => playPrev(),
      onNext: () => playNext(),
      onToggle: () => togglePlayPause(),
      onEnd: () => endMediaSession(),
    });
  }

  function togglePlayPause() {
    const item = currentItem();
    if (!item) return;
    mediaSessionActive = true;
    if (item.kind === 'audio') {
      if (audio.paused) audio.play().catch(() => {}); else audio.pause();
      updateAdaptiveMedia(!audio.paused);
    }
    if (item.kind === 'video') {
      if (video.paused) video.play().catch(() => {}); else video.pause();
      updateAdaptiveMedia(!video.paused);
    }
  }

  function endMediaSession() {
    const item = currentItem();
    if (item?.kind === 'audio') audio.pause();
    if (item?.kind === 'video') video.pause();
    mediaSessionActive = false;
    updateAdaptiveMedia(false);
  }

  function playNext(opts = {}) {
    if (!playOrder.length) return;
    const wrap = Object.prototype.hasOwnProperty.call(opts, 'wrap') ? opts.wrap : repeatMode === 'all';
    const autoplay = Object.prototype.hasOwnProperty.call(opts, 'autoplay') ? opts.autoplay : true;
    if (playIndex === -1) {
      playIndex = 0;
    } else if (playIndex + 1 < playOrder.length) {
      playIndex += 1;
    } else if (wrap) {
      playIndex = 0;
    } else {
      updateAdaptiveMedia(false);
      return;
    }
    const id = playOrder[playIndex];
    const item = items.find((entry) => entry.id === id);
    if (item) {
      setActiveMedia(item, autoplay);
      renderList();
    }
  }

  function playPrev(opts = {}) {
    if (!playOrder.length) return;
    const wrap = Object.prototype.hasOwnProperty.call(opts, 'wrap') ? opts.wrap : repeatMode === 'all';
    const autoplay = Object.prototype.hasOwnProperty.call(opts, 'autoplay') ? opts.autoplay : true;
    if (playIndex === -1) {
      playIndex = 0;
    } else if (playIndex > 0) {
      playIndex -= 1;
    } else if (wrap) {
      playIndex = playOrder.length - 1;
    } else {
      updateAdaptiveMedia(false);
      return;
    }
    const id = playOrder[playIndex];
    const item = items.find((entry) => entry.id === id);
    if (item) {
      setActiveMedia(item, autoplay);
      renderList();
    }
  }

  function toggleShuffle() {
    shuffle = !shuffle;
    if (shuffleBtn) shuffleBtn.classList.toggle('active', shuffle);
    rebuildPlayOrder();
  }

  function toggleRepeat() {
    if (repeatMode === 'off') repeatMode = 'all';
    else if (repeatMode === 'all') repeatMode = 'one';
    else repeatMode = 'off';
    updateRepeatButton();
  }

  function handleEnded(kind) {
    const item = currentItem();
    if (!item) return;
    if (repeatMode === 'one') {
      if (kind === 'audio') {
        audio.currentTime = 0;
        audio.play().catch(() => {});
      } else if (kind === 'video') {
        video.currentTime = 0;
        video.play().catch(() => {});
      }
      return;
    }
    if (repeatMode === 'all') {
      playNext({ wrap: true, autoplay: true });
      return;
    }
    if (playIndex < playOrder.length - 1) {
      playNext({ wrap: false, autoplay: true });
      return;
    }
    updateAdaptiveMedia(false);
  }

  function syncMediaTiming() {
    const timing = getMediaTiming();
    updateMediaProgress(timing.positionMs, timing.durationMs);
    if (mediaSessionActive) {
      updateAdaptiveMedia(timing.playing);
    }
  }

  function setControlsEnabled(enabled) {
    if (playBtn) playBtn.disabled = !enabled;
    if (pauseBtn) pauseBtn.disabled = !enabled;
    if (stopBtn) stopBtn.disabled = !enabled;
    if (seek) seek.disabled = !enabled;
  }

  function clearView() {
    video.classList.add('hidden');
    audio.classList.add('hidden');
    image.classList.add('hidden');
    pdf.classList.add('hidden');
    empty.classList.remove('hidden');
    if (video) {
      video.pause();
      video.removeAttribute('src');
      video.load();
    }
    if (audio) {
      audio.pause();
      audio.removeAttribute('src');
      audio.load();
    }
    if (image) image.removeAttribute('src');
    if (pdf) pdf.removeAttribute('src');
    if (title) title.textContent = 'Nothing playing';
    if (meta) meta.textContent = 'Add files to get started.';
    if (progressWrap) progressWrap.classList.add('hidden');
    if (artImg) {
      artImg.removeAttribute('src');
      artImg.classList.add('hidden');
    }
    setControlsEnabled(false);
    mediaSessionActive = false;
    updateMediaProgress(0, 0);
    if (window.Starky && window.Starky.adaptive) {
      window.Starky.adaptive.clearMedia?.();
    }
  }

  function setActiveMedia(item, autoplay = false) {
    if (!item) {
      currentId = null;
      clearView();
      status.textContent = 'No media loaded';
      return;
    }
    currentId = item.id;
    mediaSessionActive = true;
    empty.classList.add('hidden');
    video.classList.add('hidden');
    audio.classList.add('hidden');
    image.classList.add('hidden');
    pdf.classList.add('hidden');

    if (title) title.textContent = item.name || 'Untitled';
    if (meta) meta.textContent = `${kindLabels[item.kind] || 'Media'} • ${(item.size / (1024 * 1024)).toFixed(2)} MB`;

    if (artImg) {
      if (item.kind === 'image') {
        artImg.src = item.url;
        artImg.classList.remove('hidden');
      } else {
        artImg.removeAttribute('src');
        artImg.classList.add('hidden');
      }
    }

    if (item.kind === 'video') {
      if (progressWrap) progressWrap.classList.remove('hidden');
      video.src = item.url;
      video.classList.remove('hidden');
      setControlsEnabled(true);
      if (autoplay) video.play().catch(() => {});
    } else if (item.kind === 'audio') {
      if (progressWrap) progressWrap.classList.remove('hidden');
      audio.src = item.url;
      audio.classList.remove('hidden');
      setControlsEnabled(true);
      if (autoplay) audio.play().catch(() => {});
    } else if (item.kind === 'image') {
      if (progressWrap) progressWrap.classList.add('hidden');
      image.src = item.url;
      image.classList.remove('hidden');
      setControlsEnabled(false);
    } else if (item.kind === 'pdf') {
      if (progressWrap) progressWrap.classList.add('hidden');
      pdf.src = item.url;
      pdf.classList.remove('hidden');
      setControlsEnabled(false);
    } else {
      if (progressWrap) progressWrap.classList.add('hidden');
      setControlsEnabled(false);
      empty.classList.remove('hidden');
    }
    rebuildPlayOrder();
    setPlayIndexById(item.id);
    status.textContent = `${item.name} loaded`;
    updateAdaptiveMedia(Boolean(autoplay));
    const timing = getMediaTiming();
    updateMediaProgress(timing.positionMs, timing.durationMs);
  }

  function reorderItems(fromId, toId) {
    if (!fromId || !toId || fromId === toId) return;
    const fromIndex = items.findIndex((item) => item.id === fromId);
    const toIndex = items.findIndex((item) => item.id === toId);
    if (fromIndex === -1 || toIndex === -1) return;
    const [moved] = items.splice(fromIndex, 1);
    items.splice(toIndex, 0, moved);
    rebuildPlayOrder();
    if (currentId) setPlayIndexById(currentId);
    renderList();
  }

  function renderList() {
    list.innerHTML = '';
    const query = (search?.value || '').trim().toLowerCase();
    const filtered = items.filter((item) => {
      if (activeTab !== 'all' && item.kind !== activeTab) return false;
      if (query && !item.name.toLowerCase().includes(query)) return false;
      return true;
    });
    if (!filtered.length) {
      const emptyRow = document.createElement('div');
      emptyRow.className = 'muted';
      emptyRow.textContent = 'No media files yet.';
      list.appendChild(emptyRow);
      return;
    }
    for (const item of filtered) {
      const row = document.createElement('div');
      row.className = 'list-item';
      if (item.id === currentId) row.classList.add('active');
      row.dataset.id = item.id;
      const label = document.createElement('div');
      label.textContent = `${item.name}`;
      const metaLabel = document.createElement('div');
      metaLabel.className = 'muted';
      metaLabel.textContent = kindLabels[item.kind] || 'Media';
      row.appendChild(label);
      row.appendChild(metaLabel);
      row.addEventListener('click', () => {
        setActiveMedia(item);
        renderList();
      });
      row.addEventListener('dblclick', () => {
        setActiveMedia(item, true);
        renderList();
      });
      if (allowReorder()) {
        row.draggable = true;
        row.addEventListener('dragstart', (e) => {
          dragId = item.id;
          row.classList.add('dragging');
          try {
            e.dataTransfer.setData('text/plain', item.id);
          } catch {}
        });
        row.addEventListener('dragover', (e) => {
          if (!dragId || dragId === item.id) return;
          e.preventDefault();
          row.classList.add('dragover');
        });
        row.addEventListener('dragleave', () => row.classList.remove('dragover'));
        row.addEventListener('drop', (e) => {
          e.preventDefault();
          row.classList.remove('dragover');
          const source = dragId || '';
          dragId = null;
          reorderItems(source, item.id);
        });
        row.addEventListener('dragend', () => {
          row.classList.remove('dragging');
          dragId = null;
        });
      }
      list.appendChild(row);
    }
  }

  function addFiles(fileList) {
    const now = Date.now();
    const files = Array.from(fileList || []);
    for (const file of files) {
      const url = URL.createObjectURL(file);
      items.push({
        id: `media_${now}_${Math.random().toString(36).slice(2, 7)}`,
        name: file.name || 'Untitled',
        type: file.type || '',
        size: file.size || 0,
        kind: classifyFile(file),
        url,
        addedAt: now,
      });
    }
    rebuildPlayOrder();
    renderList();
    if (!currentId && items.length) {
      setActiveMedia(items[0]);
    }
    status.textContent = `${files.length} file(s) added`;
  }

  function clearAll() {
    for (const item of items) {
      try { URL.revokeObjectURL(item.url); } catch {}
    }
    items = [];
    currentId = null;
    playOrder = [];
    playIndex = -1;
    renderList();
    clearView();
    status.textContent = 'Library cleared';
  }

  function setActiveTab(tab) {
    activeTab = tab;
    tabs.forEach((btn) => btn.classList.toggle('active', btn.getAttribute('data-media-tab') === tab));
    renderList();
  }

  addBtn.addEventListener('click', () => fileInput.click());
  fileInput.addEventListener('change', () => {
    if (fileInput.files && fileInput.files.length) {
      addFiles(fileInput.files);
      fileInput.value = '';
    }
  });
  clearBtn.addEventListener('click', clearAll);
  if (search) search.addEventListener('input', renderList);
  if (saveBtn) {
    saveBtn.addEventListener('click', () => {
      if (!items.length) {
        status.textContent = 'No media to save.';
        return;
      }
      const payload = {
        version: 1,
        createdAt: new Date().toISOString(),
        items: items.map((item) => ({
          name: item.name,
          type: item.type,
          size: item.size,
          kind: item.kind,
          addedAt: item.addedAt,
        })),
      };
      try {
        const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' });
        const url = URL.createObjectURL(blob);
        const link = document.createElement('a');
        link.href = url;
        link.download = `starkygui_playlist_${Date.now()}.json`;
        link.click();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
        status.textContent = 'Playlist saved.';
      } catch {
        status.textContent = 'Playlist save failed.';
      }
    });
  }
  if (seek) {
    const applySeek = () => {
      const item = currentItem();
      if (!item) return;
      const timing = getMediaTiming();
      const durationMs = timing.durationMs || 0;
      if (!durationMs) return;
      const pct = Number(seek.value || 0) / 1000;
      const targetMs = Math.max(0, Math.min(durationMs, durationMs * pct));
      if (item.kind === 'audio') audio.currentTime = targetMs / 1000;
      if (item.kind === 'video') video.currentTime = targetMs / 1000;
      updateMediaProgress(targetMs, durationMs);
      if (mediaSessionActive) updateAdaptiveMedia(timing.playing);
    };
    seek.addEventListener('input', () => {
      seeking = true;
      applySeek();
    });
    seek.addEventListener('change', () => {
      seeking = false;
      applySeek();
    });
  }

  for (const btn of tabs) {
    btn.addEventListener('click', () => setActiveTab(btn.getAttribute('data-media-tab')));
  }

  playBtn.addEventListener('click', () => {
    const item = currentItem();
    if (!item) return;
    mediaSessionActive = true;
    if (item.kind === 'audio') audio.play().catch(() => {});
    if (item.kind === 'video') video.play().catch(() => {});
    updateAdaptiveMedia(true);
  });
  pauseBtn.addEventListener('click', () => {
    const item = currentItem();
    if (!item) return;
    if (item.kind === 'audio') audio.pause();
    if (item.kind === 'video') video.pause();
    updateAdaptiveMedia(false);
  });
  stopBtn.addEventListener('click', () => {
    const item = currentItem();
    if (!item) return;
    if (item.kind === 'audio') {
      audio.pause();
      audio.currentTime = 0;
    }
    if (item.kind === 'video') {
      video.pause();
      video.currentTime = 0;
    }
    updateAdaptiveMedia(false);
    updateMediaProgress(0, getMediaTiming().durationMs);
  });

  if (prevBtn) prevBtn.addEventListener('click', () => playPrev());
  if (nextBtn) nextBtn.addEventListener('click', () => playNext());
  if (shuffleBtn) shuffleBtn.addEventListener('click', () => toggleShuffle());
  if (repeatBtn) repeatBtn.addEventListener('click', () => toggleRepeat());

  audio.addEventListener('ended', () => handleEnded('audio'));
  video.addEventListener('ended', () => handleEnded('video'));
  audio.addEventListener('play', () => {
    mediaSessionActive = true;
    updateAdaptiveMedia(true);
  });
  video.addEventListener('play', () => {
    mediaSessionActive = true;
    updateAdaptiveMedia(true);
  });
  audio.addEventListener('pause', () => updateAdaptiveMedia(false));
  video.addEventListener('pause', () => updateAdaptiveMedia(false));
  audio.addEventListener('timeupdate', () => syncMediaTiming());
  video.addEventListener('timeupdate', () => syncMediaTiming());
  audio.addEventListener('loadedmetadata', () => syncMediaTiming());
  video.addEventListener('loadedmetadata', () => syncMediaTiming());
  audio.addEventListener('durationchange', () => syncMediaTiming());
  video.addEventListener('durationchange', () => syncMediaTiming());

  const hasHost = !!(state.host && state.host.open_media);
  if (hostBtn) {
    hostBtn.style.display = hasHost ? '' : 'none';
    if (hasHost) {
      hostBtn.addEventListener('click', () => {
        state.host.open_media();
        status.textContent = 'Opening system player...';
      });
    }
  }

  clearView();
  renderList();
  updateRepeatButton();

  // Expose a simple controller so Sparrow can run local media intents.
  setTimeout(() => {
    const panelKey = panelKeyFromRoot(root) || 'media';
    state.mediaController = {
      panelKey,
      ensurePanel: () => showPanel('media'),
      hasMedia: () => items.length > 0,
      play: () => {
        const item = currentItem() || items[0];
        if (!item) return false;
        setActiveMedia(item, true);
        renderList();
        return true;
      },
      pause: () => {
        const item = currentItem();
        if (!item) return false;
        if (item.kind === 'audio') audio.pause();
        if (item.kind === 'video') video.pause();
        updateAdaptiveMedia(false);
        return true;
      },
      stop: () => {
        const item = currentItem();
        if (!item) return false;
        if (item.kind === 'audio') {
          audio.pause();
          audio.currentTime = 0;
        }
        if (item.kind === 'video') {
          video.pause();
          video.currentTime = 0;
        }
        updateAdaptiveMedia(false);
        updateMediaProgress(0, getMediaTiming().durationMs);
        return true;
      },
      next: () => { playNext(); return true; },
      prev: () => { playPrev(); return true; },
      shuffle: () => { toggleShuffle(); return true; },
      repeat: () => { toggleRepeat(); return true; },
      end: () => { endMediaSession(); return true; },
    };
  }, 0);
}

function setupWebPanel(root) {
  const input = root.querySelector('#webUrl');
  const go = root.querySelector('#webGo');
  const frame = root.querySelector('#webFrame');
  const note = root.querySelector('#webEmbedNote');
  const controls = root.querySelector('.controls');
  const useHostView = !!(state.host && state.host.load_web_panel && state.host.set_web_panel_rect);
  if (controls) {
    addPanelHelpButton(controls, {
      root,
      hint: 'Open Help for the browser panel',
      question: 'Help me use the browser panel and explain why some sites may not embed.',
    });
    controls.setAttribute('data-starky-help-section', 'Browser controls');
  }
  input?.setAttribute('data-starky-help', 'Enter a URL or search term');
  go?.setAttribute('data-starky-help', 'Open the URL or search');
  const openUrl = () => {
    const raw = input.value.trim();
    if (!raw) return;
    const isUrl = /^https?:\/\//i.test(raw);
    const url = isUrl
      ? raw
      : `https://www.google.com/search?q=${encodeURIComponent(raw)}`;
    if (useHostView) {
      state.host.load_web_panel(url);
      syncWebPanelRect();
      if (note) note.textContent = 'Workbench browser active.';
    } else {
      frame.src = url;
      frame.classList.remove('hidden');
      if (note) note.textContent = 'Workbench-only embed. If a page is blank, it likely blocks iframes.';
    }
    state.lastBrowserUrl = url;
  };
  go.addEventListener('click', openUrl);
  input.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') {
      e.preventDefault();
      openUrl();
    }
  });
  input.value = 'https://www.google.com';
  state.lastBrowserUrl = input.value;
  if (useHostView) {
    state.host.load_web_panel(input.value);
    if (note) note.textContent = 'Workbench browser active.';
    frame.classList.remove('hidden');
  } else {
    frame.src = input.value;
  }
}

function ensureStarkyBrowser(url) {
  let panel = showPanel('web');
  const frame = panel?.querySelector?.('#webFrame');
  const input = panel?.querySelector?.('#webUrl');
  const resolved = resolveStarkyUrl(url);
  if (input && resolved) input.value = resolved;
  if (resolved) state.lastBrowserUrl = resolved;
  if (resolved && state.host && state.host.load_web_panel && state.host.set_web_panel_rect) {
    state.host.load_web_panel(resolved);
    panel?.classList?.add('hosted');
    syncWebPanelRect();
  } else if (frame && resolved) {
    frame.src = resolved;
    frame.classList.remove('hidden');
  }
}

function refreshWebPanelMode() {
  const panel = state.panels.get('web');
  if (!panel) return;
  const frame = panel.querySelector('#webFrame');
  const input = panel.querySelector('#webUrl');
  if (input && !input.value) input.value = 'https://www.google.com';
  if (state.host && state.host.load_web_panel && state.host.set_web_panel_rect) {
    panel.classList.add('hosted');
    const url = state.lastBrowserUrl || input?.value || 'https://www.google.com';
    if (url) state.host.load_web_panel(url);
    syncWebPanelRect();
    return;
  }
  if (frame && state.lastBrowserUrl) {
    frame.src = state.lastBrowserUrl;
    frame.classList.remove('hidden');
  }
}

function resolveStarkyUrl(url) {
  if (!url) return '';
  if (url.startsWith('starky://calculator')) {
    return `${window.location.origin}/apps/calculator.html`;
  }
  return url;
}

function setupWorkspacePanel(root) {
  const list = root.querySelector('#workspaceList');
  const snapshotsList = root.querySelector('#workspaceSnapshots');
  const saveBtn = root.querySelector('#workspaceSave');
  const refreshBtn = root.querySelector('#workspaceRefresh');
  const nameInput = root.querySelector('#workspaceName');
  const restoreToggle = root.querySelector('#workspaceRestoreOnLaunch');
  const startupLabel = root.querySelector('#workspaceStartupLabel');
  const clearStartup = root.querySelector('#workspaceClearStartup');
  const workbenchList = root.querySelector('#workbenchList');
  const workbenchAdd = root.querySelector('#workbenchAdd');
  const workbenchRename = root.querySelector('#workbenchRename');
  const workbenchName = root.querySelector('#workbenchName');
  const sessionName = root.querySelector('#workbenchSessionName');
  const sessionSave = root.querySelector('#workbenchSessionSave');
  const sessionList = root.querySelector('#workbenchSessions');

  workbenchAdd?.setAttribute('data-starky-help', 'Create a new workbench (virtual desktop)');
  workbenchRename?.setAttribute('data-starky-help', 'Rename the active workbench');
  workbenchName?.setAttribute('data-starky-help', 'Name for a new or renamed workbench');
  sessionSave?.setAttribute('data-starky-help', 'Save all workbenches as a session group');
  sessionName?.setAttribute('data-starky-help', 'Optional session name');

  const renderPanels = () => {
    list.innerHTML = '';
    for (const [key, panel] of state.panels.entries()) {
      if (!panel || !panel.isConnected) continue;
      const item = document.createElement('div');
      item.className = 'list-item';
      item.textContent = `${key} — open`;
      list.appendChild(item);
    }
    if (!list.children.length) {
      const empty = document.createElement('div');
      empty.className = 'muted';
      empty.textContent = 'No panels open.';
      list.appendChild(empty);
    }
  };

  const renderWorkbenches = () => {
    if (!workbenchList) return;
    workbenchList.innerHTML = '';
    const activeId = getActiveWorkbenchId();
    const items = state.workbenches.list || [];
    if (!items.length) {
      const empty = document.createElement('div');
      empty.className = 'muted';
      empty.textContent = 'No workbenches.';
      workbenchList.appendChild(empty);
      return;
    }
    for (const wb of items) {
      const row = document.createElement('div');
      row.className = 'list-item';
      const label = document.createElement('div');
      const isActive = wb.id === activeId;
      const empty = !workbenchHasPanels(wb.id);
      label.textContent = `${wb.name || 'Desktop'}${isActive ? ' (active)' : ''}${empty ? ' (empty)' : ''}`;
      const actions = document.createElement('div');
      actions.className = 'list-actions';
      const switchBtn = document.createElement('button');
      switchBtn.textContent = isActive ? 'Current' : 'Switch';
      switchBtn.disabled = isActive;
      switchBtn.addEventListener('click', () => {
        switchWorkbench(wb.id, { onSwitch: render });
        render();
      });
      const delBtn = document.createElement('button');
      delBtn.textContent = 'Delete';
      delBtn.disabled = items.length <= 1;
      delBtn.addEventListener('click', () => {
        if (items.length <= 1) return;
        const ok = window.confirm(`Delete "${wb.name || 'Desktop'}"?`);
        if (!ok) return;
        deleteWorkbenchById(wb.id);
        render();
      });
      actions.appendChild(switchBtn);
      actions.appendChild(delBtn);
      row.appendChild(label);
      row.appendChild(actions);
      workbenchList.appendChild(row);
    }
  };

  const renderSessions = () => {
    if (!sessionList) return;
    sessionList.innerHTML = '';
    const items = loadWorkbenchGroups();
    if (!items.length) {
      const empty = document.createElement('div');
      empty.className = 'muted';
      empty.textContent = 'No sessions saved yet.';
      sessionList.appendChild(empty);
      return;
    }
    const startupId = loadSetting(WORKBENCH_GROUP_STARTUP_KEY, '');
    for (const group of items) {
      const row = document.createElement('div');
      row.className = 'list-item';
      const label = document.createElement('div');
      const isStartup = group.id === startupId;
      label.textContent = `${group.name || 'Session'} — ${group.updated_at || group.created_at || ''}${isStartup ? ' (startup)' : ''}`;
      const actions = document.createElement('div');
      actions.className = 'list-actions';
      const loadBtn = document.createElement('button');
      loadBtn.textContent = 'Load';
      loadBtn.addEventListener('click', () => {
        applyWorkbenchGroup(group);
        render();
      });
      const startupBtn = document.createElement('button');
      startupBtn.textContent = 'Set as startup';
      startupBtn.addEventListener('click', () => {
        setStartupWorkbenchGroupId(group.id);
        setStartupSnapshotId('');
        setWorkspaceRestoreOnLaunch(true);
        if (restoreToggle) restoreToggle.checked = true;
        render();
      });
      const delBtn = document.createElement('button');
      delBtn.textContent = 'Delete';
      delBtn.addEventListener('click', () => {
        const remaining = loadWorkbenchGroups().filter((g) => g.id !== group.id);
        saveWorkbenchGroups(remaining);
        if (group.id === startupId) {
          setStartupWorkbenchGroupId('');
        }
        render();
      });
      actions.appendChild(loadBtn);
      actions.appendChild(startupBtn);
      actions.appendChild(delBtn);
      row.appendChild(label);
      row.appendChild(actions);
      sessionList.appendChild(row);
    }
  };

  const renderSnapshots = () => {
    snapshotsList.innerHTML = '';
    const items = loadWorkbenchSnapshots();
    if (!items.length) {
      const empty = document.createElement('div');
      empty.className = 'muted';
      empty.textContent = 'No snapshots saved yet.';
      snapshotsList.appendChild(empty);
      return;
    }
    for (const snap of items) {
      const row = document.createElement('div');
      row.className = 'list-item';
      const label = document.createElement('div');
      const isStartup = snap.id === state.workspace.startupId;
      label.textContent = `${snap.name} — ${snap.updated_at || snap.created_at || ''}${isStartup ? ' (startup)' : ''}`;
      const actions = document.createElement('div');
      actions.className = 'list-actions';
      const loadBtn = document.createElement('button');
      loadBtn.textContent = 'Load';
      loadBtn.addEventListener('click', () => {
        restoreWorkbenchSnapshot(snap);
      });
      const startupBtn = document.createElement('button');
      startupBtn.textContent = 'Set as startup';
      startupBtn.addEventListener('click', () => {
        setStartupSnapshotId(snap.id);
        setStartupWorkbenchGroupId('');
        setWorkspaceRestoreOnLaunch(true);
        if (restoreToggle) restoreToggle.checked = true;
        renderSnapshots();
        renderStartupLabel();
      });
      const delBtn = document.createElement('button');
      delBtn.textContent = 'Delete';
      delBtn.addEventListener('click', () => {
        const remaining = loadWorkbenchSnapshots().filter((s) => s.id !== snap.id);
        saveWorkbenchSnapshots(remaining);
        if (snap.id === state.workspace.startupId) {
          setStartupSnapshotId('');
          setWorkspaceRestoreOnLaunch(false);
          if (restoreToggle) restoreToggle.checked = false;
          renderStartupLabel();
        }
        renderSnapshots();
      });
      actions.appendChild(loadBtn);
      actions.appendChild(startupBtn);
      actions.appendChild(delBtn);
      row.appendChild(label);
      row.appendChild(actions);
      snapshotsList.appendChild(row);
    }
  };

  const renderStartupLabel = () => {
    if (!startupLabel) return;
    const groupId = loadSetting(WORKBENCH_GROUP_STARTUP_KEY, '');
    if (groupId) {
      const group = loadWorkbenchGroups().find((g) => g.id === groupId);
      startupLabel.textContent = `Startup: ${group ? group.name : groupId}`;
      return;
    }
    if (!state.workspace.startupId) {
      startupLabel.textContent = 'Startup: default';
      return;
    }
    const snap = loadWorkbenchSnapshots().find((s) => s.id === state.workspace.startupId);
    const name = snap ? snap.name : state.workspace.startupId;
    startupLabel.textContent = `Startup: ${name}`;
  };

  const render = () => {
    renderPanels();
    renderWorkbenches();
    renderSessions();
    renderSnapshots();
    renderStartupLabel();
  };

  if (saveBtn) {
    saveBtn.addEventListener('click', () => {
      const name = nameInput ? nameInput.value.trim() : '';
      saveWorkbenchSnapshot(name);
      if (nameInput) nameInput.value = '';
      renderSnapshots();
    });
  }
  if (workbenchAdd) {
    workbenchAdd.addEventListener('click', () => {
      const list = state.workbenches.list || [];
      const name = workbenchName ? workbenchName.value.trim() : '';
      const entry = createWorkbenchEntry(list, name || undefined);
      state.workbenches.list = ensureExtraWorkbench([...list, entry]);
      saveWorkbenchesToStorage(state.workbenches.list, state.workbenches.activeId);
      if (workbenchName) workbenchName.value = '';
      switchWorkbench(entry.id, { onSwitch: render });
      render();
    });
  }
  if (workbenchRename && workbenchName) {
    workbenchRename.addEventListener('click', () => {
      const name = workbenchName.value.trim();
      if (!name) return;
      const activeId = getActiveWorkbenchId();
      const target = state.workbenches.list.find((w) => w.id === activeId);
      if (!target) return;
      target.name = name;
      target.updated_at = new Date().toISOString();
      saveWorkbenchesToStorage(state.workbenches.list, state.workbenches.activeId);
      workbenchName.value = '';
      renderWorkbenches();
    });
  }
  if (sessionSave) {
    sessionSave.addEventListener('click', () => {
      const name = sessionName ? sessionName.value.trim() : '';
      saveWorkbenchGroup(name);
      if (sessionName) sessionName.value = '';
      renderSessions();
    });
  }
  if (refreshBtn) refreshBtn.addEventListener('click', render);
  if (restoreToggle) {
    restoreToggle.checked = !!state.workspace.restoreOnLaunch;
    restoreToggle.addEventListener('change', () => {
      setWorkspaceRestoreOnLaunch(restoreToggle.checked);
      renderStartupLabel();
    });
  }
  if (clearStartup) {
    clearStartup.addEventListener('click', () => {
      setStartupSnapshotId('');
      setWorkspaceRestoreOnLaunch(false);
      setStartupWorkbenchGroupId('');
      if (restoreToggle) restoreToggle.checked = false;
      renderStartupLabel();
      renderSessions();
      renderSnapshots();
    });
  }
  if (!root.dataset.workbenchListener) {
    window.addEventListener('starky:workbench-switch', () => render());
    root.dataset.workbenchListener = 'true';
  }
  render();
}

function setupProjectsPanel(root) {
  const status = root.querySelector('#projectsStatus');
  const list = root.querySelector('#projectsList');
  const refreshBtn = root.querySelector('#projectsRefresh');
  const nameInput = root.querySelector('#projectsName');
  const descInput = root.querySelector('#projectsDesc');
  const createBtn = root.querySelector('#projectsCreate');
  const select = root.querySelector('#projectsSelect');
  const openBtn = root.querySelector('#projectsOpen');

  if (createBtn) createBtn.setAttribute('data-starky-help', 'Create a new project');
  if (openBtn) openBtn.setAttribute('data-starky-help', 'Set the selected project as active');

  const render = async () => {
    if (list) list.innerHTML = '';
    if (select) select.innerHTML = '';
    if (!status) return;
    if (!(state.host && state.host.list_projects)) {
      status.textContent = 'Projects require the StarkyGUI host (Qt) to be available.';
      return;
    }
    try {
      const raw = await hostCall('list_projects');
      const obj = typeof raw === 'string' ? JSON.parse(raw || '{}') : (raw || {});
      const active = String(obj.active || '');
      const projects = Array.isArray(obj.projects) ? obj.projects : [];
      if (!projects.length) {
        status.textContent = 'No projects yet. Create one above.';
        return;
      }
      status.textContent = active ? `Active: ${active}` : 'Active: (none)';

      // Populate select + list
      if (select) {
        const empty = document.createElement('option');
        empty.value = '';
        empty.textContent = 'Select a project…';
        select.appendChild(empty);
      }
      for (const p of projects) {
        const pid = String(p.project_id || p.projectId || p.id || '');
        const name = String(p.name || pid);
        const desc = String(p.description || '');
        if (!pid) continue;
        if (select) {
          const opt = document.createElement('option');
          opt.value = pid;
          opt.textContent = `${name} (${pid})`;
          if (active && pid === active) opt.selected = true;
          select.appendChild(opt);
        }
        if (list) {
          const row = document.createElement('div');
          row.className = 'list-item';
          const label = document.createElement('div');
          label.textContent = `${pid} — ${name}${desc ? ` — ${desc}` : ''}`;
          const actions = document.createElement('div');
          actions.className = 'controls';
          const btn = document.createElement('button');
          btn.textContent = pid === active ? 'Active' : 'Open';
          btn.disabled = pid === active;
          btn.addEventListener('click', async () => {
            await hostCall('set_active_project', pid);
            render();
          });
          actions.appendChild(btn);
          row.appendChild(label);
          row.appendChild(actions);
          list.appendChild(row);
        }
      }
    } catch (err) {
      status.textContent = `Error: ${err && err.message ? err.message : err}`;
    }
  };

  refreshBtn?.addEventListener('click', render);

  createBtn?.addEventListener('click', async () => {
    const name = (nameInput?.value || '').trim();
    const desc = (descInput?.value || '').trim();
    if (!name) {
      if (status) status.textContent = 'Project name is required.';
      return;
    }
    if (!(state.host && state.host.create_project)) {
      if (status) status.textContent = 'Host create_project not available.';
      return;
    }
    try {
      await hostCall('create_project', name, desc);
      if (nameInput) nameInput.value = '';
      if (descInput) descInput.value = '';
      render();
    } catch {
      if (status) status.textContent = 'Create failed.';
    }
  });

  openBtn?.addEventListener('click', async () => {
    const pid = String(select?.value || '').trim();
    if (!pid) return;
    await hostCall('set_active_project', pid);
    render();
  });

  render();
}

function setupApprovalsPanel(root) {
  const list = root.querySelector('#approvalsList');
  const refreshBtn = root.querySelector('#approvalsRefresh');
  const clearBtn = root.querySelector('#approvalsClear');
  const autoToggle = root.querySelector('#approvalsAuto');

  const render = () => {
    list.innerHTML = '';
    const always = Array.from(getAlwaysAllow());
    if (!always.length) {
      const empty = document.createElement('div');
      empty.className = 'muted';
      empty.textContent = 'No persistent approvals saved.';
      list.appendChild(empty);
      return;
    }
    for (const entry of always) {
      const row = document.createElement('div');
      row.className = 'list-item';
      const label = document.createElement('div');
      label.textContent = entry;
      const actions = document.createElement('div');
      actions.className = 'list-actions';
      const remove = document.createElement('button');
      remove.textContent = 'Remove';
      remove.addEventListener('click', () => {
        const set = getAlwaysAllow();
        set.delete(entry);
        saveAlwaysAllow(set);
        render();
      });
      actions.appendChild(remove);
      row.appendChild(label);
      row.appendChild(actions);
      list.appendChild(row);
    }
  };

  refreshBtn.addEventListener('click', render);
  clearBtn.addEventListener('click', () => {
    saveAlwaysAllow(new Set());
    render();
  });
  if (autoToggle) {
    const stored = localStorage.getItem('starkygui.autoApprove') === 'true';
    approvalState.autoApprove = stored;
    autoToggle.checked = stored;
    autoToggle.addEventListener('change', () => {
      approvalState.autoApprove = autoToggle.checked;
      localStorage.setItem('starkygui.autoApprove', approvalState.autoApprove ? 'true' : 'false');
    });
  }
  render();
}

function setupStarkyPanel(root) {
  const status = root.querySelector('#starkyStatus');
  const list = root.querySelector('#starkyRuns');
  const refreshBtn = root.querySelector('#starkyRefresh');
  const displaySpan = root.querySelector('#displaySpan');
  const displayScreen = root.querySelector('#displayScreen');
  const displayDetect = root.querySelector('#displayDetect');
  const displayApply = root.querySelector('#displayApply');
  const displayStatus = root.querySelector('#displayStatus');
  const startFullscreen = root.querySelector('#startFullscreen');
  const clearCacheOnLaunch = root.querySelector('#clearCacheOnLaunch');
  const startupSave = root.querySelector('#startupSave');
  const startupStatus = root.querySelector('#startupStatus');
  const guiBuildLabel = root.querySelector('#guiBuildLabel');


  const render = async () => {
    list.innerHTML = '';
    if (!state.bridge.url || !state.bridge.token) {
      status.textContent = 'Bridge not configured.';
      return;
    }
    try {
      const res = await fetch(`${state.bridge.url}/v1/runs`, {
        headers: { Authorization: `Bearer ${state.bridge.token}` }
      });
    if (!res.ok) {
      status.textContent = `Bridge error: ${res.status} (${res.url})`;
      return;
    }
      const obj = await res.json();
      const runs = obj.runs || [];
      if (!runs.length) {
        status.textContent = 'No runs yet.';
        return;
      }
      status.textContent = 'Active runs and UI targets:';
      for (const run of runs) {
        const row = document.createElement('div');
        row.className = 'list-item';
        const label = document.createElement('div');
        const target = run.ui_target || 'host';
        const panel = run.ui_panel || 'auto';
        label.textContent = `${run.run_id} — ${run.status || 'unknown'} — target: ${target} (${panel})`;
        row.appendChild(label);
        list.appendChild(row);
      }
    } catch (err) {
      status.textContent = `Error: ${err && err.message ? err.message : err}`;
    }
  };

  refreshBtn.addEventListener('click', render);
  render();

  const loadStartupSettings = async () => {
    if (!(state.host && state.host.get_gui_settings)) return;
    try {
      const raw = await hostCall('get_gui_settings');
      const cfg = typeof raw === 'string' ? JSON.parse(raw || '{}') : raw || {};
      if (startFullscreen) startFullscreen.checked = !!cfg.start_fullscreen;
      if (clearCacheOnLaunch) clearCacheOnLaunch.checked = !!cfg.clear_cache_on_launch;
    } catch {}
  };

  if (startupSave) {
    startupSave.addEventListener('click', async () => {
      const fs = !!startFullscreen?.checked;
      const cc = !!clearCacheOnLaunch?.checked;
      const ok = await hostCall('set_gui_settings', fs, cc);
      if (startupStatus) startupStatus.textContent = ok ? 'Startup options saved.' : 'Startup save failed.';
    });
  }
  loadStartupSettings();
  if (guiBuildLabel) guiBuildLabel.textContent = `GUI build: ${GUI_BUILD_ID}`;

  // Display controls
  const renderDisplays = (screens) => {
    if (!displayScreen) return;
    displayScreen.innerHTML = '';
    const list = Array.isArray(screens) ? screens : [];
    const makeOpt = (val, label) => {
      const o = document.createElement('option');
      o.value = val;
      o.textContent = label;
      return o;
    };
    displayScreen.appendChild(makeOpt('primary', 'Primary screen'));
    list.forEach((scr, idx) => {
      const name = scr?.name || `Display ${idx + 1}`;
      displayScreen.appendChild(makeOpt(String(idx), `${name} (${scr?.geometry?.w || '?'}x${scr?.geometry?.h || '?'})`));
    });
    const desired = state.settings.displayScreen || 'primary';
    displayScreen.value = desired;
  };

  if (displaySpan) {
    displaySpan.checked = state.settings.displayMode === 'span';
    displaySpan.disabled = false;
    displaySpan.title = 'Span all monitors';
  }
  if (displayDetect) {
    displayDetect.disabled = false;
    displayDetect.addEventListener('click', async () => {
      const screens = await refreshDisplayInfo();
      renderDisplays(screens);
      if (displayStatus) displayStatus.textContent = screens.length
        ? `Detected ${screens.length} display(s).`
        : 'No displays detected.';
    });
  }
  if (displayApply) {
    displayApply.disabled = false;
    displayApply.addEventListener('click', async () => {
      const mode = displaySpan?.checked ? 'span' : 'single';
      const screen = displayScreen?.value || 'primary';
      state.settings.displayMode = mode;
      state.settings.displayScreen = screen;
      saveSetting('starky.display.mode', mode);
      saveSetting('starky.display.screen', screen);
      await setDisplayMode(mode, screen);
      await refreshDisplayInfo();
      computeNativeZones();
      autoArrange(state.layout);
      if (displayStatus) displayStatus.textContent = mode === 'span'
        ? 'Display: spanning all monitors.'
        : `Display: using ${screen === 'primary' ? 'primary screen' : `screen ${screen}`}.`;
    });
  }
  refreshDisplayInfo().then((screens) => {
    renderDisplays(screens);
    if (displayStatus) {
      displayStatus.textContent = (state.settings.displayMode === 'span')
        ? 'Display: spanning all monitors.'
        : 'Display: single monitor.';
    }
    const mode = state.settings.displayMode === 'span' ? 'span' : 'single';
    const screen = state.settings.displayScreen || 'primary';
    setDisplayMode(mode, screen).catch(() => {});
  }).catch(() => {});
}

async function fetchJsonl(url) {
  try {
    const res = await fetch(url, { cache: 'no-store' });
    if (!res.ok) return [];
    const text = await res.text();
    const lines = text.split(/\r?\n/).filter((l) => l.trim());
    const items = [];
    for (const line of lines) {
      try {
        items.push(JSON.parse(line));
      } catch {}
    }
    return items;
  } catch {
    return [];
  }
}

function normalizeAuditEntry(entry, source) {
  const ts = entry.ts || entry.timestamp || entry.time || entry.created_at || '';
  const runId = entry.run_id || entry.runId || '';
  const action = entry.action || entry.stage || entry.type || source || 'event';
  const message = entry.message || entry.cmd_str || entry.cmd || entry.path || '';
  return {
    ts,
    runId,
    action,
    message,
    source,
    raw: entry,
  };
}

function setupAuditPanel(root) {
  const list = root.querySelector('#auditList');
  const status = root.querySelector('#auditStatus');
  const refreshBtn = root.querySelector('#auditRefresh');
  const filterInput = root.querySelector('#auditFilter');
  const copyBtn = root.querySelector('#auditCopy');

  const render = async () => {
    if (list) list.innerHTML = '';
    if (status) status.textContent = 'Loading audit logs…';
    const [appAudit, runEvents] = await Promise.all([
      fetchJsonl('/starkyapps/runtime/starky_audit.jsonl'),
      fetchJsonl('/starkyapps/runtime/starky_run_events.jsonl'),
    ]);
    const entries = [
      ...appAudit.map((e) => normalizeAuditEntry(e, 'app')),
      ...runEvents.map((e) => normalizeAuditEntry(e, 'run')),
    ];
    const query = (filterInput?.value || '').trim().toLowerCase();
    const filtered = query
      ? entries.filter((e) => {
          const hay = `${e.ts} ${e.runId} ${e.action} ${e.message} ${JSON.stringify(e.raw)}`.toLowerCase();
          return hay.includes(query);
        })
      : entries;
    filtered.sort((a, b) => String(b.ts).localeCompare(String(a.ts)));
    const display = filtered.slice(0, 200);
    if (status) {
      status.textContent = `Showing ${display.length} of ${filtered.length} entries`;
    }
    if (!list) return;
    if (!display.length) {
      const empty = document.createElement('div');
      empty.className = 'muted';
      empty.textContent = 'No audit entries yet.';
      list.appendChild(empty);
      return;
    }
    for (const entry of display) {
      const row = document.createElement('div');
      row.className = 'list-item';
      const run = entry.runId ? `run:${entry.runId}` : 'run:-';
      row.textContent = `${entry.ts || '—'} | ${run} | ${entry.action} | ${entry.message || ''}`.trim();
      list.appendChild(row);
    }
  };

  if (refreshBtn) refreshBtn.addEventListener('click', render);
  if (filterInput) filterInput.addEventListener('input', () => render());
  if (copyBtn) {
    copyBtn.addEventListener('click', async () => {
      const items = Array.from(list?.querySelectorAll?.('.list-item') || []).map((el) => el.textContent || '');
      try {
        await navigator.clipboard.writeText(items.join('\n'));
        if (window.Starky?.notify) window.Starky.notify('Audit copied');
      } catch {
        if (window.Starky?.notify) window.Starky.notify('Copy failed');
      }
    });
  }
  render();
}

function setupHummingbirdPanel(root) {
  const status = root.querySelector('#hbStatus');
  const list = root.querySelector('#hbSettings');
  const refreshBtn = root.querySelector('#hbRefresh');
  const runViewToggle = root.querySelector('#runViewToggle');
  const screensaverEnabled = root.querySelector('#screensaverEnabled');
  const screensaverMinutes = root.querySelector('#screensaverMinutes');
  const screensaverStatus = root.querySelector('#screensaverStatus');
  const trainerToggle = root.querySelector('#sparrowTrainerToggle');
  const trainerStatus = root.querySelector('#sparrowTrainerStatus');
  const trainerReview = root.querySelector('#sparrowTrainerReview');
  const trainerPrompt = root.querySelector('#sparrowTrainerPrompt');
  const trainerActions = root.querySelector('#sparrowTrainerActions');
  const trainerDecision = root.querySelector('#sparrowTrainerDecision');
  const trainerFix = root.querySelector('#sparrowTrainerFix');
  const trainerCommands = root.querySelector('#sparrowTrainerCommands');
  const trainerYes = root.querySelector('#sparrowTrainerYes');
  const trainerNo = root.querySelector('#sparrowTrainerNo');
  const trainerSave = root.querySelector('#sparrowTrainerSave');

  const render = async () => {
    list.innerHTML = '';
    if (!state.bridge.url || !state.bridge.token) {
      status.textContent = 'Bridge not configured.';
      return;
    }
    try {
      const res = await fetch(`${state.bridge.url}/v1/status`, {
        headers: { Authorization: `Bearer ${state.bridge.token}` }
      });
    if (!res.ok) {
      status.textContent = `Bridge error: ${res.status} (${res.url})`;
      return;
    }
      const obj = await res.json();
      status.textContent = 'Sparrow settings (live config):';
      const items = [
        `default: ${obj.behavior?.hummingbird_default ? 'on' : 'off'}`,
        `auto-run: ${obj.behavior?.hummingbird_auto_run ? 'on' : 'off'}`,
        `background: ${obj.behavior?.hummingbird_background ? 'on' : 'off'}`,
        `verbose: ${obj.behavior?.hummingbird_verbose ? 'on' : 'off'}`,
        `progress dots: ${obj.behavior?.hummingbird_progress_dots ? 'on' : 'off'}`,
        `dots delay: ${obj.behavior?.hummingbird_dots_delay ?? '—'}s`,
        `auto-approve: ${obj.behavior?.hummingbird_auto_approve ? 'on' : 'off'}`,
        `starky internet: ${obj.behavior?.starky_internet_policy ?? 'prompt'}`,
        `appgen target: ${obj.behavior?.starky_appgen_target ?? 'panel'}`,
        `ui control allowed: ${obj.security?.allow_ui_control ? 'on' : 'off'}`,
        `auto-arm ui: ${obj.security?.auto_arm_ui_control ? 'on' : 'off'}`,
      ];
      for (const entry of items) {
        const row = document.createElement('div');
        row.className = 'list-item';
        row.textContent = entry;
        list.appendChild(row);
      }
    } catch (err) {
      status.textContent = `Error: ${err && err.message ? err.message : err}`;
    }
  };

  refreshBtn.addEventListener('click', render);
  render();

  if (runViewToggle) {
    state.runViewToggle = runViewToggle;
    runViewToggle.textContent = `Run view: ${state.runViewAutoOpen ? 'auto' : 'manual'}`;
    runViewToggle.addEventListener('click', () => {
      setRunViewAutoOpen(!state.runViewAutoOpen);
    });
  }

  if (screensaverEnabled && screensaverMinutes && screensaverStatus) {
    screensaverEnabled.checked = !!state.settings.screensaverEnabled;
    screensaverMinutes.value = String(Math.max(1, Number(state.settings.screensaverIdleMin || 5)));
    screensaverEnabled.setAttribute('data-starky-help', 'Enable or disable the idle screensaver');
    screensaverMinutes.setAttribute('data-starky-help', 'Minutes of inactivity before the screensaver activates');
    const updateScreensaverStatus = () => {
      const mins = Math.max(1, Number(screensaverMinutes.value || state.settings.screensaverIdleMin || 5));
      screensaverStatus.textContent = screensaverEnabled.checked ? `Idle: ${mins} min` : 'Disabled';
    };
    updateScreensaverStatus();
    screensaverEnabled.addEventListener('change', () => {
      state.settings.screensaverEnabled = screensaverEnabled.checked;
      saveSetting('starky.screensaver.enabled', state.settings.screensaverEnabled);
      updateScreensaverStatus();
      recordScreensaverActivity();
    });
    screensaverMinutes.addEventListener('change', () => {
      const val = Math.max(1, Number(screensaverMinutes.value || 5));
      state.settings.screensaverIdleMin = Number.isFinite(val) ? val : 5;
      saveSetting('starky.screensaver.idleMin', state.settings.screensaverIdleMin);
      updateScreensaverStatus();
      recordScreensaverActivity();
    });
  }

  if (trainerToggle && trainerStatus && trainerReview && trainerPrompt && trainerActions && trainerDecision && trainerFix && trainerCommands && trainerYes && trainerNo && trainerSave) {
    state.sparrowTrainerUi = {
      toggleBtn: trainerToggle,
      status: trainerStatus,
      review: trainerReview,
      promptEl: trainerPrompt,
      actionsList: trainerActions,
      decisionRow: trainerDecision,
      fixRow: trainerFix,
      commandsInput: trainerCommands,
    };
    trainerToggle.addEventListener('click', () => {
      setSparrowTrainerEnabled(!state.sparrowTrainer.enabled);
    });
    trainerYes.addEventListener('click', () => {
      const pending = state.sparrowTrainer.pending;
      if (!pending) return;
      trainSparrowRule(pending.prompt, pending.actions || []);
      setSparrowTrainerPending(null);
      trainerFix.classList.add('hidden');
    });
    trainerNo.addEventListener('click', () => {
      trainerFix.classList.remove('hidden');
      trainerCommands.focus();
    });
    trainerSave.addEventListener('click', () => {
      const pending = state.sparrowTrainer.pending;
      if (!pending) return;
      const raw = (trainerCommands.value || '').trim();
      if (!raw) return;
      const actions = raw.split(/\s*(?:;|&&)\s*/).filter(Boolean);
      trainSparrowRule(pending.prompt, actions);
      setSparrowTrainerPending(null);
      trainerFix.classList.add('hidden');
    });
    renderSparrowTrainerUI();
  }
}

function refreshAppsLists() {
  if (typeof state.appsRender === 'function') {
    state.appsRender();
  }
  if (appsMenu && !appsMenu.classList.contains('hidden')) {
    renderAppsMenu();
  }
}

function showAppsContextMenu(x, y, entries) {
  if (!appsContextMenu) return;
  appsContextMenu.innerHTML = '';
  for (const entry of entries) {
    const btn = document.createElement('button');
    btn.textContent = entry.label;
    btn.addEventListener('click', () => {
      if (typeof entry.action === 'function') entry.action();
      appsContextMenu.classList.add('hidden');
    });
    appsContextMenu.appendChild(btn);
  }
  appsContextMenu.classList.remove('hidden');
  const maxX = window.innerWidth - 220;
  const maxY = window.innerHeight - 140;
  appsContextMenu.style.left = `${Math.max(8, Math.min(x, maxX))}px`;
  appsContextMenu.style.top = `${Math.max(8, Math.min(y, maxY))}px`;
}

function renderAppsList(listEl, statusEl, queryRaw) {
  if (!listEl || !statusEl) return;
  listEl.innerHTML = '';
  const closeMenu = () => {
    if (appsMenu && listEl === appsMenuList) {
      appsMenu.classList.add('hidden');
    }
  };
  const query = (queryRaw || '').trim().toLowerCase();
  const builtin = BUILTIN_APPS.filter((app) => !query || app.name.toLowerCase().includes(query));
  const filtered = state.starkyApps.filter((app) => !query || app.name.toLowerCase().includes(query));
  if (!builtin.length && !filtered.length) {
    statusEl.textContent = 'No apps yet.';
    return;
  }
  statusEl.textContent = builtin.length && filtered.length
    ? 'Built-in and generated apps:'
    : builtin.length
    ? 'Built-in apps:'
    : 'Generated apps ready for embedding:';
  if (builtin.length) {
    for (const app of builtin) {
      const row = document.createElement('div');
      row.className = 'list-item';
      const label = document.createElement('div');
      label.textContent = `${app.name} — built-in`;
      row.appendChild(label);
      row.addEventListener('click', () => {
        openBuiltinApp(app);
        closeMenu();
      });
      row.addEventListener('contextmenu', (e) => {
        e.preventDefault();
        showAppsContextMenu(e.clientX, e.clientY, [
          { label: 'Open', action: () => { openBuiltinApp(app); closeMenu(); } },
        ]);
      });
      listEl.appendChild(row);
    }
  }
  if (filtered.length && builtin.length) {
    const divider = document.createElement('div');
    divider.className = 'muted';
    divider.textContent = 'Generated apps';
    listEl.appendChild(divider);
  }
  for (const app of filtered) {
    const row = document.createElement('div');
    row.className = 'list-item';
    const label = document.createElement('div');
    const lastOpen = app.last_opened ? `last opened ${new Date(app.last_opened).toLocaleString()}` : 'never opened';
    const stateLabel = app.running ? 'running' : 'idle';
    label.textContent = `${app.name} — saved app (${stateLabel}, ${lastOpen})`;
    row.appendChild(label);
    row.addEventListener('click', () => {
      openAppInStarky(app);
      closeMenu();
    });
    row.addEventListener('contextmenu', (e) => {
      e.preventDefault();
      showAppsContextMenu(e.clientX, e.clientY, [
        { label: app.last_opened ? 'Resume' : 'Open', action: () => { openAppInStarky(app); closeMenu(); } },
        {
          label: 'Delete',
          action: () => {
            const ok = window.confirm(`Delete "${app.name}" from disk? This cannot be undone.`);
            if (!ok) return;
            removeAppFromWorkbench(app, (removed) => {
              if (removed) {
                persistPanels();
                refreshAppsLists();
              }
            });
          }
        }
      ]);
    });
    listEl.appendChild(row);
  }
}

function renderAppsMenu() {
  if (!appsMenuList || !appsMenuStatus) return;
  const query = appsMenuSearch ? appsMenuSearch.value : '';
  renderAppsList(appsMenuList, appsMenuStatus, query);
}

function parseNativeApps(raw) {
  if (!raw) return [];
  try {
    const data = typeof raw === 'string' ? JSON.parse(raw) : raw;
    return Array.isArray(data) ? data : [];
  } catch {
    return [];
  }
}

async function findNativeAppCandidates(query, limit = 20) {
  const q = (query || '').trim();
  if (!q) {
    state.nativeFindQuery = '';
    state.nativeAppCandidates = [];
    return [];
  }
  state.nativeFindQuery = q;
  try {
    const raw = await hostCall('find_native_app', q, Number(limit || 20));
    const hits = parseNativeApps(raw);
    state.nativeAppCandidates = hits;
    return hits;
  } catch {
    state.nativeAppCandidates = [];
    return [];
  }
}

async function registerNativeAppEntry(cmd, argsRaw = '', name = '') {
  const command = (cmd || '').trim();
  if (!command) {
    return { id: '', error: 'Missing command' };
  }
  try {
    const raw = await hostCall('register_native_app', command, argsRaw || '', '', name || '');
    const parsed = typeof raw === 'string' ? JSON.parse(raw) : raw;
    return { id: parsed?.id || '', error: parsed?.error || '' };
  } catch {
    return { id: '', error: 'Register failed' };
  }
}

async function autoAttachNativeOnBoot() {
  if (!NATIVE_APP_EMBED_ENABLED) {
    state.nativeBootAttachDone = true;
    return;
  }
  if (state.nativeBootAttachDone || state.nativeBootAttachBusy) return;
  if (!state.workspace.restoreOnLaunch) {
    state.nativeBootAttachDone = true;
    return;
  }
  const savedNative = getSavedNativePanelStates();
  if (!savedNative.size) {
    state.nativeBootAttachDone = true;
    return;
  }
  // Provide a visible cue without triggering auto-arrange during boot attach.
  const prevRestoring = state.isRestoringPanels;
  state.isRestoringPanels = true;
  try {
    showPanel('nativeapps');
  } catch {}
  state.isRestoringPanels = prevRestoring;
  state.nativeBootAttachBusy = true;
  try {
    const attachTargets = [];
    const relaunches = [];
    for (const app of state.nativeApps || []) {
      if (!app?.id || !app.auto_attach) continue;
      const saved = savedNative.get(app.id);
      if (!saved) continue;
      const panel = ensureNativeAppPanel(app);
      applyPanelState(panel, saved.state);
      panel.style.display = '';
      attachTargets.push({ appId: app.id, panel });
      if (app.status !== 'running') {
        relaunches.push(hostCall('relaunch_native_app', app.id));
      }
    }
    if (relaunches.length) {
      await Promise.allSettled(relaunches);
      await refreshNativeApps();
    }
    for (const target of attachTargets) {
      const refreshed = (state.nativeApps || []).find((a) => a.id === target.appId);
      if (!refreshed) continue;
      attemptAttachNative(refreshed, target.panel, refreshed.last_window_id, { tries: 18, delay: 500 });
    }
  } finally {
    state.nativeBootAttachBusy = false;
    state.nativeBootAttachDone = true;
  }
}

async function refreshNativeApps() {
  const raw = await hostCall('list_native_apps');
  state.nativeApps = parseNativeApps(raw);
  if (NATIVE_APP_EMBED_ENABLED) {
    // Ensure auto_attach defaults to true for all apps
    for (const app of state.nativeApps) {
      if (typeof app.auto_attach === 'undefined') app.auto_attach = true;
    }
  }
  const hostErr = await hostCall('get_native_host_error');
  if (hostErr && state.nativeApps.length === 0) {
    state.nativeAppsError = String(hostErr || '');
  } else {
    state.nativeAppsError = '';
  }
  for (const app of state.nativeApps) {
    let panel = state.panels.get(`native_${app.id}`);
    if (!NATIVE_APP_EMBED_ENABLED && panel) {
      panel.dataset.nativeAttached = 'false';
    }
    // Create a panel for running apps only in embed mode.
    if (NATIVE_APP_EMBED_ENABLED && !panel && app.status === 'running' && app.auto_attach) {
      panel = ensureNativeAppPanel(app);
      if (panel) panel.style.display = '';
    }
    if (panel) {
      updateNativePanelHeader(panel, app);
    }
  }
  if (NATIVE_APP_EMBED_ENABLED && !state.nativeBootAttachDone && !state.nativeBootAttachBusy) {
    setTimeout(() => { autoAttachNativeOnBoot().catch(() => {}); }, 60);
  }
  try {
    if (!localStorage.getItem('starky.native.seeded.vscode')) {
      const hasVS = (state.nativeApps || []).some((a) => /visual\s+studio\s+code|vs\s*code|\bcode\b/i.test(String(a?.name || '')));
      if (!hasVS) {
        const hits = await findNativeAppCandidates('Visual Studio Code', 6);
        const best = pickBestNativeCandidate('Visual Studio Code', hits) || hits[0];
        if (best?.path) {
          await registerNativeAppEntry(best.path, '', 'VS Code');
        }
      }
      localStorage.setItem('starky.native.seeded.vscode', 'true');
    }
  } catch {}
  return state.nativeApps;
}

async function listNativeWindows(appId) {
  const raw = await hostCall('list_native_windows', appId);
  return parseNativeApps(raw);
}

async function waitNativeWindows(appId, timeoutMs = 8000) {
  const ms = Math.max(0, Number(timeoutMs || 0));
  if (!ms || !(state.host && state.host.wait_native_windows)) {
    return [];
  }
  const raw = await hostCall('wait_native_windows', appId, Math.round(ms));
  return parseNativeApps(raw);
}

function populateNativeWindowSelect(panel, windows, selectedId) {
  const select = panel?.querySelector?.('#nativeWindowSelect');
  if (!select) return;
  select.innerHTML = '';
  if (!windows.length) {
    const opt = document.createElement('option');
    opt.value = '';
    opt.textContent = 'No windows';
    select.appendChild(opt);
    return;
  }
  for (const win of windows) {
    const opt = document.createElement('option');
    opt.value = win.id;
    const cls = win.class ? ` [${win.class}]` : '';
    opt.textContent = (win.title || win.id) + cls;
    select.appendChild(opt);
  }
  if (selectedId) {
    select.value = selectedId;
  }
}

function nativeWindowArea(win) {
  const w = Number(win?.width || 0);
  const h = Number(win?.height || 0);
  if (!Number.isFinite(w) || !Number.isFinite(h)) return 0;
  return Math.max(0, Math.round(w)) * Math.max(0, Math.round(h));
}

function listAttachableNativeWindows(windows, app, maxItems = NATIVE_ATTACH_MAX_WINDOWS) {
  const list = Array.isArray(windows) ? windows : [];
  const appName = String(app?.name || '').trim().toLowerCase();
  const dedup = new Map();
  for (const item of list) {
    if (!item || !item.id) continue;
    const id = String(item.id || '').trim();
    if (!id) continue;
    const cls = String(item.class || '').trim();
    const clsLow = cls.toLowerCase();
    const title = String(item.title || '').trim();
    const titleLow = title.toLowerCase();
    const width = Number(item.width || 0);
    const height = Number(item.height || 0);
    const area = nativeWindowArea({ width, height });
    if (/(tooltip|tooltips_class32|ime|workerw|shell_traywnd|progman|dwm|cef-?osr)/i.test(clsLow)) {
      continue;
    }
    const classFav = /(xlmain|opusapp|pptframe|chrome_widgetwin|applicationframewindow)/i.test(clsLow);
    const titleFav = appName ? titleLow.includes(appName) : false;
    const largeEnough = area >= 60000 || (width >= 320 && height >= 180);
    const unknownGeometry = area === 0 && width <= 0 && height <= 0;
    const likelyRealTitle = titleLow && titleLow !== 'window';
    if (!classFav && !titleFav && !largeEnough && !(unknownGeometry && likelyRealTitle)) continue;
    const candidate = {
      ...item,
      id,
      class: cls,
      title: title || 'Window',
      width: Number.isFinite(width) ? width : 0,
      height: Number.isFinite(height) ? height : 0,
      _area: area,
      _classFav: classFav ? 1 : 0,
      _titleFav: titleFav ? 1 : 0,
    };
    const prev = dedup.get(id);
    if (!prev || candidate._area > prev._area) {
      dedup.set(id, candidate);
    }
  }
  const ranked = [...dedup.values()];
  ranked.sort((a, b) => {
    if (a._classFav !== b._classFav) return b._classFav - a._classFav;
    if (a._titleFav !== b._titleFav) return b._titleFav - a._titleFav;
    return b._area - a._area;
  });
  const cap = Math.max(1, Math.min(12, Number(maxItems || NATIVE_ATTACH_MAX_WINDOWS)));
  return ranked.slice(0, cap).map(({ _area, _classFav, _titleFav, ...rest }) => rest);
}

function supportsNativeAutoMulti(app) {
  const name = String(app?.name || '').trim();
  if (!name) return false;
  return NATIVE_MULTI_AUTO_APP_RE.test(name);
}

function detachExtraNativeAttachPanels(appId) {
  if (!appId) return false;
  let changed = false;
  for (const [key, panel] of state.panels.entries()) {
    if (!panel || panel.dataset?.nativeAppId !== appId) continue;
    if (!String(key || '').startsWith('native_attach_')) continue;
    const attachId = panel.dataset.nativeAttachId || '';
    if (attachId && state.host?.detach_native_window_multi) {
      hostCall('detach_native_window_multi', attachId);
      delete state.nativeAttachWindows[attachId];
      nativePanelVisibility.delete(attachId);
    }
    panel.remove();
    state.panels.delete(key);
    try { state.nativeRects.delete(key); } catch {}
    changed = true;
  }
  return changed;
}

function pickBestNativeWindow(windows, app) {
  const list = listAttachableNativeWindows(windows, app, 12);
  if (!list.length) return null;
  // Prefer well-known main frame classes
  const classPrefs = [/XLMAIN/i, /OpusApp/i, /PPTFrame/i, /ApplicationFrameWindow/i, /Chrome_WidgetWin/i];
  for (const re of classPrefs) {
    const hit = list.find((w) => w && typeof w.class === 'string' && re.test(w.class));
    if (hit) return hit;
  }
  // Prefer window title that includes the app name
  const name = (app?.name || '').trim().toLowerCase();
  if (name) {
    const hit = list.find((w) => String(w?.title || '').toLowerCase().includes(name));
    if (hit) return hit;
  }
  // Otherwise pick the largest window by area
  let best = list[0];
  let bestArea = (best.width || 0) * (best.height || 0);
  for (const w of list) {
    const area = (w.width || 0) * (w.height || 0);
    if (area > bestArea) { best = w; bestArea = area; }
  }
  return best || null;
}

function updateNativePanelHeader(panel, app) {
  if (!panel || !app) return;
  const title = panel.querySelector('.panel-title');
  if (title) title.textContent = `Native — ${app.name || 'App'}`;
  const status = panel.querySelector('#nativeAppStatus');
  if (status) {
    const err = app.last_error ? ` • ${app.last_error}` : '';
    status.textContent = `${app.status || 'unknown'}${err}`;
  }
  updateNativeModeBadge(panel, app);
}

function updateNativeModeBadge(panel, app) {
  if (!panel) return;
  const mode = panel.querySelector('#nativeAppMode');
  const desc = panel.querySelector('#nativeAppModeDesc');
  if (!NATIVE_APP_EMBED_ENABLED) {
    panel.classList.remove('native-managed');
    if (mode) mode.textContent = 'Mode: External (Stable)';
    if (desc) desc.textContent = 'Runs as a regular desktop window. Use this panel to launch, focus, and close.';
    return;
  }
  const attached = panel.dataset.nativeAttached === 'true';
  if (attached) {
    panel.classList.add('native-managed');
    if (mode) mode.textContent = 'Attach Mode: Native (Managed)';
    if (desc) desc.textContent = 'Embedded window; dialogs attach when possible.';
  } else {
    panel.classList.remove('native-managed');
    if (mode) mode.textContent = 'Attach Mode: External';
    if (desc) desc.textContent = 'Window is outside Starky until attached.';
  }
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function attemptAttachNative(app, panel, windowId, opts = {}) {
  if (!NATIVE_APP_EMBED_ENABLED) {
    const status = panel?.querySelector?.('#nativeAppStatus');
    if (status) status.textContent = 'Embedding is disabled for stability.';
    return false;
  }
  if (!app || !panel) return false;
  if (panel.dataset.nativeAttachPending === 'true') return false;
  panel.dataset.nativeAttachPending = 'true';
  const status = panel.querySelector('#nativeAppStatus');
  const tries = Number(opts.tries || 16);
  const delay = Number(opts.delay || 500);
  let lastWindows = [];
  let attached = false;
  try {
    if (status) status.textContent = 'Waiting for window...';
    if (state.host?.wait_native_windows) {
      const waitMs = Math.min(14000, Math.max(3500, tries * delay));
      try {
        const waited = await waitNativeWindows(app.id, waitMs);
        if (waited.length) lastWindows = listAttachableNativeWindows(waited, app, 12);
      } catch {}
    }
    for (let i = 0; i < tries; i += 1) {
      if (status) status.textContent = `Waiting for window... (${i + 1}/${tries})`;
      const rawWindows = lastWindows.length ? lastWindows : await listNativeWindows(app.id);
      const windows = listAttachableNativeWindows(rawWindows, app, 12);
      lastWindows = windows;
      if (windows.length) {
        const best = pickBestNativeWindow(windows, app);
        const target = windowId
          || (app.last_window_id && windows.find((w) => w.id === app.last_window_id)?.id)
          || (best && best.id)
          || windows[0].id;
        const attachId = panel.dataset.nativeAttachId || '';
        let ok = false;
        try {
          ok = (attachId && state.host?.attach_native_window_multi)
            ? await hostCall('attach_native_window_multi', app.id, target, attachId)
            : await hostCall('attach_native_window', app.id, target);
        } catch {
          ok = false;
        }
        if (ok) {
          panel.dataset.nativeAttached = 'true';
          panel.dataset.nativeWindowId = target;
          if (attachId) state.nativeAttachWindows[attachId] = target;
          app.last_window_id = target;
          if (status) status.textContent = `Attached: ${windows.find((w) => w.id === target)?.title || 'Window'}`;
          syncNativePanelRect(app.id, panel);
          if (attachId) {
            scheduleNativePanelSyncByPanel(panel);
          } else {
            scheduleNativePanelSync(app.id);
          }
          if (attachId && state.host?.focus_native_multi) {
            setTimeout(() => { hostCall('focus_native_multi', attachId); }, 60);
          } else {
            setTimeout(() => { hostCall('focus_native_app', app.id); }, 60);
          }
          attached = true;
          break;
        }
        // Force a refresh on the next loop if the attach failed.
        lastWindows = [];
      }
      await sleep(delay);
    }
    if (!attached && status) status.textContent = 'Attach failed (window not found or not embeddable).';
  } catch {
    if (status) status.textContent = 'Attach failed.';
  } finally {
    panel.dataset.nativeAttachPending = 'false';
    updateNativeModeBadge(panel, app);
  }
  return attached;
}

async function attachNativeWindow(app, panel, windowId) {
  if (!app || !app.id) return false;
  const windows = listAttachableNativeWindows(await listNativeWindows(app.id), app, 12);
  if (!windows.length) {
    if (panel) {
      const status = panel.querySelector('#nativeAppStatus');
      if (status) status.textContent = 'No attachable window found yet. Try again once the app opens.';
    }
    return false;
  }
  let targetId = windowId;
  if (!targetId) {
    const preferred = windows.find((w) => app.last_window_id && w.id === app.last_window_id);
    const best = pickBestNativeWindow(windows, app);
    targetId = preferred ? preferred.id : (best && best.id) || windows[0].id;
  }
  const win = windows.find((w) => w.id === targetId) || windows[0];
  const attachId = panel?.dataset?.nativeAttachId || '';
  const ok = (attachId && state.host?.attach_native_window_multi)
    ? await hostCall('attach_native_window_multi', app.id, win.id, attachId)
    : await hostCall('attach_native_window', app.id, win.id);
  if (panel) {
    const status = panel.querySelector('#nativeAppStatus');
    if (status) status.textContent = ok ? `Attached: ${win.title}` : 'Attach failed';
    panel.dataset.nativeAttached = ok ? 'true' : 'false';
    if (ok) panel.dataset.nativeWindowId = win.id;
    if (ok && attachId) {
      state.nativeAttachWindows[attachId] = win.id;
    }
    updateNativeModeBadge(panel, app);
  }
  if (ok && app) {
    app.last_window_id = win.id;
    if (attachId && state.host?.focus_native_multi) {
      setTimeout(() => { hostCall('focus_native_multi', attachId); }, 60);
    } else {
      setTimeout(() => { hostCall('focus_native_app', app.id); }, 60);
    }
  }
  if (attachId) {
    scheduleNativePanelSyncByPanel(panel);
  } else {
    scheduleNativePanelSync(app.id);
  }
  return !!ok;
}

function createNativeAppPanel(app, options = {}) {
  const content = document.getElementById('nativeAppPanelTemplate').content.firstElementChild.cloneNode(true);
  const openBtn = content.querySelector('#nativePanelOpen');
  const refreshBtn = content.querySelector('#nativeStatusRefresh');
  const focusBtn = content.querySelector('#nativeFocus');
  const closeBtn = content.querySelector('#nativeClose');
  const status = content.querySelector('#nativeAppStatus');
  const hostArea = content.querySelector('.native-host');
  const controls = content.querySelector('.controls');
  if (controls) {
    controls.setAttribute('data-starky-help-section', 'Native app controls');
    addPanelHelpButton(controls, {
      root: content,
      hint: 'Open Help for this native app panel',
      question: `Help me launch and embed the native app in Starky: ${app.name || 'App'}.`,
    });
  }
  openBtn?.setAttribute('data-starky-help', 'Launch the app if stopped, then embed it in this panel');
  refreshBtn?.setAttribute('data-starky-help', 'Refresh native app status');
  focusBtn?.setAttribute('data-starky-help', 'Bring the native app to the foreground');
  closeBtn?.setAttribute('data-starky-help', 'Close the native app');
  const panelKey = String(options.panelKey || `native_${app.id}`);
  const panelTitle = options.title || `Native — ${app.name || 'App'}`;
  const panel = createPanel(panelTitle, content);
  panel.dataset.panelKey = panelKey;
  panel.dataset.nativeAppId = app.id;
  panel.dataset.nativeAttached = 'false';
  panel.dataset.nativePanelCreatedAt = String(Date.now());
  if (options.attachId) panel.dataset.nativeAttachId = String(options.attachId);
  panel.classList.add('panel-native');
  panel.style.left = '96px';
  panel.style.top = '96px';
  panel.style.width = '900px';
  panel.style.height = '620px';
  canvas.appendChild(panel);
  state.panels.set(panelKey, panel);

  const setStatusText = (text) => {
    if (status) status.textContent = text;
  };
  const getLiveApp = () => (state.nativeApps || []).find((a) => a.id === app.id) || app;
  const refreshHeader = () => {
    const live = getLiveApp();
    updateNativePanelHeader(panel, live);
    return live;
  };
  const parseRelaunchResult = (raw) => {
    let ok = false;
    let err = '';
    try {
      const parsed = typeof raw === 'string' ? JSON.parse(raw) : raw;
      ok = Boolean(parsed?.ok);
      err = String(parsed?.error || '');
    } catch {
      ok = false;
      err = 'Launch failed.';
    }
    return { ok, err };
  };
  const launchOrOpen = async () => {
    panel.style.display = '';
    let live = refreshHeader();
    if (live.status !== 'running') {
      setStatusText(`Launching ${live.name || 'app'}...`);
      const raw = await hostCall('relaunch_native_app', live.id);
      const result = parseRelaunchResult(raw);
      await refreshNativeApps();
      live = refreshHeader();
      if (!result.ok) {
        setStatusText(result.err || 'Launch failed.');
        return false;
      }
    }
    const attached = await attemptAttachNative(live, panel, live.last_window_id, { tries: 14, delay: 350 });
    if (!attached) {
      setStatusText('Could not embed. Try Refresh status, then Open/Launch + Embed again.');
      return false;
    }
    const focused = await hostCall('focus_native_app', live.id);
    setStatusText(focused ? 'Embedded and focused.' : 'Embedded.');
    return attached;
  };

  if (openBtn) openBtn.addEventListener('click', () => {
    launchOrOpen();
  });
  if (focusBtn) focusBtn.addEventListener('click', async () => {
    setStatusText('Focusing...');
    const live = refreshHeader();
    const attachId = panel.dataset.nativeAttachId || '';
    const ok = (attachId && state.host?.focus_native_multi)
      ? await hostCall('focus_native_multi', attachId)
      : await hostCall('focus_native_app', live.id);
    setStatusText(ok ? 'Focused.' : 'Focus failed.');
  });
  if (closeBtn) closeBtn.addEventListener('click', async () => {
    const live = refreshHeader();
    setStatusText(`Closing ${live.name || 'app'}...`);
    const ok = await hostCall('close_native_app', live.id);
    await refreshNativeApps();
    refreshHeader();
    panel.dataset.nativeAttached = 'false';
    panel.dataset.nativeWindowId = '';
    const attachId = panel.dataset.nativeAttachId || '';
    if (attachId && state.host?.hide_native_panel_multi) {
      state.host.hide_native_panel_multi(attachId);
      delete state.nativeAttachWindows[attachId];
      nativePanelVisibility.delete(attachId);
    } else if (state.host?.hide_native_panel) {
      state.host.hide_native_panel(live.id);
      nativePanelVisibility.delete(live.id);
    }
    setStatusText(ok ? 'Closed.' : 'Close failed.');
  });
  if (refreshBtn) refreshBtn.addEventListener('click', async () => {
    await refreshNativeApps();
    const live = refreshHeader();
    const err = live.last_error ? ` (${live.last_error})` : '';
    setStatusText(`${live.status || 'unknown'}${err}`);
    if (live.status === 'running' && panel.dataset.nativeAttached !== 'true') {
      await attemptAttachNative(live, panel, live.last_window_id, { tries: 6, delay: 250 });
    }
  });
  if (!state.isRestoringPanels) {
    // Keep native panel launches stable; only rearrange when user asks.
    persistPanels();
    triggerWorkbenchTransition();
  }
  refreshHeader();
  setStatusText((app.status || 'unknown') === 'running' ? 'Running. Preparing embed...' : 'Ready.');
  if (hostArea) hostArea.setAttribute('data-starky-help', 'Embedded native app viewport');
  const focusHandler = () => {
    const attachId = panel.dataset.nativeAttachId || '';
    if (attachId && state.host?.focus_native_multi) {
      hostCall('focus_native_multi', attachId);
    } else {
      hostCall('focus_native_app', app.id);
    }
    if (attachId) {
      scheduleNativePanelSyncByPanel(panel);
    } else {
      scheduleNativePanelSync(app.id);
    }
  };
  panel.addEventListener('pointerdown', focusHandler, { passive: true });
  hostArea?.addEventListener('pointerdown', focusHandler, { passive: true });
  if (NATIVE_APP_EMBED_ENABLED && app.status === 'running' && !options.skipAutoEmbed) {
    setTimeout(() => {
      launchOrOpen();
    }, 50);
  }
  return panel;
}

function createNativeAttachPanel(app, attachId) {
  if (!app || !attachId) return null;
  const panelKey = `native_attach_${attachId}`;
  return createNativeAppPanel(app, {
    panelKey,
    attachId,
    title: `Native — ${app.name || 'App'} (Window)`,
    skipAutoEmbed: true,
  });
}

function ensureNativeAppPanel(app) {
  const key = `native_${app.id}`;
  if (state.panels.has(key)) return state.panels.get(key);
  return createNativeAppPanel(app);
}

function setupNativeAppsPanel(root) {
  const pathInput = root.querySelector('#nativeAppPath');
  const argsInput = root.querySelector('#nativeAppArgs');
  const nameInput = root.querySelector('#nativeAppName');
  const launchBtn = root.querySelector('#nativeAppLaunch');
  const refreshBtn = root.querySelector('#nativeAppRefresh');
  const searchInput = root.querySelector('#nativeAppSearch');
  const findBtn = root.querySelector('#nativeAppFind');
  const addOnlyBtn = root.querySelector('#nativeAppAddOnly');
  const candidatesStatus = root.querySelector('#nativeAppCandidatesStatus');
  const candidatesList = root.querySelector('#nativeAppCandidates');
  const status = root.querySelector('#nativeAppsStatus');
  const list = root.querySelector('#nativeAppsList');
  const controls = root.querySelector('.controls');
  const findControls = root.querySelector('.native-find-controls');

  if (controls) {
    controls.setAttribute('data-starky-help-section', 'Native app launcher');
    addPanelHelpButton(controls, {
      root,
      hint: 'Open Help for native apps',
      question: 'Help me launch a native app and control it from Starky.',
    });
  }
  if (findControls) {
    findControls.setAttribute('data-starky-help-section', 'Native app discovery');
    addPanelHelpButton(findControls, {
      root,
      hint: 'Open Help for native app discovery',
      question: 'Help me find installed apps like Excel or Spotify and add them to the native list.',
    });
  }
  pathInput?.setAttribute('data-starky-help', 'Full path to an executable or a command');
  argsInput?.setAttribute('data-starky-help', 'Optional arguments for the app');
  nameInput?.setAttribute('data-starky-help', 'Optional display name for the app');
  launchBtn?.setAttribute('data-starky-help', 'Launch the native app');
  refreshBtn?.setAttribute('data-starky-help', 'Refresh the native app list');
  searchInput?.setAttribute('data-starky-help', 'Search for installed apps by name');
  findBtn?.setAttribute('data-starky-help', 'Scan the computer for matching apps');
  addOnlyBtn?.setAttribute('data-starky-help', 'Add the best match to the native apps list without launching');
  candidatesList?.setAttribute('data-starky-help-section', 'Native app search results');

  const setCandidateStatus = (text) => {
    if (!candidatesStatus) return;
    const msg = String(text || '').trim();
    candidatesStatus.textContent = msg;
    candidatesStatus.classList.toggle('hidden', !msg);
  };

  const showCandidates = (show) => {
    if (!candidatesList) return;
    candidatesList.classList.toggle('hidden', !show);
  };

  const applyCandidate = (candidate) => {
    if (!candidate) return;
    const nextPath = String(candidate.path || '').trim();
    const nextName = String(candidate.name || '').trim();
    if (pathInput && nextPath) pathInput.value = nextPath;
    if (nameInput && nextName) nameInput.value = nextName;
  };

  const addCandidate = async (candidate) => {
    if (!candidate) return null;
    applyCandidate(candidate);
    setCandidateStatus(`Adding ${candidate.name || 'app'}…`);
    const displayName = (nameInput?.value || candidate.name || '').trim();
    const argsRaw = (argsInput?.value || '').trim();
    const { id, error } = await registerNativeAppEntry(candidate.path, argsRaw, displayName);
    await refresh();
    if (!id) {
      setCandidateStatus(error ? `Add failed: ${error}` : 'Add failed.');
      return null;
    }
    const app = (state.nativeApps || []).find((a) => a.id === id) || null;
    if (app) {
      setCandidateStatus(`Added ${app.name || candidate.name || 'app'}.`);
      if (status) status.textContent = `Added ${app.name || 'app'} to native apps.`;
    }
    return app;
  };

  const renderCandidates = (hits) => {
    if (!candidatesList) return;
    const items = Array.isArray(hits) ? hits : (state.nativeAppCandidates || []);
    candidatesList.innerHTML = '';
    if (!items.length) {
      showCandidates(false);
      return;
    }
    showCandidates(true);
    for (const cand of items) {
      const row = document.createElement('div');
      row.className = 'list-item';
      const label = document.createElement('div');
      const title = document.createElement('div');
      title.textContent = cand.name || 'App';
      const meta = document.createElement('div');
      meta.className = 'candidate-meta';
      meta.textContent = cand.path || '';
      label.appendChild(title);
      label.appendChild(meta);
      const actions = document.createElement('div');
      actions.className = 'list-actions';
      const useBtn = document.createElement('button');
      useBtn.textContent = 'Use';
      useBtn.addEventListener('click', () => {
        applyCandidate(cand);
        setCandidateStatus(`Filled path for ${cand.name || 'app'}.`);
      });
      const addBtn = document.createElement('button');
      addBtn.textContent = 'Add';
      addBtn.addEventListener('click', () => { addCandidate(cand); });
      row.addEventListener('dblclick', () => { addCandidate(cand); });
      actions.appendChild(useBtn);
      actions.appendChild(addBtn);
      row.appendChild(label);
      row.appendChild(actions);
      candidatesList.appendChild(row);
    }
  };

  const runDiscovery = async (query, opts = {}) => {
    const q = String(query || searchInput?.value || '').trim();
    if (!q) {
      setCandidateStatus('Type an app name like "Excel" then press Find.');
      showCandidates(false);
      return [];
    }
    if (searchInput && searchInput.value !== q) searchInput.value = q;
    setCandidateStatus(`Scanning for ${q}…`);
    const hits = await findNativeAppCandidates(q, 28);
    if (!hits.length) {
      setCandidateStatus(`No matches for ${q}. Try a different name.`);
      showCandidates(false);
      return [];
    }
    setCandidateStatus(`Found ${hits.length} match${hits.length === 1 ? '' : 'es'} for ${q}.`);
    renderCandidates(hits);
    if (opts.add) {
      const best = pickBestNativeCandidate(q, hits);
      if (best) await addCandidate(best);
    }
    return hits;
  };


  if (!root.dataset.nativeFindBound) {
    window.addEventListener('starky:native-find', (e) => {
      const detail = e?.detail || {};
      runDiscovery(detail.query || '', { add: !!detail.add });
    });
    root.dataset.nativeFindBound = 'true';
  }

  function render() {
    if (!list || !status) return;
    list.innerHTML = '';
    const items = state.nativeApps || [];
    if (!items.length) {
      status.textContent = state.nativeAppsError ? `Native host error: ${state.nativeAppsError}` : 'No native apps yet.';
      return;
    }
    status.textContent = 'Native apps:';
    for (const app of items) {
      const row = document.createElement('div');
      row.className = 'list-item';
      const label = document.createElement('div');
      const err = app.last_error ? ` — error: ${app.last_error}` : '';
      const panel = state.panels.get(`native_${app.id}`);
      const mode = NATIVE_APP_EMBED_ENABLED
        ? (panel?.dataset?.nativeAttached === 'true' ? 'managed' : 'external')
        : 'external';
      label.textContent = `${app.name || 'App'} — ${app.status || 'unknown'}${err} — ${mode}`;
      const actions = document.createElement('div');
      actions.className = 'list-actions';
      const openBtn = document.createElement('button');
      openBtn.textContent = app.status === 'running' ? 'Open' : 'Launch';
      openBtn.addEventListener('click', async () => {
        if (status) status.textContent = `${app.status === 'running' ? 'Opening' : 'Launching'} ${app.name || 'app'}...`;
        const live = (state.nativeApps || []).find((a) => a.id === app.id) || app;
        const ok = await attachNativeApp(live, live.last_window_id || '');
        if (!ok && status) status.textContent = 'Open failed.';
        render();
      });
      const focusBtn = document.createElement('button');
      focusBtn.textContent = 'Focus';
      focusBtn.addEventListener('click', async () => {
        if (status) status.textContent = `Focusing ${app.name || 'app'}…`;
        const panel = state.panels.get(`native_${app.id}`);
        const attachId = panel?.dataset?.nativeAttachId || '';
        const ok = (attachId && state.host?.focus_native_multi)
          ? await hostCall('focus_native_multi', attachId)
          : await hostCall('focus_native_app', app.id);
        if (status) status.textContent = ok ? 'Focused' : 'Focus failed';
      });
      const closeBtn = document.createElement('button');
      closeBtn.textContent = 'Close';
      closeBtn.addEventListener('click', async () => {
        if (status) status.textContent = `Closing ${app.name || 'app'}…`;
        const ok = await hostCall('close_native_app', app.id);
        if (ok) {
          for (const [key, panel] of state.panels.entries()) {
            if (panel?.dataset?.nativeAppId !== app.id) continue;
            panel.remove();
            state.panels.delete(key);
            try { state.nativeRects.delete(key); } catch {}
            try {
              const assigned = getZoneAssignments();
              delete assigned[key];
            } catch {}
          }
          for (const attachId of Object.keys(state.nativeAttachWindows || {})) {
            if (attachId.startsWith(`${app.id}:`)) delete state.nativeAttachWindows[attachId];
          }
        }
        if (status) status.textContent = ok ? 'Closed' : 'Close failed';
      });
      const deleteBtn = document.createElement('button');
      deleteBtn.textContent = 'Delete';
      deleteBtn.addEventListener('click', async () => {
        const ok = window.confirm(`Delete "${app.name || 'app'}" from the native apps list? This also stops it if running.`);
        if (!ok) return;
        await hostCall('delete_native_app', app.id);
        for (const [key, panel] of state.panels.entries()) {
          if (panel?.dataset?.nativeAppId !== app.id) continue;
          panel.remove();
          state.panels.delete(key);
          try { state.nativeRects.delete(key); } catch {}
          try {
            const assigned = getZoneAssignments();
            delete assigned[key];
          } catch {}
        }
        for (const attachId of Object.keys(state.nativeAttachWindows || {})) {
          if (attachId.startsWith(`${app.id}:`)) delete state.nativeAttachWindows[attachId];
        }
        await refresh();
      });
      actions.appendChild(openBtn);
      actions.appendChild(focusBtn);
      actions.appendChild(closeBtn);
      actions.appendChild(deleteBtn);
      row.appendChild(label);
      row.appendChild(actions);
      list.appendChild(row);
    }
  }

  async function refresh() {
    await refreshNativeApps();
    render();
  }

  if (launchBtn) {
    launchBtn.addEventListener('click', async () => {
      const cmd = (pathInput?.value || '').trim();
      if (!cmd) return;
      const argsRaw = (argsInput?.value || '').trim();
      const name = (nameInput?.value || '').trim();
      const raw = await hostCall('launch_native_app', cmd, argsRaw, '', name);
      let appId = '';
      let err = '';
      try {
        const parsed = typeof raw === 'string' ? JSON.parse(raw) : raw;
        appId = parsed?.id || '';
        err = parsed?.error || '';
      } catch {
        appId = raw || '';
      }
      await refresh();
      if (!appId) {
        if (status) status.textContent = err ? `Launch failed: ${err}` : 'Launch failed.';
        return;
      }
      if (err && status) status.textContent = `Launch warning: ${err}`;
      const app = (state.nativeApps || []).find((a) => a.id === appId);
      if (app) {
        await attachNativeApp(app, app.last_window_id || '');
        if (!err && status) status.textContent = `Launched ${app.name || 'app'}.`;
      }
    });
  }
  if (findBtn) findBtn.addEventListener('click', () => runDiscovery(searchInput?.value || '', { add: false }));
  if (addOnlyBtn) addOnlyBtn.addEventListener('click', () => runDiscovery(searchInput?.value || '', { add: true }));
  if (searchInput) {
    searchInput.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') runDiscovery(searchInput.value || '', { add: false });
    });
  }
  if (refreshBtn) refreshBtn.addEventListener('click', refresh);
  renderCandidates(state.nativeAppCandidates || []);
  refresh();
}

function setupAppsPanel(root) {
  const status = root.querySelector('#appsStatus');
  const list = root.querySelector('#appsList');
  const refreshBtn = root.querySelector('#appsRefresh');
  const searchInput = root.querySelector('#appsSearch');
  const controls = refreshBtn?.parentElement || root.querySelector('.controls');

  if (controls) {
    controls.setAttribute('data-starky-help-section', 'App library controls');
    addPanelHelpButton(controls, {
      root,
      hint: 'Open Help for the app library',
      question: 'Help me find apps, open them, and manage app panels.',
    });
  }
  refreshBtn?.setAttribute('data-starky-help', 'Refresh the app list');
  searchInput?.setAttribute('data-starky-help', 'Search saved apps');

  // Autorun toggle (UI)
  let toggleWrap = root.querySelector('#appsAutorunWrap');
  if (!toggleWrap) {
    toggleWrap = document.createElement('label');
    toggleWrap.id = 'appsAutorunWrap';
    toggleWrap.style.marginLeft = '8px';
    const cb = document.createElement('input');
    cb.type = 'checkbox';
    cb.id = 'appsAutorun';
    cb.checked = !!state.settings.autorunNewApps;
    const txt = document.createElement('span');
    txt.textContent = ' Autorun new apps';
    toggleWrap.appendChild(cb);
    toggleWrap.appendChild(txt);
    if (refreshBtn && refreshBtn.parentElement) {
      refreshBtn.parentElement.appendChild(toggleWrap);
    } else {
      root.appendChild(toggleWrap);
    }
    cb.addEventListener('change', () => {
      state.settings.autorunNewApps = cb.checked;
      saveSetting('starky.autorunNewApps', cb.checked);
    });
  }

  const render = () => {
    renderAppsList(list, status, searchInput?.value || '');
  };

  // Expose render so other events (e.g., STARKY_APP_READY) can refresh the list
  state.appsRender = () => {
    render();
    if (appsMenu && !appsMenu.classList.contains('hidden')) {
      renderAppsMenu();
    }
  };
  refreshBtn.addEventListener('click', render);
  if (searchInput) searchInput.addEventListener('input', render);
  render();
}

function setupPluginsPanel(root) {
  const status = root.querySelector('#pluginsStatus');
  const list = root.querySelector('#pluginsList');
  const refreshBtn = root.querySelector('#pluginsRefresh');
  const reloadBtn = root.querySelector('#pluginsReload');
  const controls = refreshBtn?.parentElement || root.querySelector('.controls');

  if (controls) {
    controls.setAttribute('data-starky-help-section', 'Plugin manager controls');
    addPanelHelpButton(controls, {
      root,
      hint: 'Open Help for plugins',
      question: 'Help me reload plugins, open plugin panels, and debug plugin issues.',
    });
  }
  refreshBtn?.setAttribute('data-starky-help', 'Refresh the plugin list');
  reloadBtn?.setAttribute('data-starky-help', 'Reload all plugins');

  const render = () => {
    list.innerHTML = '';
    if (!state.starkyPlugins.length) {
      status.textContent = 'No plugins loaded.';
      return;
    }
    status.textContent = 'Loaded plugins:';
    for (const plugin of state.starkyPlugins) {
      const row = document.createElement('div');
      row.className = 'list-item';
      const label = document.createElement('div');
      label.textContent = `${plugin.name || plugin.id} — ${plugin.version || '0.0.0'}`;
      const actions = document.createElement('div');
      actions.className = 'list-actions';
      const open = document.createElement('button');
      open.textContent = 'Open';
      open.addEventListener('click', () => {
        const registered = window.Starky?.plugins?.find?.((p) => p.id === plugin.id);
        if (registered && typeof registered.onLoad === 'function') {
          registered._opened = true;
          registered.onLoad();
        }
      });
      actions.appendChild(open);
      row.appendChild(label);
      row.appendChild(actions);
      list.appendChild(row);
    }
  };

  refreshBtn.addEventListener('click', render);
  reloadBtn.addEventListener('click', async () => {
    await reloadStarkyPlugins();
    render();
  });
  render();
}

function getAppByPath(path) {
  if (!path) return null;
  return state.starkyApps.find((app) => app.path === path) || null;
}

function getBuiltinById(id) {
  if (!id) return null;
  return BUILTIN_APPS.find((app) => app.id === id) || null;
}

function ensureAppPanel(app) {
  if (!app || !app.id) return null;
  const key = `app_${app.id}`;
  if (state.panels.has(key)) return state.panels.get(key);
  return createAppPanel(app);
}

function isNoopRunCmd(runCmd) {
  if (!runCmd) return true;
  const low = runCmd.trim().toLowerCase();
  if (!low) return true;
  if (low.startsWith('echo ')) return true;
  if (low.includes('no entry point')) return true;
  if (low.startsWith('node -e') && low.includes('no entry point')) return true;
  if (low.startsWith('python -c') && low.includes('no entry point')) return true;
  return false;
}

function isServerApp(app) {
  if (!app) return false;
  const runCmd = (app.base_run_cmd || app.abs_cmd || app.run_cmd || '').trim();
  if (!runCmd) return false;
  if (isNoopRunCmd(runCmd)) return false;
  return true;
}

function extractPortFromRunCmd(runCmd) {
  if (!runCmd) return 0;
  const patterns = [
    /--listen=(?:[^\\s:]+):(\\d+)/i,
    /--listen\\s+(?:[^\\s:]+):(\\d+)/i,
    /--bind=(?:[^\\s:]+):(\\d+)/i,
    /--bind\\s+(?:[^\\s:]+):(\\d+)/i,
    /-b\\s+(?:[^\\s:]+):(\\d+)/i,
    /--port=(\\d+)/i,
    /--port\\s+(\\d+)/i,
    /-p\\s+(\\d+)/i,
  ];
  for (const pattern of patterns) {
    const match = runCmd.match(pattern);
    if (match && match[1]) {
      const port = Number(match[1]);
      if (Number.isFinite(port)) return port;
    }
  }
  return 0;
}

const IS_WINDOWS = typeof navigator !== 'undefined' && /Windows/i.test(navigator.userAgent || navigator.platform || '');

function injectPortIntoRunCmd(runCmd, port) {
  let updated = runCmd || '';
  let replaced = false;
  const replaceOnce = (pattern, replacer) => {
    if (replaced) return;
    if (pattern.test(updated)) {
      updated = updated.replace(pattern, replacer);
      replaced = true;
    }
  };
  replaceOnce(/--listen=([^\\s:]+):(\\d+)/i, `--listen=$1:${port}`);
  replaceOnce(/--listen\\s+([^\\s:]+):(\\d+)/i, `--listen $1:${port}`);
  replaceOnce(/--bind=([^\\s:]+):(\\d+)/i, `--bind=$1:${port}`);
  replaceOnce(/--bind\\s+([^\\s:]+):(\\d+)/i, `--bind $1:${port}`);
  replaceOnce(/-b\\s+([^\\s:]+):(\\d+)/i, `-b $1:${port}`);
  replaceOnce(/--port=(\\d+)/i, `--port=${port}`);
  replaceOnce(/--port\\s+(\\d+)/i, `--port ${port}`);
  replaceOnce(/-p\\s+(\\d+)/i, `-p ${port}`);
  // Streamlit specific: append flags if not specified
  if (!replaced && /(\s|^)streamlit\s+run\s+/i.test(updated)) {
    updated = `${updated} --server.port ${port} --server.address 127.0.0.1`;
    replaced = true;
  }
  // Flask CLI
  if (!replaced && /(\s|^)flask\s+run(\s|$)/i.test(updated)) {
    updated = `${updated} -p ${port} -h 127.0.0.1`;
    replaced = true;
  }
  if (!replaced) {
    // As a last resort, set PORT env in a shell-appropriate way
    if (IS_WINDOWS) {
      updated = `set PORT=${port}&& ${updated}`.trim();
    } else {
      updated = `PORT=${port} ${updated}`.trim();
    }
  }
  return updated;
}

function requestFreePort() {
  return new Promise((resolve) => {
    if (state.host && state.host.get_free_port) {
      state.host.get_free_port((port) => {
        const value = Number(port);
        resolve(Number.isFinite(value) && value > 0 ? value : 0);
      });
      return;
    }
    resolve(0);
  });
}

function getAppEmbedUrl(app) {
  if (!app) return '';
  if (app.url) return resolveStarkyUrl(app.url);
  if (state.appHostUrl && app.host_id) {
    const hostId = encodeURIComponent(app.host_id);
    return `${state.appHostUrl.replace(/\/+$/, '')}/apps/${hostId}/`;
  }
  if (!app.path || !state.baseDir) return '';
  // Normalize Windows and POSIX paths
  const base = state.baseDir.replace(/[\\/]+$/, '');
  if (!app.path.startsWith(base)) return '';
  const relRaw = app.path.slice(base.length);
  // Drop any leading slash or backslash, and convert backslashes to forward slashes for URLs
  const rel = relRaw.replace(/^[\\/]+/, '').replace(/\\/g, '/');
  if (!rel) return '';
  return `${window.location.origin}/starkyapps/${rel}/index.html`;
}

function setAppPanelUrl(panel, url) {
  if (!panel || !url) return;
  const frame = panel.querySelector('.app-frame');
  if (!frame) return;
  const status = panel.querySelector('.app-status');
  let loaded = false;
  // Mark load attempt
  frame.onload = () => { loaded = true; if (status) status.textContent = ''; };
  frame.src = url;
  frame.classList.remove('hidden');
  // Do not auto-open Browser; keep panel and show status if blocked.
  setTimeout(() => {
    if (loaded) return;
    if (status) status.textContent = 'Embedding blocked or not ready yet.';
  }, 3000);
}

function createBuiltinAppPanel(app) {
  const content = document.getElementById('appPanelTemplate').content.firstElementChild.cloneNode(true);
  const info = content.querySelector('#appInfo');
  const status = content.querySelector('.app-status');
  const frame = content.querySelector('.app-frame');
  if (info) info.textContent = 'Built-in app';
  if (status) status.textContent = '';
  const panel = createPanel(app.name, content);
  panel.dataset.panelKey = `builtin_${app.id}`;
  panel.classList.add('panel-app', 'panel-app-builtin');
  panel.style.left = '90px';
  panel.style.top = '90px';
  panel.style.width = '520px';
  panel.style.height = '260px';
  canvas.appendChild(panel);
  state.panels.set(panel.dataset.panelKey, panel);
  const url = resolveStarkyUrl(app.url || '');
  if (url && frame) {
    frame.src = url;
    frame.classList.remove('hidden');
  }
  if (!state.isRestoringPanels) {
    autoArrange(state.layout);
    persistPanels();
    triggerWorkbenchTransition();
  }
  return panel;
}

function appendAppLog(app, msg) {
  if (!app || !msg) return;
  if (!app._log) app._log = [];
  const safeMsg = sanitizeAppMessage(app, msg);
  app._log.push(safeMsg);
  if (app._log.length > 80) app._log.shift();
  const panel = state.panels.get(`app_${app.id}`);
  if (!panel) return;
  const status = panel.querySelector('.app-status');
  if (status) status.textContent = app._log.join('\n');
}

function handleAppEvent(projectDir, msg) {
  const app = getAppByPath(projectDir);
  if (!app) return;
  appendAppLog(app, msg);
}

function handleAppUrl(projectDir, url) {
  if (state.appHostUrl) return;
  const app = getAppByPath(projectDir);
  if (!app || !url) return;
  app.last_url = url;
  if (app._pending_url) delete app._pending_url;
  persistStarkyApps();
  const panel = ensureAppPanel(app);
  setAppPanelUrl(panel, url);
}

function handleAppStatusFallback(msg) {
  if (!msg) return;
  const match = /Launching app:\s*(.+)$/.exec(msg);
  if (!match) return;
  const app = getAppByPath(match[1]);
  if (app) appendAppLog(app, msg);
}

async function urlOk(url) {
  try {
    const res = await fetch(url, { cache: 'no-store' });
    return !!(res && res.ok);
  } catch { return false; }
}

function refreshAppEmbeds() {
  if (!state.baseDir || !state.starkyApps.length) return;
  for (const app of state.starkyApps) {
    if (app.last_url) continue;
    if (!state.appHostUrl && isServerApp(app)) {
      // No app host available: proactively launch server apps on restore
      try { openAppInStarky(app); } catch {}
      continue;
    }
    const panel = state.panels.get(`app_${app.id}`);
    if (!panel) continue;
    const url = getAppEmbedUrl(app);
    if (!url) { continue; }
    // Only embed if the URL actually resolves, else try launching as server app
    urlOk(url).then((ok) => {
      if (ok) {
        setAppPanelUrl(panel, url);
      } else if (!state.appHostUrl) {
        try { openAppInStarky(app); } catch {}
      }
    });
  }
}

function createAppPanel(app) {
  const content = document.getElementById('appPanelTemplate').content.firstElementChild.cloneNode(true);
  const info = content.querySelector('#appInfo');
  const openBtn = content.querySelector('#appOpen');
  const stopBtn = content.querySelector('#appStop');
  const status = content.querySelector('.app-status');
  const frame = content.querySelector('.app-frame');
  // Ensure a simple Dev log toggle exists for troubleshooting
  let devBtn = content.querySelector('#appDev');
  if (!devBtn) {
    devBtn = document.createElement('button');
    devBtn.id = 'appDev';
    devBtn.textContent = 'Dev logs';
    if (openBtn && openBtn.parentElement) openBtn.parentElement.appendChild(devBtn);
  }
  let logBox = content.querySelector('.app-log');
  if (!logBox) {
    logBox = document.createElement('pre');
    logBox.className = 'app-log hidden';
    logBox.style.whiteSpace = 'pre-wrap';
    logBox.style.maxHeight = '120px';
    logBox.style.overflow = 'auto';
    // insert above frame
    if (frame && frame.parentElement) {
      frame.parentElement.insertBefore(logBox, frame);
    } else {
      content.appendChild(logBox);
    }
  }
  devBtn.addEventListener('click', () => {
    logBox.classList.toggle('hidden');
    if (app._log && app._log.length) logBox.textContent = app._log.join('\n');
  });
  info.textContent = 'Saved app.';
  openBtn.addEventListener('click', () => openAppInStarky(app));
  // Hide Stop in app panel to behave like a normal app experience
  if (stopBtn) stopBtn.style.display = 'none';
  const panel = createPanel(`App — ${app.name}`, content);
  panel.dataset.panelKey = `app_${app.id}`;
  panel.dataset.appPath = app.path || '';
  panel.classList.add('panel-app');
  panel.classList.add('panel-app-lite');
  panel.style.left = '90px';
  panel.style.top = '90px';
  panel.style.width = '520px';
  panel.style.height = '260px';
  canvas.appendChild(panel);
  state.panels.set(`app_${app.id}`, panel);
  const serverApp = isServerApp(app);
  const hostUrl = state.appHostUrl && app.host_id ? getAppEmbedUrl(app) : '';
  const initialUrl = app.last_url || hostUrl || (serverApp ? '' : getAppEmbedUrl(app));
  if (initialUrl && frame) {
    urlOk(initialUrl).then((ok) => {
      if (ok) {
        frame.src = initialUrl;
        frame.classList.remove('hidden');
      } else if (!state.appHostUrl && isServerApp(app)) {
        try { openAppInStarky(app); } catch {}
      } else {
        frame.classList.add('hidden');
      }
    });
  } else if (frame) {
    frame.classList.add('hidden');
  }
  if (status && serverApp && !app.last_url) {
    status.textContent = 'Starting app server...';
  }
  if (status && app._log && app._log.length) {
    status.textContent = app._log.join('\n');
    if (logBox) logBox.textContent = app._log.join('\n');
  }
  if (!state.isRestoringPanels) {
    autoArrange(state.layout);
    persistPanels();
    triggerWorkbenchTransition();
  }
  return panel;
}

function openAppInStarky(app) {
  const panel = ensureAppPanel(app);
  if (panel) {
    panel.style.display = '';
    if (app.last_url) setAppPanelUrl(panel, app.last_url);
  }
  if (state.appHostUrl && app.host_id) {
    const hostId = encodeURIComponent(app.host_id);
    app.last_url = `${state.appHostUrl.replace(/\/+$/, '')}/apps/${hostId}/`;
    persistStarkyApps();
    if (panel) setAppPanelUrl(panel, app.last_url);
    setStatus(`Loaded app: ${app.name}`);
    return;
  }
  const serverApp = isServerApp(app);
  if (serverApp && !app.base_run_cmd) {
    app.base_run_cmd = (app.abs_cmd || app.run_cmd || '').trim();
  }
  const baseRunCmd = serverApp ? (app.base_run_cmd || app.abs_cmd || app.run_cmd || '').trim() : '';
  const embedUrl = app.last_url || getAppEmbedUrl(app);
  if (!serverApp && embedUrl) {
    setStatus(`Loaded app: ${app.name}`);
    return;
  }
  if (!state.host || !state.host.open_app) {
    setStatus('Host app runner not available.');
    return;
  }
  if (!serverApp || !baseRunCmd) {
    setStatus(`No run command for ${app.name}.`);
    return;
  }
  const start = (port) => {
    const chosen = port || extractPortFromRunCmd(baseRunCmd) || 8765;
    const runCmd = injectPortIntoRunCmd(baseRunCmd, chosen);
    // Don't set iframe URL yet; wait until server reports ready or responds
    const candidates = [];
    const addC = (p) => { const u = `http://127.0.0.1:${p}`; if (!candidates.includes(u)) candidates.push(u); };
    addC(chosen);
    const extracted = extractPortFromRunCmd(baseRunCmd);
    if (extracted && extracted !== chosen) addC(extracted);
    [8000, 5000, 3000, 5173, 5174, 5178].forEach(addC);
    app._pending_candidates = candidates;
    app._pending_url = candidates[0];
    app.running = true;
    app.last_opened = new Date().toISOString();
    persistStarkyApps();
    state.host.open_app(app.path || '', runCmd);
    appendAppLog(app, `Launching: ${app.name}`);
    // Fallback readiness poll if logs don't show the URL
    const maxWaitMs = 30000; const intervalMs = 700;
    let elapsed = 0;
    const poll = async () => {
      if (!app._pending_candidates || app.last_url) return;
      try {
        const current = app._pending_candidates[0];
        const res = await fetch(current, { cache: 'no-store' });
        if (res && res.ok) {
          app.last_url = current; delete app._pending_url; delete app._pending_candidates;
          persistStarkyApps();
          if (panel) setAppPanelUrl(panel, app.last_url);
          setStatus(`Loaded app: ${app.name}`);
          return;
        }
      } catch {}
      elapsed += intervalMs;
      // rotate candidates
      if (app._pending_candidates && app._pending_candidates.length > 1) {
        app._pending_candidates.push(app._pending_candidates.shift());
      }
      if (elapsed < maxWaitMs) setTimeout(poll, intervalMs);
    };
    setTimeout(poll, intervalMs);
  };
  requestFreePort().then(start);
}

function stopAppInStarky(app) {
  if (state.host && state.host.stop_app) {
    state.host.stop_app(app.path || '');
    app.running = false;
    persistStarkyApps();
    setStatus(`App stopped: ${app.name}`);
    appendAppLog(app, `Stopped: ${app.name}`);
  } else {
    setStatus('Host app runner not available.');
  }
}

function parseStarkyKeyValues(message, prefix, keys) {
  if (!message || !message.includes(prefix)) return {};
  const start = message.indexOf(prefix) + prefix.length;
  const body = message.slice(start).trim();
  if (!body) return {};
  const positions = [];
  for (const key of keys) {
    const idx = body.indexOf(`${key}=`);
    if (idx !== -1) positions.push({ key, idx });
  }
  if (!positions.length) return {};
  positions.sort((a, b) => a.idx - b.idx);
  const data = {};
  for (let i = 0; i < positions.length; i += 1) {
    const { key, idx } = positions[i];
    const nextIdx = i + 1 < positions.length ? positions[i + 1].idx : body.length;
    const value = body.slice(idx + key.length + 1, nextIdx).trim();
    if (value) data[key] = value;
  }
  return data;
}

function handleStarkyAppReady(message) {
  if (!message.includes("STARKY_APP_READY")) return;
  const data = parseStarkyKeyValues(message, "STARKY_APP_READY", ["path", "run_cmd", "abs_cmd"]);
  const path = data.path || "";
  const run_cmd = data.run_cmd || data.abs_cmd || "";
  const abs_cmd = data.abs_cmd || "";
  const name = baseNameFromPath(path) || "app";
  const app = {
    id: makeAppId(name) || `${name}_${Date.now()}`,
    name,
    path,
    host_id: makeAppId(name),
    run_cmd,
    abs_cmd,
    running: false,
  };
  state.starkyApps.unshift(app);
  persistStarkyApps();
  // If Apps panel is open, refresh immediately so the new app appears in the list
  if (state.appsRender) {
    try { state.appsRender(); } catch {}
  }
  createAppPanel(app);
  if (state.settings && state.settings.autorunNewApps) {
    openAppInStarky(app);
  }
  setStatus(`App ready: ${name}`);
  const pending = state.sparrowTrainer.pending;
  if (state.sparrowTrainer.enabled && pending && pending.waitFor === 'appgen') {
    setSparrowTrainerPending({
      prompt: pending.prompt,
      actions: pending.actions,
      waitFor: null,
    });
  }
}

function handleStarkyAppOpen(message) {
  if (!message.includes("STARKY_APP_OPEN")) return;
  const data = parseStarkyKeyValues(message, "STARKY_APP_OPEN", ["name", "path", "run_cmd"]);
  const path = data.path || "";
  const run_cmd = data.run_cmd || "";
  const name = data.name || baseNameFromPath(path) || "app";
  const app = {
    id: makeAppId(name) || `${name}_${Date.now()}`,
    name,
    path,
    host_id: makeAppId(name),
    run_cmd,
    running: false,
  };
  state.starkyApps.unshift(app);
  persistStarkyApps();
  createAppPanel(app);
  openAppInStarky(app);
  setStatus(`App opened: ${name}`);
}

function handleStarkyBrowser(message) {
  if (!message.includes("STARKY_BROWSER")) return;
  const data = parseStarkyKeyValues(message, "STARKY_BROWSER", ["url"]);
  if (data.url) {
    ensureStarkyBrowser(data.url);
    setStatus('Browser updated');
  }
}

function handleStarkyUiAction(message) {
  if (!message.includes("STARKY_UI_ACTION")) return '';
  const data = parseStarkyKeyValues(message, "STARKY_UI_ACTION", ["action"]);
  if (!data.action) return '';
  const action = decodeURIComponent(data.action.replace(/\+/g, ' '));
  if (action.startsWith('/sparrow') || action.startsWith('/starky')) {
    const ok = handleSparrowCommand(action);
    setStatus(ok ? 'Sparrow command applied' : 'Sparrow command failed');
    return action;
  }
  if (action.startsWith('/uicontrol click-text')) {
    const text = action.split(' ').slice(2).join(' ').trim();
    if (state.host && state.host.click_text) {
      state.host.click_text(text);
    }
    setStatus('UI action: click');
  } else if (action.startsWith('/uicontrol grid on')) {
    showGrid();
    setStatus('UI grid on');
  } else if (action.startsWith('/uicontrol grid off')) {
    hideGrid();
    setStatus('UI grid off');
  } else if (action.startsWith('/uicontrol grid set')) {
    const parts = action.split(/\s+/);
    const size = parts[3] || '';
    const match = size.match(/^(\d+)x(\d+)$/i);
    if (match) setGridConfig(Number(match[1]), Number(match[2]));
    showGrid();
    setStatus('UI grid set');
  } else if (action.startsWith('/uicontrol grid density')) {
    const parts = action.split(/\s+/);
    const val = Number(parts[3]);
    if (Number.isFinite(val)) setGridDensity(val);
    showGrid();
    setStatus('UI grid density');
  } else if (action.startsWith('/uicontrol grid target')) {
    const parts = action.split(/\s+/);
    const name = parts.slice(3).join(' ').trim();
    const target = resolveGridTarget(name);
    const ok = target ? setGridTarget(target) : false;
    setStatus(ok ? `UI grid target: ${getGridTargetLabel(gridState.target)}` : 'UI grid target not found');
  } else if (action.startsWith('/uicontrol grid zoom')) {
    const parts = action.split(/\s+/);
    const cell = parts[3] || '';
    const size = parts[4] || '6x6';
    const match = size.match(/^(\d+)x(\d+)$/i);
    const cols = match ? Number(match[1]) : 6;
    const rows = match ? Number(match[2]) : 6;
    const ok = enableGridZoom(cell, cols, rows);
    setStatus(ok ? `UI grid zoom ${cell}` : 'UI grid zoom failed');
  } else if (action.startsWith('/uicontrol grid unzoom')) {
    disableGridZoom();
    setStatus('UI grid zoom off');
  } else if (action.startsWith('/uicontrol click-grid')) {
    const parts = action.split(/\s+/);
    const label = parts[2] || '';
    const subX = parts[3] !== undefined ? Number(parts[3]) : 0.5;
    const subY = parts[4] !== undefined ? Number(parts[4]) : 0.5;
    const ok = window.Starky?.uiGrid?.click?.(label, subX, subY);
    setStatus(ok ? 'UI grid click' : 'UI grid click failed');
  } else if (action.startsWith('/uicontrol click-at')) {
    const parts = action.split(/\s+/);
    const relX = Number(parts[2]);
    const relY = Number(parts[3]);
    if (Number.isFinite(relX) && Number.isFinite(relY)) {
      const rect = gridState.activeRect || canvas.getBoundingClientRect();
      const x = rect.left + rect.width * relX;
      const y = rect.top + rect.height * relY;
      const ok = clickAtPoint(x, y);
      setStatus(ok ? 'UI click' : 'UI click failed');
    }
  } else if (action.startsWith('/uicontrol type')) {
    const text = action.split(' ').slice(2).join(' ').trim().replace(/^\"|\"$/g, '');
    if (state.host && state.host.web_panel_type && state.panels.has('web')) {
      state.host.web_panel_type(text);
    } else if (state.host && state.host.type_text) {
      state.host.type_text(text);
    }
    setStatus('UI action: type');
  }
  return action;
}

function handleSparrowCommand(action) {
  const tokens = action.trim().split(/\s+/);
  const verb = tokens[1] || '';
  if (!verb) return false;
  if (verb === 'ui' || verb === 'uicontrol') {
    const sub = (tokens[2] || '').toLowerCase();
    if (sub === 'grid') {
      const mode = (tokens[3] || '').toLowerCase();
      if (mode === 'on') {
        showGrid();
        return true;
      }
      if (mode === 'off') {
        hideGrid();
        return true;
      }
      if (mode === 'set') {
        const size = tokens[4] || '';
        const match = size.match(/^(\d+)x(\d+)$/i);
        if (!match) return false;
        setGridConfig(Number(match[1]), Number(match[2]));
        showGrid();
        return true;
      }
      if (mode === 'density') {
        const val = Number(tokens[4]);
        if (!Number.isFinite(val)) return false;
        setGridDensity(val);
        showGrid();
        return true;
      }
      if (mode === 'target') {
        const name = tokens.slice(4).join(' ').trim();
        const target = resolveGridTarget(name);
        if (!target) return false;
        return setGridTarget(target);
      }
      if (mode === 'zoom') {
        const cell = tokens[4] || '';
        const size = tokens[5] || '6x6';
        const match = size.match(/^(\d+)x(\d+)$/i);
        const cols = match ? Number(match[1]) : 6;
        const rows = match ? Number(match[2]) : 6;
        const ok = enableGridZoom(cell, cols, rows);
        return ok;
      }
      if (mode === 'unzoom') {
        disableGridZoom();
        return true;
      }
    }
    if (sub === 'click-grid') {
      const label = tokens[3] || '';
      const subX = tokens[4] !== undefined ? Number(tokens[4]) : 0.5;
      const subY = tokens[5] !== undefined ? Number(tokens[5]) : 0.5;
      return Boolean(window.Starky?.uiGrid?.click?.(label, subX, subY));
    }
    if (sub === 'click-at') {
      const relX = Number(tokens[3]);
      const relY = Number(tokens[4]);
      if (!Number.isFinite(relX) || !Number.isFinite(relY)) return false;
      const rect = gridState.activeRect || canvas.getBoundingClientRect();
      const x = rect.left + rect.width * relX;
      const y = rect.top + rect.height * relY;
      return clickAtPoint(x, y);
    }
    if (sub === 'click-text') {
      const text = tokens.slice(3).join(' ').trim();
      if (!text) return false;
      return clickTextInWorkbench(text);
    }
    if (sub === 'type') {
      const text = tokens.slice(3).join(' ').trim().replace(/^\"|\"$/g, '');
      if (!text) return false;
      if (state.host && state.host.web_panel_type && state.panels.has('web')) {
        state.host.web_panel_type(text);
        return true;
      }
      return typeIntoWorkbench(text);
    }
    return false;
  }
  if (verb === 'panel') {
    const sub = (tokens[2] || '').toLowerCase();
    if (sub === 'move') {
      const name = tokens.slice(3, -2).join(' ').trim();
      const x = Number(tokens[tokens.length - 2]);
      const y = Number(tokens[tokens.length - 1]);
      if (!Number.isFinite(x) || !Number.isFinite(y)) return false;
      return movePanelByName(name, x, y);
    }
    if (sub === 'resize') {
      const name = tokens.slice(3, -2).join(' ').trim();
      const w = Number(tokens[tokens.length - 2]);
      const h = Number(tokens[tokens.length - 1]);
      if (!Number.isFinite(w) || !Number.isFinite(h)) return false;
      return resizePanelByName(name, w, h);
    }
    const name = tokens.slice(2).join(' ').trim().toLowerCase();
    const panelKey = normalizePanelKey(name);
    if (panelKey) {
      showPanel(panelKey);
      return true;
    }
    const panel = resolvePanelByName(name);
    if (panel) {
      panel.style.display = '';
      return true;
    }
    return false;
  }
  if (verb === 'help') {
    const text = tokens.slice(2).join(' ').trim();
    const autoRun = text.length > 0;
    const targetKey = inferPanelKeyFromText(text);
    window.Starky?.openHelp?.({
      question: text,
      targetKey,
      autoRun,
    });
    return true;
  }
  if (verb === 'screen' || verb === 'snapshot' || verb === 'screenshot') {
    window.Starky?.openHelp?.({
      question: 'Please help me with what is on screen right now.',
      autoRun: false,
    });
    return true;
  }
  if (verb === 'media' || verb === 'player') {
    const sub = (tokens[2] || 'panel').toLowerCase();
    if (sub === 'panel' || sub === 'open' || sub === 'show') {
      showPanel('media');
      return true;
    }
    const ctl = state.mediaController;
    if (!ctl) {
      showPanel('media');
      // Try the command again once the media panel finishes wiring up.
      setTimeout(() => {
        const nextCtl = state.mediaController;
        if (!nextCtl) return;
        nextCtl.ensurePanel?.();
        if (sub === 'play') nextCtl.play?.();
        else if (sub === 'pause') nextCtl.pause?.();
        else if (sub === 'stop' || sub === 'end') nextCtl.stop?.();
        else if (sub === 'next' || sub === 'skip') nextCtl.next?.();
        else if (sub === 'prev' || sub === 'previous' || sub === 'back') nextCtl.prev?.();
        else if (sub === 'shuffle') nextCtl.shuffle?.();
        else if (sub === 'repeat' || sub === 'loop') nextCtl.repeat?.();
      }, 60);
      return true;
    }
    ctl.ensurePanel?.();
    if (sub === 'play') return Boolean(ctl.play?.());
    if (sub === 'pause') return Boolean(ctl.pause?.());
    if (sub === 'stop' || sub === 'end') return Boolean(ctl.stop?.());
    if (sub === 'next' || sub === 'skip') return Boolean(ctl.next?.());
    if (sub === 'prev' || sub === 'previous' || sub === 'back') return Boolean(ctl.prev?.());
    if (sub === 'shuffle') return Boolean(ctl.shuffle?.());
    if (sub === 'repeat' || sub === 'loop') return Boolean(ctl.repeat?.());
    return false;
  }
  if (verb === 'native') {
    const sub = (tokens[2] || '').toLowerCase();
    if (sub === 'refresh' || sub === 'reload') {
      refreshNativeApps().catch(() => {});
      showPanel('nativeapps');
      return true;
    }
    if (sub === 'find' || sub === 'search' || sub === 'scan') {
      const query = tokens.slice(3).join(' ').trim();
      showPanel('nativeapps');
      setTimeout(() => {
        window.dispatchEvent(new CustomEvent('starky:native-find', { detail: { query, add: false } }));
      }, 0);
      return true;
    }
    if (sub === 'add' || sub === 'register') {
      const query = tokens.slice(3).join(' ').trim();
      showPanel('nativeapps');
      setTimeout(() => {
        window.dispatchEvent(new CustomEvent('starky:native-find', { detail: { query, add: true } }));
      }, 0);
      return true;
    }
    if (sub === 'attach' || sub === 'open') {
      const name = tokens.slice(3).join(' ').trim();
      const app = findNativeAppByName(name);
      showPanel('nativeapps');
      if (!app) return true;
      // Best-effort relaunch if needed, then attach.
      const runAttach = () => attachNativeApp(app, app.last_window_id);
      if (app.status !== 'running') {
        hostCall('relaunch_native_app', app.id).then(() => refreshNativeApps().then(() => runAttach().catch(() => {})));
      } else {
        runAttach().catch(() => {});
      }
      return true;
    }
    if (sub === 'focus') {
      const name = tokens.slice(3).join(' ').trim();
      const app = findNativeAppByName(name);
      if (!app) return false;
      hostCall('focus_native_app', app.id);
      const panel = ensureNativeAppPanel(app);
      panel.style.display = '';
      setLastInteractedPanelKey(panel.dataset.panelKey || `native_${app.id}`);
      return true;
    }
    if (sub === 'relaunch' || sub === 'launch') {
      const name = tokens.slice(3).join(' ').trim();
      const app = findNativeAppByName(name);
      if (!app) return false;
      hostCall('relaunch_native_app', app.id).then(() => refreshNativeApps());
      showPanel('nativeapps');
      return true;
    }
  }
  if (verb === 'arrange') {
    const mode = (tokens[2] || '').toLowerCase();
    if (!mode) return false;
    autoArrange(mode);
    return true;
  }
  if (verb === 'apps') {
    const sub = (tokens[2] || '').toLowerCase();
    if (sub === 'list') {
      showPanel('apps');
      return true;
    }
    if (sub === 'open') {
      const name = tokens.slice(3).join(' ').trim();
      return openAppByName(name);
    }
    if (sub === 'delete' || sub === 'remove') {
      const name = tokens.slice(3).join(' ').trim();
      return deleteAppByName(name);
    }
  }
  if (verb === 'appgen') {
    const prompt = tokens.slice(2).join(' ').trim();
    if (!prompt) return false;
    submitRun(`/appgen --auto ${prompt}`, { controller: "classic", ui_target: "starky", ui_panel: "auto" });
    return true;
  }
  if (verb === 'starkyappgen') {
    const prompt = tokens.slice(2).join(' ').trim();
    if (!prompt) return false;
    submitRun(`/appgen --auto ${prompt}`, { controller: "classic", ui_target: "starky", ui_panel: "auto" });
    return true;
  }
  if (verb === 'install' || verb === 'installer') {
    const prompt = tokens.slice(2).join(' ').trim();
    if (!prompt) return false;
    submitRun(`/installai ${prompt}`, { controller: "hummingbird", ui_target: "cli", ui_panel: "hummingbird", context: "" });
    return true;
  }
  if (verb === 'backup') {
    const sub = (tokens[2] || 'now').toLowerCase();
    if (sub === 'now' || sub === 'run') {
      submitRun('/backup', { controller: "hummingbird", ui_target: "cli", ui_panel: "hummingbird", context: "" });
      return true;
    }
    if (sub === 'nightly' || sub === 'schedule') {
      const when = tokens[3] ? tokens[3].trim() : '';
      const cmd = when ? `/install-nightly-backup ${when}` : '/install-nightly-backup';
      submitRun(cmd, { controller: "hummingbird", ui_target: "cli", ui_panel: "hummingbird", context: "" });
      return true;
    }
    if (sub === 'cancel' || sub === 'remove' || sub === 'uninstall') {
      submitRun('/uninstall-nightly-backup', { controller: "hummingbird", ui_target: "cli", ui_panel: "hummingbird", context: "" });
      return true;
    }
  }
  if (verb === 'system') {
    const sub = (tokens[2] || '').toLowerCase();
    if (sub === 'sysinfo' || sub === 'info') {
      submitRun('/sysinfo', { controller: "hummingbird", ui_target: "cli", ui_panel: "hummingbird", context: "" });
      return true;
    }
    if (sub === 'full' || sub === 'sysinfo-full') {
      submitRun('/sysinfo full', { controller: "hummingbird", ui_target: "cli", ui_panel: "hummingbird", context: "" });
      return true;
    }
    if (sub === 'dnd') {
      const state = (tokens[3] || '').toLowerCase();
      if (state === 'on' || state === 'off') {
        submitRun(`/dnd ${state}`, { controller: "hummingbird", ui_target: "cli", ui_panel: "hummingbird", context: "" });
        return true;
      }
    }
    if (sub === 'wifi') {
      const state = (tokens[3] || '').toLowerCase();
      if (state === 'on' || state === 'off' || state === 'list') {
        const cmd = state === 'list' ? '/wifi list' : `/wifi ${state}`;
        submitRun(cmd, { controller: "hummingbird", ui_target: "cli", ui_panel: "hummingbird", context: "" });
        return true;
      }
    }
    if (sub === 'bluetooth') {
      const state = (tokens[3] || '').toLowerCase();
      if (state === 'on' || state === 'off') {
        submitRun(`/bluetooth ${state}`, { controller: "hummingbird", ui_target: "cli", ui_panel: "hummingbird", context: "" });
        return true;
      }
    }
    if (sub === 'brightness') {
      const value = tokens[3];
      if (value) {
        submitRun(`/brightness ${value}`, { controller: "hummingbird", ui_target: "cli", ui_panel: "hummingbird", context: "" });
        return true;
      }
    }
  }
  if (verb === 'tools') {
    const sub = (tokens[2] || '').toLowerCase();
    if (sub === 'list' || sub === 'scan' || sub === 'setup') {
      submitRun(`/tools ${sub}`, { controller: "hummingbird", ui_target: "cli", ui_panel: "hummingbird", context: "" });
      return true;
    }
  }
  if (verb === 'mail' || verb === 'email') {
    const sub = (tokens[2] || '').toLowerCase();
    const alias = tokens.slice(3).join(' ').trim();
    if (sub === 'setup') {
      submitRun(`/email setup ${alias}`.trim(), { controller: "hummingbird", ui_target: "cli", ui_panel: "hummingbird", context: "" });
      return true;
    }
    if (sub === 'inbox') {
      submitRun(`/email inbox ${alias}`.trim(), { controller: "hummingbird", ui_target: "cli", ui_panel: "hummingbird", context: "" });
      return true;
    }
  }
  if (verb === 'calendar') {
    const sub = (tokens[2] || '').toLowerCase();
    const alias = tokens.slice(3).join(' ').trim();
    if (sub === 'setup') {
      submitRun(`/calendar setup ${alias}`.trim(), { controller: "hummingbird", ui_target: "cli", ui_panel: "hummingbird", context: "" });
      return true;
    }
    if (sub === 'today' || sub === 'week') {
      submitRun(`/calendar ${sub} ${alias}`.trim(), { controller: "hummingbird", ui_target: "cli", ui_panel: "hummingbird", context: "" });
      return true;
    }
  }
  if (verb === 'dashboard') {
    submitRun('/dashboard', { controller: "hummingbird", ui_target: "cli", ui_panel: "hummingbird", context: "" });
    return true;
  }
  if (verb === 'plugins') {
    const sub = (tokens[2] || '').toLowerCase();
    if (sub === 'reload') {
      reloadStarkyPlugins();
      showPanel('plugins');
      return true;
    }
    if (sub === 'open' || sub === 'list') {
      showPanel('plugins');
      return true;
    }
  }
  if (verb === 'workspace') {
    const sub = (tokens[2] || '').toLowerCase();
    if (sub === 'list') {
      showPanel('workspace');
      return true;
    }
    if (sub === 'save') {
      const name = tokens.slice(3).join(' ').trim();
      const snap = saveWorkbenchSnapshot(name);
      showPanel('workspace');
      if (snap?.name) setStatus(`Workspace saved: ${snap.name}`);
      return true;
    }
    if (sub === 'restore') {
      const name = tokens.slice(3).join(' ').trim();
      const snap = findWorkbenchSnapshot(name);
      if (!snap) return false;
      restoreWorkbenchSnapshot(snap);
      showPanel('workspace');
      return true;
    }
  }
  if (verb === 'notify') {
    const msg = tokens.slice(2).join(' ').trim();
    if (!msg) return false;
    setStatus(msg);
    return true;
  }
  if (verb === 'grid') {
    const mode = (tokens[2] || '').toLowerCase();
    if (mode === 'on') {
      showGrid();
      return true;
    }
    if (mode === 'off') {
      hideGrid();
      return true;
    }
  }
  if (verb === 'web' || verb === 'browser') {
    const target = tokens.slice(2).join(' ').trim();
    if (!target) return false;
    ensureStarkyBrowser(normalizeWebTarget(target));
    return true;
  }
  return false;
}

function normalizePanelKey(name) {
  if (!name) return '';
  const key = name.toLowerCase();
  const map = {
    sparrow: 'hummingbird',
    hummingbird: 'hummingbird',
    run: 'run',
    runs: 'runs',
    approvals: 'approvals',
    starky: 'starky',
    plugins: 'plugins',
    projects: 'projects',
    apps: 'apps',
    nativeapps: 'nativeapps',
    'native apps': 'nativeapps',
    media: 'media',
    web: 'web',
    help: 'help',
    about: 'about',
    workspace: 'workspace',
  };
  return map[key] || '';
}

function resolvePanelByName(name) {
  const key = normalizePanelKey(name.toLowerCase());
  if (key && state.panels.has(key)) return state.panels.get(key);
  const needle = (name || '').trim().toLowerCase();
  if (!needle) return null;
  for (const [key, panel] of state.pluginPanels.entries()) {
    if (!panel || !panel.isConnected) continue;
    const title = panel.querySelector('.panel-title');
    const text = (title?.textContent || '').trim().toLowerCase();
    if (text === needle || text.includes(needle) || key === `plugin_${needle}`) {
      return panel;
    }
  }
  for (const [panelKey, panel] of state.panels.entries()) {
    if (!panel || !panel.isConnected) continue;
    if (!panelKey.startsWith('app_')) continue;
    const appId = panelKey.slice(4);
    const app = state.starkyApps.find((a) => a.id === appId);
    if (!app) continue;
    const appName = (app.name || '').toLowerCase();
    if (appName === needle || appName.includes(needle)) return panel;
  }
  for (const [panelKey, panel] of state.panels.entries()) {
    if (!panel || !panel.isConnected) continue;
    if (!panelKey.startsWith('native_')) continue;
    if (panelKey.startsWith('native_attach_')) continue;
    const appId = panelKey.slice('native_'.length);
    const app = (state.nativeApps || []).find((a) => a.id === appId);
    if (!app) continue;
    const appName = (app.name || '').toLowerCase();
    if (appName === needle || appName.includes(needle)) return panel;
  }
  return null;
}

function getPanelTitle(panel, fallback = '') {
  if (!panel) return fallback || '';
  const titleEl = panel.querySelector('.panel-title');
  const text = (titleEl?.textContent || '').trim();
  return text || fallback || '';
}

function collectDomHelpHints(panel) {
  if (!panel) return [];
  const hints = [];
  const seen = new Set();
  const addHint = (text) => {
    const clean = String(text || '').trim();
    if (!clean) return;
    const key = clean.toLowerCase();
    if (seen.has(key)) return;
    seen.add(key);
    hints.push(clean);
  };
  const helpNodes = panel.querySelectorAll('[data-starky-help], [data-starky-help-section]');
  for (const node of helpNodes) {
    addHint(node.getAttribute('data-starky-help'));
    addHint(node.getAttribute('data-starky-help-section'));
  }
  // Fall back to obvious labeled controls if no explicit help hints exist.
  if (!hints.length) {
    const labeled = panel.querySelectorAll('button[aria-label], button[title], input[aria-label], select[aria-label]');
    for (const node of labeled) {
      addHint(node.getAttribute('aria-label') || node.getAttribute('title'));
      if (hints.length >= 16) break;
    }
  }
  return hints.slice(0, 24);
}

function panelRect(panel) {
  if (!panel) return null;
  const rect = panel.getBoundingClientRect();
  const width = rect.width || panel.offsetWidth || 0;
  const height = rect.height || panel.offsetHeight || 0;
  return {
    left: Math.round(rect.left),
    top: Math.round(rect.top),
    width: Math.round(width),
    height: Math.round(height),
  };
}

function listPanelDescriptors() {
  const items = [];
  for (const [key, panel] of state.panels.entries()) {
    if (!panel || !panel.isConnected) continue;
    if (key.startsWith('run_')) continue;
    const rect = panelRect(panel);
    items.push({
      key,
      title: getPanelTitle(panel, key),
      kind: key.startsWith('app_') ? 'app' : key.startsWith('native_') ? 'native' : 'panel',
      visible: panel.style.display !== 'none',
      rect,
    });
  }
  for (const [key, panel] of state.pluginPanels.entries()) {
    if (!panel || !panel.isConnected) continue;
    const rect = panelRect(panel);
    items.push({
      key,
      title: getPanelTitle(panel, key.replace(/^plugin_/, '')),
      kind: 'plugin',
      visible: panel.style.display !== 'none',
      rect,
    });
  }
  items.sort((a, b) => a.title.localeCompare(b.title));
  return items;
}

function getPanelHelpContext(panelKey) {
  if (!panelKey) return null;
  const panel = state.panels.get(panelKey) || state.pluginPanels.get(panelKey);
  if (!panel || !panel.isConnected) return null;
  const hints = collectDomHelpHints(panel);
  const reg = helpRegistry.get(panelKey);
  const registryHints = reg?.hints || [];
  const mergedHints = Array.from(new Set([...registryHints, ...hints])).slice(0, 32);
  const rect = panelRect(panel);
  const base = {
    key: panelKey,
    title: getPanelTitle(panel, panelKey),
    rect,
    hints: mergedHints,
  };
  if (panelKey.startsWith('app_')) {
    const appId = panelKey.slice(4);
    const app = state.starkyApps.find((a) => a.id === appId);
    if (app) {
      return {
        ...base,
        app: {
          id: app.id,
          name: app.name,
          path: app.path,
          last_url: app.last_url || '',
        },
      };
    }
  }
  if (panelKey.startsWith('native_')) {
    const appId = panelKey.slice('native_'.length);
    const app = (state.nativeApps || []).find((a) => a.id === appId);
    if (app) {
      return {
        ...base,
        native: {
          id: app.id,
          name: app.name,
          status: app.status,
          windows: Array.isArray(app.windows) ? app.windows.length : 0,
        },
      };
    }
  }
  return base;
}

function movePanelByName(name, x, y) {
  const panel = resolvePanelByName(name);
  if (!panel) return false;
  panel.style.left = `${Math.max(0, x)}px`;
  panel.style.top = `${Math.max(0, y)}px`;
  if (panel.dataset.panelKey === 'web') scheduleWebPanelSync();
  if (gridState.enabled) scheduleGridOverlay();
  persistPanels();
  return true;
}

function resizePanelByName(name, w, h) {
  const panel = resolvePanelByName(name);
  if (!panel) return false;
  panel.style.width = `${Math.max(220, w)}px`;
  panel.style.height = `${Math.max(180, h)}px`;
  if (panel.dataset.panelKey === 'web') scheduleWebPanelSync();
  if (gridState.enabled) scheduleGridOverlay();
  persistPanels();
  return true;
}

function normalizeWebTarget(target) {
  const t = (target || '').trim();
  if (!t) return '';
  if (t.startsWith('http://') || t.startsWith('https://')) return t;
  return `https://www.google.com/search?q=${encodeURIComponent(t)}`;
}

function openAppByName(name) {
  const q = (name || '').trim().toLowerCase();
  if (!q) return false;
  const builtin = BUILTIN_APPS.find((app) => app.name.toLowerCase() === q || app.id === q);
  if (builtin) {
    openBuiltinApp(builtin);
    return true;
  }
  const exact = state.starkyApps.find((app) => app.name.toLowerCase() === q);
  if (exact) {
    openAppInStarky(exact);
    return true;
  }
  const partial = state.starkyApps.find((app) => app.name.toLowerCase().includes(q));
  if (partial) {
    openAppInStarky(partial);
    return true;
  }
  return false;
}

function removeAppPanel(app) {
  if (!app || !app.id) return;
  const key = `app_${app.id}`;
  const panel = state.panels.get(key);
  if (panel) {
    panel.remove();
    state.panels.delete(key);
  }
}

function removeAppFromWorkbench(app, onDone) {
  if (!app) return false;
  if (app.running) stopAppInStarky(app);
  if (!app.path) {
    setStatus('Missing app path.');
    if (onDone) onDone(false);
    return false;
  }
  if (!state.host || !state.host.delete_app) {
    setStatus('Host delete not available.');
    if (onDone) onDone(false);
    return false;
  }
  state.host.delete_app(app.path, (ok) => {
    if (!ok) {
      setStatus(`Delete failed: ${app.name}`);
      if (onDone) onDone(false);
      return;
    }
    removeAppPanel(app);
    state.starkyApps = state.starkyApps.filter((a) => a.id !== app.id);
    persistStarkyApps();
    persistPanels();
    setStatus(`Deleted app: ${app.name}`);
    if (onDone) onDone(true);
  });
  return true;
}

function deleteAppByName(name) {
  const q = (name || '').trim().toLowerCase();
  if (!q) return false;
  const exact = state.starkyApps.find((app) => app.name.toLowerCase() === q);
  if (exact) return removeAppFromWorkbench(exact);
  const partial = state.starkyApps.find((app) => app.name.toLowerCase().includes(q));
  if (partial) return removeAppFromWorkbench(partial);
  return false;
}

function clickTextInWorkbench(text) {
  const needle = (text || '').trim().toLowerCase();
  if (!needle) return false;
  const root = document.getElementById('app');
  if (!root) return false;
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT, {
    acceptNode(node) {
      if (!(node instanceof HTMLElement)) return NodeFilter.FILTER_SKIP;
      const txt = (node.innerText || node.textContent || '').trim();
      if (!txt) return NodeFilter.FILTER_SKIP;
      const rect = node.getBoundingClientRect();
      if (rect.width < 1 || rect.height < 1) return NodeFilter.FILTER_SKIP;
      return NodeFilter.FILTER_ACCEPT;
    }
  });
  let best = null;
  let bestScore = Infinity;
  let count = 0;
  while (walker.nextNode()) {
    count += 1;
    if (count > 1500) break;
    const el = walker.currentNode;
    if (!(el instanceof HTMLElement)) continue;
    const txt = (el.innerText || el.textContent || '').trim().toLowerCase();
    if (!txt) continue;
    if (txt === needle) {
      best = el;
      bestScore = 0;
      break;
    }
    if (txt.includes(needle)) {
      const score = Math.abs(txt.length - needle.length);
      if (score < bestScore) {
        best = el;
        bestScore = score;
      }
    }
  }
  if (!best) return false;
  const rect = best.getBoundingClientRect();
  const x = rect.left + rect.width / 2;
  const y = rect.top + rect.height / 2;
  return dispatchSyntheticClick(best, x, y);
}

function typeIntoWorkbench(text) {
  const active = document.activeElement;
  if (active && (active.tagName === 'INPUT' || active.tagName === 'TEXTAREA')) {
    const input = active;
    const value = input.value || '';
    input.value = value + text;
    input.dispatchEvent(new Event('input', { bubbles: true }));
    return true;
  }
  return false;
}

function findWorkbenchSnapshot(nameOrId) {
  const items = loadWorkbenchSnapshots();
  if (!nameOrId) return items[0] || null;
  const needle = nameOrId.trim().toLowerCase();
  return items.find((snap) => (snap.id || '').toLowerCase() === needle
    || (snap.name || '').toLowerCase() === needle) || null;
}

function handleStarkyCliRequest(message) {
  if (!message.includes("STARKY_CLI_REQUEST")) return;
  const data = parseStarkyKeyValues(message, "STARKY_CLI_REQUEST", ["prompt"]);
  if (!data.prompt) return;
  const prompt = decodeURIComponent(data.prompt.replace(/\+/g, ' ')).trim();
  if (!prompt) return;
  setStatus('Routing to Hummingbird (CLI)...');
  submitRun(prompt, { controller: "hummingbird", ui_target: "cli", ui_panel: "hummingbird", context: "" });
}

function persistStarkyApps() {
  try {
    const items = state.starkyApps.map((app) => {
      const copy = { ...app };
      delete copy._log;
      return copy;
    });
    localStorage.setItem('starkygui.apps', JSON.stringify(items));
  } catch {}
}

function restoreStarkyApps() {
  try {
    const raw = localStorage.getItem('starkygui.apps');
    if (!raw) return;
    const items = JSON.parse(raw);
    if (Array.isArray(items)) {
      state.starkyApps = items
        .filter((app) => !isHiddenAppEntry(app))
        .map((app) => {
          const baseName = baseNameFromPath(app.path) || app.name || 'app';
          return {
            ...app,
            host_id: app.host_id || makeAppId(baseName),
          };
        });
      pruneBuiltinApps();
    }
  } catch {}
}

function persistPanels() {
  try {
    const items = [];
  for (const [key, panel] of state.panels.entries()) {
    if (!panel || !panel.isConnected) continue;
    if (key.startsWith('run_')) continue;
    if (key.startsWith('native_attach_')) continue;
    const rect = panel.getBoundingClientRect();
      const entry = {
        key,
        kind: key.startsWith('app_') ? 'app' : key,
        appId: key.startsWith('app_') ? key.slice(4) : null,
        state: {
          left: panel.style.left || `${rect.left}px`,
          top: panel.style.top || `${rect.top}px`,
          width: panel.style.width || `${rect.width}px`,
          height: panel.style.height || `${rect.height}px`,
        },
      };
      items.push(entry);
    }
    const activeId = getActiveWorkbenchId();
    const storageKey = activeId ? workbenchPanelKeyFor(activeId) : PANEL_STORAGE_KEY;
    localStorage.setItem(storageKey, JSON.stringify(items));
    state.workbenches.list = ensureExtraWorkbench(state.workbenches.list);
    saveWorkbenchesToStorage(state.workbenches.list, state.workbenches.activeId);
  } catch {}
}

function loadSavedPanelEntries() {
  try {
    const activeId = getActiveWorkbenchId();
    const storageKey = activeId ? workbenchPanelKeyFor(activeId) : PANEL_STORAGE_KEY;
    const raw = localStorage.getItem(storageKey);
    if (!raw) return [];
    const items = JSON.parse(raw);
    return Array.isArray(items) ? items : [];
  } catch {
    return [];
  }
}

function getSavedNativePanelStates() {
  const items = loadSavedPanelEntries();
  const map = new Map();
  for (const entry of items) {
    if (!entry?.key || !entry.key.startsWith('native_')) continue;
    if (entry.key.startsWith('native_attach_')) continue;
    const appId = entry.key.slice('native_'.length);
    if (!appId) continue;
    map.set(appId, entry);
  }
  return map;
}

function applyPanelState(panel, saved) {
  if (!panel || !saved) return;
  if (saved.left) panel.style.left = saved.left;
  if (saved.top) panel.style.top = saved.top;
  if (saved.width) panel.style.width = saved.width;
  if (saved.height) panel.style.height = saved.height;
}

function registerPanelState(key, handlers) {
  if (!key || !handlers) return;
  panelStateRegistry.set(key, handlers);
}

function collectPanelPayload(panel, key) {
  if (!panel || !key) return null;
  const handler = panelStateRegistry.get(key);
  if (handler && typeof handler.getState === 'function') {
    return handler.getState(panel);
  }
  if (key.startsWith('app_') || key.startsWith('builtin_')) {
    const frame = panel.querySelector('.app-frame');
    return { url: frame?.src || '' };
  }
  return null;
}

function applyPanelPayload(panel, key, payload) {
  if (!panel || !key || !payload) return;
  const handler = panelStateRegistry.get(key);
  if (handler && typeof handler.restoreState === 'function') {
    handler.restoreState(panel, payload);
    return;
  }
  if ((key.startsWith('app_') || key.startsWith('builtin_')) && payload.url) {
    setAppPanelUrl(panel, payload.url);
  }
}

function loadWorkbenchSnapshots() {
  try {
    const activeId = getActiveWorkbenchId();
    const storageKey = activeId ? workbenchSnapshotKeyFor(activeId) : WORKBENCH_SNAPSHOTS_KEY;
    const raw = localStorage.getItem(storageKey);
    const items = raw ? JSON.parse(raw) : [];
    return Array.isArray(items) ? items : [];
  } catch {
    return [];
  }
}

function saveWorkbenchSnapshots(items) {
  try {
    const activeId = getActiveWorkbenchId();
    const storageKey = activeId ? workbenchSnapshotKeyFor(activeId) : WORKBENCH_SNAPSHOTS_KEY;
    localStorage.setItem(storageKey, JSON.stringify(items || []));
  } catch {}
}

function setWorkspaceRestoreOnLaunch(enabled) {
  state.workspace.restoreOnLaunch = Boolean(enabled);
  saveSetting(WORKBENCH_RESTORE_KEY, state.workspace.restoreOnLaunch);
}

function setStartupSnapshotId(id) {
  state.workspace.startupId = id || '';
  saveSetting(WORKBENCH_STARTUP_KEY, state.workspace.startupId);
}

function buildWorkbenchSnapshot(name) {
  const panels = [];
  for (const [key, panel] of state.panels.entries()) {
    if (!panel || !panel.isConnected) continue;
    if (key.startsWith('run_')) continue;
    if (key.startsWith('native_attach_')) continue;
    if (key === 'workspace' || key === 'plugin_workspace') continue;
    const rect = panel.getBoundingClientRect();
    panels.push({
      key,
      kind: key.startsWith('app_') ? 'app' : key,
      appId: key.startsWith('app_') ? key.slice(4) : null,
      state: {
        left: panel.style.left || `${rect.left}px`,
        top: panel.style.top || `${rect.top}px`,
        width: panel.style.width || `${rect.width}px`,
        height: panel.style.height || `${rect.height}px`,
      },
      payload: collectPanelPayload(panel, key),
    });
  }
  const apps = state.starkyApps.map((app) => {
    const copy = { ...app };
    delete copy._log;
    return copy;
  });
  const now = new Date().toISOString();
  const activeId = getActiveWorkbenchId();
  const activeName = state.workbenches.list.find((w) => w.id === activeId)?.name || 'Desktop';
  return {
    id: `snap_${Date.now()}`,
    name: name || `${activeName} ${now.slice(0, 19).replace('T', ' ')}`,
    created_at: now,
    updated_at: now,
    workbench_id: activeId,
    workbench_name: activeName,
    layout: { mode: state.layout },
    panels,
    apps,
  };
}

function saveWorkbenchSnapshot(name) {
  const items = loadWorkbenchSnapshots();
  const snap = buildWorkbenchSnapshot(name);
  items.unshift(snap);
  saveWorkbenchSnapshots(items.slice(0, 50));
  return snap;
}

function buildWorkbenchGroup(name) {
  const now = new Date().toISOString();
  const workbenches = (state.workbenches.list || []).map((wb) => {
    const panels = (() => {
      try {
        const raw = localStorage.getItem(workbenchPanelKeyFor(wb.id));
        return raw ? JSON.parse(raw) : [];
      } catch {
        return [];
      }
    })();
    return {
      id: wb.id,
      name: wb.name,
      created_at: wb.created_at || now,
      updated_at: wb.updated_at || now,
      panels,
    };
  });
  const apps = state.starkyApps.map((app) => {
    const copy = { ...app };
    delete copy._log;
    return copy;
  });
  return {
    id: `group_${Date.now()}`,
    name: name || `Session ${now.slice(0, 19).replace('T', ' ')}`,
    created_at: now,
    updated_at: now,
    active_id: getActiveWorkbenchId(),
    layout: { mode: state.layout },
    workbenches,
    apps,
  };
}

function saveWorkbenchGroup(name) {
  persistPanels();
  const groups = loadWorkbenchGroups();
  const group = buildWorkbenchGroup(name);
  groups.unshift(group);
  saveWorkbenchGroups(groups.slice(0, 30));
  return group;
}

function applyWorkbenchGroup(group, options = {}) {
  if (!group || !Array.isArray(group.workbenches)) return;
  if (Array.isArray(group.apps)) {
    state.starkyApps = group.apps.map((app) => ({ ...app }));
    persistStarkyApps();
  }
  const list = group.workbenches.map((wb) => ({
    id: wb.id,
    name: wb.name || 'Desktop',
    created_at: wb.created_at || group.created_at,
    updated_at: wb.updated_at || group.updated_at || group.created_at,
  }));
  state.workbenches.list = ensureExtraWorkbench(list);
  const nextActive = list.find((w) => w.id === group.active_id)?.id || list[0]?.id || '';
  state.workbenches.activeId = nextActive;
  saveWorkbenchesToStorage(state.workbenches.list, nextActive);
  for (const wb of group.workbenches) {
    try {
      const panels = Array.isArray(wb.panels) ? wb.panels : [];
      localStorage.setItem(workbenchPanelKeyFor(wb.id), JSON.stringify(panels));
    } catch {}
  }
  if (group.layout && group.layout.mode) {
    state.layout = group.layout.mode;
  }
  if (!options.skipSwitch) {
    clearWorkbenchPanels(true);
    const entries = loadSavedPanelEntries();
    if (entries.length) restorePanelsFromEntries(entries, { refreshEmbeds: true });
  }
}

function clearWorkbenchPanels(keepRuns = true) {
  const keys = Array.from(state.panels.keys());
  for (const key of keys) {
    if (keepRuns && key.startsWith('run_')) continue;
    const panel = state.panels.get(key);
    if (panel && panel.remove) panel.remove();
    state.panels.delete(key);
  }
  if (!keepRuns) {
    state.runPanels.clear();
  }
}

function restoreWorkbenchSnapshot(snapshot) {
  if (!snapshot) return;
  state.isRestoringPanels = true;
  clearWorkbenchPanels(true);
  if (Array.isArray(snapshot.apps)) {
    state.starkyApps = snapshot.apps.map((app) => ({ ...app }));
    persistStarkyApps();
  }
  if (snapshot.layout && snapshot.layout.mode) {
    state.layout = snapshot.layout.mode;
  }
  const allowed = new Set([
    'web', 'apps', 'runs', 'approvals', 'audit', 'starky', 'hummingbird',
    'plugins', 'media', 'help', 'about', 'run', 'nativeapps',
  ]);
  if (Array.isArray(snapshot.panels)) {
    for (const entry of snapshot.panels) {
      if (!entry || !entry.key) continue;
      if (entry.key === 'workspace' || entry.key === 'plugin_workspace') continue;
      if (entry.key.startsWith('builtin_')) {
        const id = entry.key.slice('builtin_'.length);
        const app = getBuiltinById(id);
        if (app) {
          const panel = createBuiltinAppPanel(app);
          applyPanelState(panel, entry.state);
          applyPanelPayload(panel, entry.key, entry.payload);
        }
        continue;
      }
      if (entry.key.startsWith('native_')) {
        if (entry.key.startsWith('native_attach_')) continue;
        const appId = entry.key.slice('native_'.length);
        const app = (state.nativeApps || []).find((a) => a.id === appId) || { id: appId, name: 'App', status: 'unknown' };
        const panel = createNativeAppPanel(app);
        applyPanelState(panel, entry.state);
        applyPanelPayload(panel, entry.key, entry.payload);
        continue;
      }
      if (entry.kind === 'app' && entry.appId) {
        const app = state.starkyApps.find((a) => a.id === entry.appId);
        if (app) {
          const panel = createAppPanel(app);
          applyPanelState(panel, entry.state);
          applyPanelPayload(panel, entry.key, entry.payload);
        }
        continue;
      }
      if (allowed.has(entry.key)) {
        const panel = showPanel(entry.key);
        applyPanelState(panel, entry.state);
        applyPanelPayload(panel, entry.key, entry.payload);
      }
    }
  }
  state.isRestoringPanels = false;
  persistPanels();
  refreshAppEmbeds();
  triggerWorkbenchTransition();
}

function restorePanelsFromEntries(items, options = {}) {
  if (!Array.isArray(items) || !items.length) return;
  state.isRestoringPanels = true;
  const allowed = new Set([
    'web', 'apps', 'runs', 'approvals', 'audit', 'starky', 'hummingbird',
    'plugins', 'media', 'help', 'about', 'workspace', 'run', 'nativeapps',
  ]);
  for (const entry of items) {
    if (!entry || !entry.key) continue;
    if (entry.key.startsWith('builtin_')) {
      const id = entry.key.slice('builtin_'.length);
      const app = getBuiltinById(id);
      if (app) {
        const panel = createBuiltinAppPanel(app);
        applyPanelState(panel, entry.state);
        applyPanelPayload(panel, entry.key, entry.payload);
      }
      continue;
    }
    if (entry.key.startsWith('native_')) {
      if (entry.key.startsWith('native_attach_')) continue;
      const appId = entry.key.slice('native_'.length);
      const app = (state.nativeApps || []).find((a) => a.id === appId) || { id: appId, name: 'App', status: 'unknown' };
      const panel = createNativeAppPanel(app);
      applyPanelState(panel, entry.state);
      applyPanelPayload(panel, entry.key, entry.payload);
      continue;
    }
    if (entry.kind === 'app' && entry.appId) {
      const app = state.starkyApps.find((a) => a.id === entry.appId);
      // Skip hidden/deprecated and transient RUNNING apps on restore
      const p = String(app?.path || '').replace(/\\/g, '/').toLowerCase();
      const isRunningWorkspace = p.includes('/starkygui_apps/running/');
      if (app && !isHiddenAppEntry(app) && !isRunningWorkspace) {
        const panel = createAppPanel(app);
        applyPanelState(panel, entry.state);
        applyPanelPayload(panel, entry.key, entry.payload);
      }
      continue;
    }
    // Legacy saved keys like 'app_<id>' without kind
    if (entry.key.startsWith('app_')) {
      const appId = entry.key.slice('app_'.length);
      const app = state.starkyApps.find((a) => a.id === appId);
      const p = String(app?.path || '').replace(/\\/g, '/').toLowerCase();
      const isRunningWorkspace = p.includes('/starkygui_apps/running/');
      if (app && !isHiddenAppEntry(app) && !isRunningWorkspace) {
        const panel = createAppPanel(app);
        applyPanelState(panel, entry.state);
        applyPanelPayload(panel, entry.key, entry.payload);
      }
      continue;
    }
    if (allowed.has(entry.key)) {
      const panel = showPanel(entry.key);
      applyPanelState(panel, entry.state);
      applyPanelPayload(panel, entry.key, entry.payload);
    }
  }
  state.isRestoringPanels = false;
  if (!options.skipPersist) persistPanels();
  if (options.refreshEmbeds) refreshAppEmbeds();
}

function restorePanels() {
  if (!state.workspace.restoreOnLaunch) {
    state.isRestoringPanels = false;
    return;
  }
  if (state.workspace.startupId) {
    const snap = loadWorkbenchSnapshots().find((s) => s.id === state.workspace.startupId);
    if (snap) {
      restoreWorkbenchSnapshot(snap);
      return;
    }
  }
  const items = loadSavedPanelEntries();
  if (!items.length) {
    state.isRestoringPanels = false;
    return;
  }
  restorePanelsFromEntries(items);
}

function restoreStartupWorkbenchGroup() {
  if (!state.workspace.restoreOnLaunch) return;
  const startupId = loadSetting(WORKBENCH_GROUP_STARTUP_KEY, '');
  if (!startupId) return;
  const groups = loadWorkbenchGroups();
  const group = groups.find((g) => g.id === startupId);
  if (!group) return;
  applyWorkbenchGroup(group, { skipSwitch: true });
}

function switchWorkbench(targetId, options = {}) {
  const nextId = String(targetId || '').trim();
  if (!nextId || nextId === getActiveWorkbenchId()) return;
  if (!options.skipPersist) {
    persistPanels();
  }
  clearWorkbenchPanels(true);
  setActiveWorkbenchId(nextId);
  const entries = loadSavedPanelEntries();
  if (entries.length) {
    restorePanelsFromEntries(entries, { refreshEmbeds: true });
  } else if (!options.skipPersist) {
    persistPanels();
  }
  state.workbenches.list = ensureExtraWorkbench(state.workbenches.list);
  saveWorkbenchesToStorage(state.workbenches.list, state.workbenches.activeId);
  window.dispatchEvent(new CustomEvent('starky:workbench-switch', { detail: { id: nextId } }));
  if (typeof options.onSwitch === 'function') options.onSwitch();
}

function getWorkbenchIndex(id) {
  return state.workbenches.list.findIndex((w) => w.id === id);
}

function switchWorkbenchByDelta(delta) {
  const list = state.workbenches.list || [];
  if (!list.length) return;
  const current = getActiveWorkbenchId();
  const idx = getWorkbenchIndex(current);
  if (idx < 0) return;
  const nextIdx = (idx + delta + list.length) % list.length;
  const nextId = list[nextIdx]?.id;
  if (nextId) switchWorkbench(nextId);
}

function deleteWorkbenchById(id) {
  const list = state.workbenches.list || [];
  if (list.length <= 1) return;
  const targetIdx = list.findIndex((w) => w.id === id);
  if (targetIdx < 0) return;
  const remaining = list.filter((w) => w.id !== id);
  state.workbenches.list = remaining;
  saveWorkbenchesToStorage(state.workbenches.list, state.workbenches.activeId);
  try {
    localStorage.removeItem(workbenchPanelKeyFor(id));
    localStorage.removeItem(workbenchSnapshotKeyFor(id));
  } catch {}
  if (getActiveWorkbenchId() === id) {
    const next = remaining[targetIdx] || remaining[targetIdx - 1] || remaining[0];
    if (next) switchWorkbench(next.id, { skipPersist: true });
  }
  state.workbenches.list = ensureExtraWorkbench(remaining);
  saveWorkbenchesToStorage(state.workbenches.list, state.workbenches.activeId);
}

function registerBuiltInPanelStates() {
  registerPanelState('web', {
    getState(panel) {
      const input = panel.querySelector('#webUrl');
      const frame = panel.querySelector('#webFrame');
      return {
        url: frame?.src || '',
        input: input?.value || '',
      };
    },
    restoreState(panel, payload) {
      if (!payload) return;
      const input = panel.querySelector('#webUrl');
      const frame = panel.querySelector('#webFrame');
      if (input && payload.input) input.value = payload.input;
      if (frame && payload.url) frame.src = payload.url;
    },
  });
}

function updateSmartSearch() {
  if (!smartSearch) return;
  const q = (missionInput.value || '').trim().toLowerCase();
  if (!q) {
    smartSearch.classList.add('hidden');
    smartSearch.innerHTML = '';
    return;
  }
  const builtinMatches = BUILTIN_APPS.filter((app) => app.name.toLowerCase().includes(q));
  const generatedMatches = state.starkyApps.filter((app) => app.name.toLowerCase().includes(q));
  const matches = [...builtinMatches, ...generatedMatches].slice(0, 5);
  if (!matches.length) {
    smartSearch.classList.add('hidden');
    smartSearch.innerHTML = '';
    return;
  }
  smartSearch.innerHTML = '';
  for (const app of matches) {
    const btn = document.createElement('button');
    btn.textContent = `Open ${app.name}`;
    btn.addEventListener('click', () => {
      if (app.url) {
        openBuiltinApp(app);
      } else {
        openAppInStarky(app);
      }
      smartSearch.classList.add('hidden');
      smartSearch.innerHTML = '';
    });
    smartSearch.appendChild(btn);
  }
  smartSearch.classList.remove('hidden');
}

function openBuiltinApp(app) {
  if (!app || !app.url) return;
  const key = `builtin_${app.id}`;
  let panel = state.panels.get(key);
  if (!panel) {
    panel = createBuiltinAppPanel(app);
  } else {
    panel.style.display = '';
  }
  triggerWorkbenchTransition();
}

const approvalState = {
  queue: [],
  current: null,
  sessionAllow: new Set(),
  autoApprove: false,
};

function allowKey(e) {
  return `${e.cmd_str}|${e.cwd}`;
}

function getAlwaysAllow() {
  try {
    return new Set(JSON.parse(localStorage.getItem('starkygui.alwaysAllow') || '[]'));
  } catch {
    return new Set();
  }
}

function saveAlwaysAllow(set) {
  localStorage.setItem('starkygui.alwaysAllow', JSON.stringify(Array.from(set)));
}

function enqueueApproval(e) {
  if (approvalState.autoApprove) {
    fetch(`${state.bridge.url}/v1/approve_decision`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${state.bridge.token}` },
      body: JSON.stringify({ id: e.id, allow: true })
    });
    return;
  }
  approvalState.queue.push(e);
  showNextApproval();
}

function showNextApproval() {
  if (approvalState.current || !approvalState.queue.length) return;
  approvalState.current = approvalState.queue.shift();
  const e = approvalState.current;
  approvalCmd.textContent = `Command: ${e.cmd_str || '—'}`;
  approvalCwd.textContent = `CWD: ${e.cwd || '—'}`;
  approvalRisk.textContent = `Risk: ${e.risk || 'medium'}`;
  approvalOverlay.classList.remove('hidden');
}

async function resolveApproval(mode) {
  if (!approvalState.current) return;
  const e = approvalState.current;
  const key = allowKey(e);
  let allow = false;
  if (mode === 'once') allow = true;
  if (mode === 'session') { approvalState.sessionAllow.add(key); allow = true; }
  if (mode === 'always') {
    const always = getAlwaysAllow();
    always.add(key);
    saveAlwaysAllow(always);
    allow = true;
  }
  await fetch(`${state.bridge.url}/v1/approve_decision`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${state.bridge.token}` },
    body: JSON.stringify({ id: e.id, allow: !!allow })
  });
  approvalState.current = null;
  approvalOverlay.classList.add('hidden');
  showNextApproval();
}

approveOnce.addEventListener('click', () => resolveApproval('once'));
approveSession.addEventListener('click', () => resolveApproval('session'));
approveAlways.addEventListener('click', () => resolveApproval('always'));
approveDeny.addEventListener('click', () => resolveApproval('deny'));

function startPolling(runId, view) {
  if (!runId) return;
  if (state.pollers.has(runId)) return;
  let nextIdx = 0;
  let delay = POLL_BASE_DELAY_MS;
  let stopped = false;

  const poll = async () => {
    if (stopped || !runId || !state.bridge.url || !state.bridge.token) return;
    try {
      const res = await fetch(`${state.bridge.url}/v1/runs/${runId}/events?since=${nextIdx}`, {
        headers: { Authorization: `Bearer ${state.bridge.token}` }
      });
    if (!res.ok) throw new Error(`Bridge error: ${res.status} (${res.url})`);
      const obj = await res.json();
      nextIdx = obj.next || nextIdx;
      const events = obj.events || [];
      if (events.length) {
        handleEvents(events, view, runId);
      }
      delay = POLL_BASE_DELAY_MS;
    } catch (err) {
      showError(err);
      delay = Math.min(POLL_MAX_DELAY_MS, Math.round(delay * POLL_BACKOFF));
    } finally {
      if (!stopped) {
        const timer = setTimeout(poll, delay);
        state.pollers.set(runId, { stop: () => { stopped = true; clearTimeout(timer); } });
      }
    }
  };
  const timer = setTimeout(poll, delay);
  state.pollers.set(runId, { stop: () => { stopped = true; clearTimeout(timer); } });
}

function handleEvents(events, view, runId) {
  if (!view) return;
  for (const e of events) {
    if (e.type === 'approval_request') {
      const approvalMsg = `Approval requested (${e.risk || 'medium'}): ${e.cmd_str || ''}`.trim();
      recordLogEntry({
        ts: e.timestamp,
        runId: e.run_id || runId,
        stage: 'approval',
        level: 'warn',
        message: approvalMsg,
      });
      const key = allowKey(e);
      const always = getAlwaysAllow();
      if (always.has(key) || approvalState.sessionAllow.has(key)) {
        fetch(`${state.bridge.url}/v1/approve_decision`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${state.bridge.token}` },
          body: JSON.stringify({ id: e.id, allow: true })
        });
      } else {
        enqueueApproval(e);
      }
      continue;
    }
    if (e.stage === 'log') {
      recordLogEntry({
        ts: e.timestamp,
        runId,
        stage: e.stage,
        level: 'info',
        message: e.message || '',
      });
      handleStarkyAppReady(e.message || '');
      handleStarkyAppOpen(e.message || '');
      handleStarkyBrowser(e.message || '');
      const uiAction = handleStarkyUiAction(e.message || '');
      if (uiAction) recordSparrowAction(runId, uiAction);
      handleStarkyCliRequest(e.message || '');
      appendLog(view, 'console', `${e.message || ''}`);
      updatePlanFromLog(view, e.message || '');
    } else if (e.stage && STAGE_ALIASES[e.stage]) {
      const alias = STAGE_ALIASES[e.stage];
      if (alias === 'working') {
        updatePipeline(view, 'queued', 'complete');
        updatePipeline(view, 'working', 'active');
      }
      if (alias === 'done') {
        updatePipeline(view, 'working', 'complete');
        updatePipeline(view, 'done', 'complete');
      }
      if (e.message) {
        recordLogEntry({
          ts: e.timestamp,
          runId,
          stage: e.stage,
          level: 'info',
          message: e.message,
        });
        appendLog(view, 'outputs', `[${e.timestamp}] ${e.stage}: ${e.message}`);
      }
      if (e.stage === 'start') {
        startRunTimer(view, e.timestamp);
      }
      if (e.stage === 'end' && state.pollers.has(runId)) {
        view.runDone = true;
        clearRunViewTimer(runId);
        const poller = state.pollers.get(runId);
        if (poller && poller.stop) poller.stop();
        state.pollers.delete(runId);
        stopRunTimer(view, e.timestamp);
        queueSparrowTrainerReview(runId);
        // Ensure newly generated apps appear even if STARKY_APP_READY wasn't captured
        try { reloadSavedAppsRegistry().then(() => refreshAppEmbeds()).catch(() => {}); } catch {}
        // If this looked like appgen and no new app appeared, auto-refresh plugin state for Starky
        const meta = state.runMeta.get(runId);
        const noChange = meta && state.starkyApps.length <= (meta.registryBefore || 0);
        if (meta && meta.likelyAppGen && noChange) {
          appendLog(view, 'console', 'No app appeared. Refreshing Starky AppGen plugin…');
          if (!state._triedEnableAppGen) {
            state._triedEnableAppGen = true;
            submitRun('/plugins reload', { controller: 'classic', ui_target: 'starky', ui_panel: 'auto' });
            submitRun('/plugins enable orchy_app_gen', { controller: 'classic', ui_target: 'starky', ui_panel: 'auto' });
            // Re-read the registry after plugin refresh
            reloadSavedAppsRegistry().then(() => refreshAppEmbeds());
          } else {
            submitRun('/plugins list --about', { controller: 'classic', ui_target: 'starky', ui_panel: 'auto' });
          }
        }
      }
    } else if (e.stage === 'error') {
      recordStatus(`Error: ${e.message}`, 'error');
      recordLogEntry({
        ts: e.timestamp,
        runId,
        stage: e.stage,
        level: 'error',
        message: e.message || '',
      });
      appendLog(view, 'outputs', `❌ ${e.message}`);
      updatePipeline(view, 'working', 'error');
      view.runDone = true;
      clearRunViewTimer(runId);
      queueSparrowTrainerReview(runId);
    }
  }
}

function startRunTimer(view, timestamp) {
  if (!view?.runTimer) return;
  stopRunTimer(view);
  const start = timestamp ? Date.parse(timestamp) : Date.now();
  view.timerStart = Number.isFinite(start) ? start : Date.now();
  const tick = () => {
    const delta = Math.max(0, Date.now() - view.timerStart);
    const secs = Math.floor(delta / 1000);
    const mm = String(Math.floor(secs / 60)).padStart(2, '0');
    const ss = String(secs % 60).padStart(2, '0');
    view.runTimer.textContent = `${mm}:${ss}`;
  };
  tick();
  view.timerId = setInterval(tick, 1000);
}

function stopRunTimer(view, timestamp) {
  if (!view?.runTimer) return;
  if (view.timerId) {
    clearInterval(view.timerId);
    view.timerId = null;
  }
  if (timestamp && view.timerStart) {
    const end = Date.parse(timestamp);
    if (Number.isFinite(end)) {
      const delta = Math.max(0, end - view.timerStart);
      const secs = Math.floor(delta / 1000);
      const mm = String(Math.floor(secs / 60)).padStart(2, '0');
      const ss = String(secs % 60).padStart(2, '0');
      view.runTimer.textContent = `${mm}:${ss}`;
    }
  }
}

function createRunPanel(runId, prompt) {
  const content = document.getElementById('runPanelTemplate').content.firstElementChild.cloneNode(true);
  const view = setupRunPanel(content, prompt);
  const panel = createPanel(`Run view — ${runId}`, content);
  panel.dataset.panelKey = `run_${runId}`;
  view.panel = panel;
  view.runDone = false;
  panel.style.left = '80px';
  panel.style.top = '80px';
  panel.style.width = '560px';
  panel.style.height = '460px';
  if (!state.runViewAutoOpen) {
    panel.style.display = 'none';
  }
  canvas.appendChild(panel);
  state.panels.set(`run_${runId}`, panel);
  state.runPanels.set(runId, panel);
  const closeBtn = panel.querySelector('.panel-close');
  closeBtn.addEventListener('click', () => {
    clearRunViewTimer(runId);
    const poller = state.pollers.get(runId);
    if (poller && poller.stop) poller.stop();
    state.pollers.delete(runId);
    state.runPanels.delete(runId);
    state.panels.delete(`run_${runId}`);
  });
  if (!state.isRestoringPanels && state.runViewAutoOpen) {
    autoArrange(state.layout);
    persistPanels();
  }
  return view;
}

function scheduleRunView(runId, view) {
  if (!view?.panel || !runId) return;
  if (!state.runViewAutoOpen) {
    view.panel.style.display = 'none';
    return;
  }
  view.panel.style.display = 'none';
  const timer = setTimeout(() => {
    state.runViewTimers.delete(runId);
    if (view.runDone) return;
    view.panel.style.display = '';
    autoArrange(state.layout);
  }, RUN_VIEW_DELAY_MS);
  state.runViewTimers.set(runId, timer);
}

function clearRunViewTimer(runId) {
  const timer = state.runViewTimers.get(runId);
  if (timer) clearTimeout(timer);
  state.runViewTimers.delete(runId);
}

function layoutLockedNativePanels() {
  const locked = Array.from(state.panels.values()).filter((p) => (
    p && p.dataset.locked === 'true' && String(p.dataset.panelKey || '').startsWith('native_')
  ));
  if (!locked.length) return;
  locked.forEach((p) => {
    const key = p.dataset.panelKey || '';
    const zoneId = getAssignedZone(key);
    if (zoneId) placeNativePanelInZone(p, zoneId);
    scheduleNativePanelSyncByPanel(p);
  });
}

function autoArrange(mode) {
  if (state.isRestoringPanels) return;
  state.layout = mode;
  const panels = Array.from(state.panels.values());
  if (!panels.length) return;
  layoutLockedNativePanels();
  const lockedPanels = panels.filter((p) => p?.dataset?.locked === 'true');
  const freePanels = panels.filter((p) => p?.dataset?.locked !== 'true');
  if (!freePanels.length) return;
  const rect = canvas.getBoundingClientRect();
  const pad = 20;
  let w = rect.width - pad * 2;
  let h = rect.height - pad * 2;
  let x0 = pad;
  let y0 = pad;

  if (lockedPanels.length) {
    const maxRight = Math.max(...lockedPanels.map((p) => p.offsetLeft + p.offsetWidth));
    const minLeft = Math.min(...lockedPanels.map((p) => p.offsetLeft));
    const rightSpace = rect.width - pad - (maxRight + 16);
    const leftSpace = (minLeft - pad - 16);
    if (rightSpace >= leftSpace && rightSpace > 200) {
      x0 = Math.max(pad, maxRight + 16);
      w = Math.max(200, rect.width - x0 - pad);
    } else if (leftSpace > 200) {
      x0 = pad;
      w = Math.max(200, minLeft - pad - 16);
    }
  }

  const usePerDisplay = (state.settings.displayMode !== 'span') && Array.isArray(state.monitorRegions) && state.monitorRegions.length > 1;
  const regions = usePerDisplay
    ? state.monitorRegions
    : [{ id: 'canvas', x: x0, y: y0, w, h }];

  if (regions.length > 1) {
    // Distribute panels across monitor regions to avoid cross-monitor mess.
    const buckets = regions.map(() => []);
    freePanels.forEach((p, i) => {
      buckets[i % regions.length].push(p);
    });
    buckets.forEach((bucket, idx) => {
      const r = regions[idx];
      if (!bucket.length) return;
      const rx = r.x + pad;
      const ry = r.y + pad;
      const rw = Math.max(200, r.w - pad * 2);
      const rh = Math.max(200, r.h - pad * 2);
      if (mode === 'side' && bucket.length >= 2) {
        const half = (rw - 16) / 2;
        bucket.slice(0, 2).forEach((p, j) => {
          p.style.left = `${rx + j * (half + 16)}px`;
          p.style.top = `${ry}px`;
          p.style.width = `${half}px`;
          p.style.height = `${rh}px`;
        });
        return;
      }
      if (mode === 'stack') {
        const height = rh / bucket.length;
        bucket.forEach((p, j) => {
          p.style.left = `${rx}px`;
          p.style.top = `${ry + j * height}px`;
          p.style.width = `${rw}px`;
          p.style.height = `${height - 8}px`;
        });
        return;
      }
      if (bucket.length === 1) {
        bucket[0].style.left = `${rx + rw * 0.16}px`;
        bucket[0].style.top = `${ry + rh * 0.16}px`;
        bucket[0].style.width = `${rw * 0.68}px`;
        bucket[0].style.height = `${rh * 0.68}px`;
        return;
      }
      const cols = bucket.length <= 4 ? 2 : Math.ceil(Math.sqrt(bucket.length));
      const rows = Math.ceil(bucket.length / cols);
      const cellW = rw / cols;
      const cellH = rh / rows;
      bucket.forEach((p, j) => {
        const rr = Math.floor(j / cols);
        const cc = j % cols;
        p.style.left = `${rx + cc * cellW}px`;
        p.style.top = `${ry + rr * cellH}px`;
        p.style.width = `${cellW - 8}px`;
        p.style.height = `${cellH - 8}px`;
      });
    });
    persistPanels();
    scheduleWebPanelSync();
    if (gridState.enabled) scheduleGridOverlay();
    return;
  }

  if (mode === 'side' && freePanels.length >= 2) {
    const half = (w - 16) / 2;
    freePanels.slice(0, 2).forEach((p, idx) => {
      p.style.left = `${x0 + idx * (half + 16)}px`;
      p.style.top = `${y0}px`;
      p.style.width = `${half}px`;
      p.style.height = `${h}px`;
    });
    return;
  }
  if (mode === 'stack') {
    const height = h / freePanels.length;
    freePanels.forEach((p, idx) => {
      p.style.left = `${x0}px`;
      p.style.top = `${y0 + idx * height}px`;
      p.style.width = `${w}px`;
      p.style.height = `${height - 8}px`;
    });
    return;
  }
  if (freePanels.length === 1) {
    freePanels[0].style.left = `${x0 + w * 0.16}px`;
    freePanels[0].style.top = `${y0 + h * 0.16}px`;
    freePanels[0].style.width = `${w * 0.68}px`;
    freePanels[0].style.height = `${h * 0.68}px`;
    return;
  }
  const cols = freePanels.length <= 4 ? 2 : Math.ceil(Math.sqrt(freePanels.length));
  const rows = Math.ceil(freePanels.length / cols);
  const cellW = w / cols;
  const cellH = h / rows;
  freePanels.forEach((p, i) => {
    const r = Math.floor(i / cols);
    const c = i % cols;
    p.style.left = `${x0 + c * cellW}px`;
    p.style.top = `${y0 + r * cellH}px`;
    p.style.width = `${cellW - 8}px`;
    p.style.height = `${cellH - 8}px`;
  });
  persistPanels();
  scheduleWebPanelSync();
  if (gridState.enabled) scheduleGridOverlay();
}

loadSparrowTrainerState();
loadRunViewState();
setStatus('Loading…');
registerBuiltInPanelStates();
restoreStarkyApps();
initWorkbenches();
restoreStartupWorkbenchGroup();
restorePanels();
layoutLockedNativePanels();
loadStarkyPlugins();
startScreensaverWatcher();
startNativeAttachMonitor();
ensureBridgeReady();
healthCheck();
window.addEventListener('resize', () => {
  computeNativeZones();
  layoutLockedNativePanels();
  scheduleWebPanelSync();
  if (gridState.enabled) scheduleGridOverlay();
});

async function loadStarkyPlugins() {
  try {
    const res = await fetch('/starkyplugins/index.json', { cache: 'no-store' });
    if (!res.ok) return;
    const index = await res.json();
    const plugins = index.plugins || [];
    for (const entry of plugins) {
      const base = `/starkyplugins/${entry.path}`;
      const metaRes = await fetch(`${base}/plugin.json`, { cache: 'no-store' });
      if (!metaRes.ok) continue;
      const meta = await metaRes.json();
      state.starkyPlugins.push(meta);
      if (meta.style) {
        const link = document.createElement('link');
        link.rel = 'stylesheet';
        link.href = `${base}/${meta.style}`;
        document.head.appendChild(link);
        state.starkyPluginAssets.push(link);
      }
      if (meta.entry) {
        const script = document.createElement('script');
        script.src = `${base}/${meta.entry}`;
        document.body.appendChild(script);
        state.starkyPluginAssets.push(script);
      }
    }
    setTimeout(() => {
      const clock = window.Starky?.plugins?.find?.((p) => p.id === 'sample_clock');
      if (clock && typeof clock.onLoad === 'function' && !clock._opened) {
        clock._opened = true;
        clock.onLoad();
      }
    }, 0);
  } catch {}
}

async function reloadStarkyPlugins() {
  state.starkyPlugins = [];
  for (const el of state.starkyPluginAssets) {
    if (el && el.remove) el.remove();
  }
  state.starkyPluginAssets = [];
  if (window.Starky && window.Starky.resetPlugins) {
    window.Starky.resetPlugins();
  }
  await loadStarkyPlugins();
}
  const screenLabel = (scr, fallbackIdx) => {
    if (!scr) return `Screen ${fallbackIdx + 1}`;
    const name = scr.name || `Screen ${fallbackIdx + 1}`;
    const g = scr.geometry || {};
    const wh = (Number.isFinite(g.w) && Number.isFinite(g.h)) ? ` ${g.w}x${g.h}` : '';
    return `${name}${wh}`;
  };

  const loadScreens = async () => {
    if (!displayScreen) return [];
    displayScreen.innerHTML = '';
    const fallback = document.createElement('option');
    fallback.value = 'primary';
    fallback.textContent = 'Primary monitor';
    displayScreen.appendChild(fallback);
    if (!(state.host && state.host.list_displays)) return [];
    try {
      const raw = await hostCall('list_displays');
      const screens = typeof raw === 'string' ? JSON.parse(raw) : raw;
      if (Array.isArray(screens)) {
        screens.forEach((scr, idx) => {
          const opt = document.createElement('option');
          opt.value = String(scr.name ?? scr.index ?? idx);
          opt.textContent = screenLabel(scr, idx);
          displayScreen.appendChild(opt);
        });
      }
      return Array.isArray(screens) ? screens : [];
    } catch {
      return [];
    }
  };
