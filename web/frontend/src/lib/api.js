const BASE = import.meta.env.VITE_API_BASE || '';

async function request(path, options = {}) {
  const response = await fetch(`${BASE}${path}`, options);
  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`;
    let body = null;
    try {
      body = await response.json();
      if (body && body.detail) detail = body.detail;
    } catch {
      /* keep status text */
    }
    const error = new Error(detail);
    error.status = response.status;
    error.body = body;
    throw error;
  }
  if (response.status === 204) return null;
  return response.json();
}

function json(method, data) {
  return {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(data),
  };
}

export const api = {
  // Health
  health: () => request('/api/health'),

  // Workspace
  getWorkspace: () => request('/api/workspace'),
  updateWorkspace: (data) => request('/api/workspace', json('PUT', data)),

  // Host games
  listGames: () => request('/api/games'),
  getGame: (name) => request(`/api/games/${encodeURIComponent(name)}`),
  createGame: (data) => request('/api/games', json('POST', data)),
  deleteGame: (name) =>
    request(`/api/games/${encodeURIComponent(name)}?confirm=true`, {
      method: 'DELETE',
    }),
  prepareTurn: (name) =>
    request(`/api/games/${encodeURIComponent(name)}/prepare`, { method: 'POST' }),
  gameClients: (name) =>
    request(`/api/games/${encodeURIComponent(name)}/clients`),
  runTurns: (name, turns, confirmMissing = false, options = {}) =>
    request(
      `/api/games/${encodeURIComponent(name)}/run`,
      json('POST', { turns, confirm_missing: confirmMissing, ...options })
    ),
  uploadTrn: (name, race, file) => {
    const form = new FormData();
    form.append('file', file);
    return request(
      `/api/games/${encodeURIComponent(name)}/players/${race}/trn`,
      { method: 'POST', body: form }
    );
  },
  bundleUrl: (name, race) =>
    `${BASE}/api/games/${encodeURIComponent(name)}/players/${race}/bundle`,

  // Backups
  createBackup: (name) =>
    request(`/api/games/${encodeURIComponent(name)}/backup`, { method: 'POST' }),
  listBackups: (name) =>
    request(`/api/games/${encodeURIComponent(name)}/backups`),
  restoreBackup: (name, backup) =>
    request(
      `/api/games/${encodeURIComponent(name)}/restore`,
      json('POST', { backup })
    ),

  // Clients
  listClients: () => request('/api/clients'),
  clientDetail: (path) =>
    request(`/api/clients/detail?path=${encodeURIComponent(path)}`),
  linkClient: (data) => request('/api/clients/link', json('POST', data)),
  unlinkClient: (path) => request('/api/clients/unlink', json('POST', { path })),
  deleteClient: (path) =>
    request(
      `/api/clients?path=${encodeURIComponent(path)}&confirm=true`,
      { method: 'DELETE' }
    ),
  autodetectClient: (path) =>
    request('/api/clients/autodetect', json('POST', { path })),
  launchClient: (path, dryRun = false, options = {}) =>
    request('/api/clients/launch', json('POST', { path, dry_run: dryRun, ...options })),
  installTrn: (path) => request('/api/clients/install-trn', json('POST', { path })),
  deployClient: (data) => request('/api/clients/deploy', json('POST', data)),

  // Viewer
  viewerDirs: (path) =>
    request('/api/viewer/dirs' + (path ? `?path=${encodeURIComponent(path)}` : '')),
  viewerDatabases: (path, maxDepth) => {
    const params = new URLSearchParams();
    if (path) params.set('path', path);
    if (maxDepth) params.set('max_depth', String(maxDepth));
    const query = params.toString();
    return request('/api/viewer/databases' + (query ? `?${query}` : ''));
  },
  viewerReport: (path, root) =>
    request(
      `/api/viewer/report?path=${encodeURIComponent(path)}` +
        (root ? `&root=${encodeURIComponent(root)}` : '')
    ),
  viewerDatabaseDetails: (path, race) => {
    const params = new URLSearchParams();
    params.set('path', path);
    if (race) params.set('race', String(race));
    return request(`/api/viewer/database?${params.toString()}`);
  },
  viewerLogs: (path, race) =>
    request(
      `/api/viewer/logs?path=${encodeURIComponent(path)}` +
        (race ? `&race=${encodeURIComponent(race)}` : '')
    ),
  viewerLog: (path) =>
    request(`/api/viewer/log?path=${encodeURIComponent(path)}`),
  viewerMiniStand: (path) =>
    request(
      '/api/viewer/mini-stand' +
        (path ? `?path=${encodeURIComponent(path)}` : '')
    ),
  viewerOrchestrator: (path, race) =>
    request(
      `/api/viewer/orchestrator?path=${encodeURIComponent(path)}` +
        (race ? `&race=${encodeURIComponent(race)}` : '')
    ),
  viewerLaunch: (path, race, dryRun = false) =>
    request(
      '/api/viewer/launch',
      json('POST', { path, race, dry_run: dryRun })
    ),

  // Ship lists
  shiplists: () => request('/api/shiplists'),

  // Universe master
  createUniverse: (data) => request('/api/master', json('POST', data)),
  getMasterSettings: () => request('/api/master/settings'),
  saveMasterSettings: (data) => request('/api/master/settings', json('PUT', data)),

  // Map generator
  mapTypes: () => request('/api/map/types'),
  mapList: () => request('/api/map/list'),
  mapThumbnailUrl: (path) =>
    '/api/map/thumbnail?path=' + encodeURIComponent(path),
  mapPoints: (path) => request('/api/map/points?path=' + encodeURIComponent(path)),
  previewMap: (data) => request('/api/map/preview', json('POST', data)),
  generateMap: (data) => request('/api/map/generate', json('POST', data)),
  applyMap: (data) => request('/api/map/apply', json('POST', data)),
};
