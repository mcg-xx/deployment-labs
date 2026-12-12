'use strict';

const lab = {
  name: 'Keycloak',
  overview: 'Deployment overview',
  firstDeployment: 'Keycloak deployment',
  exampleVersion: '26.8.2',
  catalogMessage: 'Checking Quay for compatible Keycloak releases…',
  releaseRange: () => '26.x from 26.4.0',
  setupHint: () => 'Choose Identity lab for all four exercises. A walkthrough opens its workflow first.',
  defaultSetup: { id: 'identity', label: 'Identity lab', components: 'Keycloak + demo apps and reports API', description: 'All four workflows in one deployment', minMajor: 26, features: ['apps'] },
  account: 'admin',
  passwordKey: 'KC_BOOTSTRAP_ADMIN_PASSWORD',
  primaryLink: '#keycloak-link',
  oneShotServices: [],
  componentHints: { apps: 'Interactive sign-ins and access checks' },
  imageNames: { keycloak: 'Keycloak', 'keycloak-demo': 'Demo apps and reports API' },
  pages: { workflows: ['workflows', 'Workflows', 'Identity workflows', 'Follow a sign-in or service request from Keycloak to the final access decision.'] },
  showPage: showWorkflowPage,
  updateControls: updateWorkflowControls,
  onRefresh: refreshEvents,
};

function componentIssue(id, setup, installedVersion) {
  if (id === 'apps' && installedVersion && !state.status.deployment.features.includes(id)
      && !readyContainer('keycloak')) return 'Start Keycloak and wait for a healthy status to add Demo apps.';
  return '';
}

function readyContainer(service) {
  return state.status.containers.find(item => item.service === service && item.state === 'running' && item.health === 'healthy');
}

function containerLogo(container) {
  if (container.service === 'reports') return 'icons/reports.svg';
  return container.image.includes('keycloak-demo') ? 'icons/demo.svg' : 'icons/keycloak.svg';
}

function serviceLink(container) {
  const match = /^http:\/\/127\.0\.0\.1:([1-9]\d{0,4})(\/admin\/|\/)$/.exec(container.serviceUrl || '');
  if (!match || Number(match[1]) > 65535) return null;
  if (container.service === 'keycloak' && match[2] === '/admin/') {
    return { url: container.serviceUrl, label: 'Admin console', name: 'Keycloak admin console', primary: true };
  }
  if (container.service === 'demo' && match[2] === '/') {
    return { url: container.serviceUrl, label: 'Demo apps', name: 'demo apps', primary: false };
  }
  return null;
}

const view = { page: null, target: null, flow: null, events: [], pending: null, rendered: null };

function showWorkflowPage(page) {
  view.page = page;
  if (page !== 'workflows') return;
  updateWorkflowControls();
  refreshEvents();
}

function selectWorkflow(id) {
  const flow = state.config.workflows[id];
  view.flow = id;
  for (const button of $('#flow-picker').children) button.setAttribute('aria-pressed', String(button.value === id));
  $('#flow-title').textContent = flow.title;
  $('#flow-description').textContent = flow.description;
  $('#flow-success').textContent = flow.success;
  $('#sequence-image').alt = flow.title + ' message sequence';
  $('#sequence-link').href = $('#sequence-image').src = 'architectures/' + id + '.svg';
  $('#flow-steps').replaceChildren(...flow.steps.map(instruction => {
    const step = document.createElement('li');
    step.textContent = instruction;
    return step;
  }));
  $('#flow-accounts').hidden = id === 'oauth2';
  $('#flow-machine').hidden = id !== 'oauth2';
  $('#flow-launch').textContent = flow.launch + ' ↗';
  view.rendered = null;
  renderEvents();
}

function initializeWorkflows() {
  for (const [id, flow] of Object.entries(state.config.workflows)) {
    const button = document.createElement('button');
    button.type = 'button';
    button.value = id;
    button.textContent = flow.label;
    button.addEventListener('click', () => {
      selectWorkflow(id);
      updateWorkflowControls();
    });
    $('#flow-picker').append(button);
  }
  for (const account of ['alice', 'bob']) {
    const button = $('#copy-' + account);
    button.addEventListener('click', () => copyPassword(button, account, 'LAB_' + account.toUpperCase() + '_PASSWORD', 'api/demo-password', { account }));
  }
  $('#event-range').addEventListener('change', renderEvents);
  $('#event-source').addEventListener('change', renderEvents);
  $('#refresh-events').addEventListener('click', refreshEvents);
  $('#export-events').addEventListener('click', exportEvents);
  document.addEventListener('visibilitychange', refreshEvents);
}

function updateWorkflowControls() {
  if (view.page !== 'workflows' || !state.config || !state.status) return;
  const { deployment, docker, instanceId } = state.status;
  if (!view.flow) initializeWorkflows();
  const target = JSON.stringify([instanceId, deployment.workdir, deployment.exists]);
  if (target !== view.target) {
    Object.assign(view, { target, events: [], pending: null, realm: null });
    $('#event-error').hidden = true;
    $('#event-updated').textContent = '';
    $('#event-range').value = 'latest';
    $('#event-source').value = '';
    selectWorkflow(Object.hasOwn(state.config.workflows, deployment.setup) ? deployment.setup : 'oidc');
  }
  const labExists = deployment.exists && deployment.realm;
  $('#workflow-realm').textContent = deployment.realm || 'Training realm';
  $('#workflow-deployment').textContent = deployment.exists ? 'Keycloak ' + (deployment.version || '') + ' · ' + deployment.workdir : 'No deployment selected';
  const demo = readyContainer('demo');
  const app = demo && serviceLink(demo);
  const reason = !state.connected ? 'The dashboard is disconnected.' : !docker.available ? 'Docker is unavailable.'
    : busy() ? 'Wait for the current deployment action to finish.'
    : !deployment.exists ? 'Create an Identity lab on Overview to run these exercises.'
    : deployment.incomplete || (!deployment.features.includes('apps') ? 'Add Demo apps to this lab on Overview.'
      : !app || !readyContainer('keycloak') || !readyContainer('reports') ? 'Start all three containers on Overview and wait for them to become healthy.' : '');
  $('#flow-unavailable').textContent = reason;
  $('#flow-unavailable').hidden = !reason;
  $('#flow-return').hidden = Boolean(reason);
  for (const account of ['alice', 'bob']) $('#copy-' + account).disabled = Boolean(reason || state.copyingPassword);
  for (const [id, path, visible] of [['launch', view.flow, true], ['second', 'sso/b', view.flow === 'sso'], ['signout', 'logout', view.flow !== 'oauth2']]) {
    const link = $('#flow-' + id);
    link.hidden = Boolean(reason || !visible);
    if (link.hidden) link.removeAttribute('href');
    else link.href = app.url + path;
  }
  $('#refresh-events').disabled = Boolean(!state.connected || !docker.available || !labExists || view.pending);
}

async function refreshEvents() {
  if (view.page !== 'workflows' || !state.status || $('#refresh-events').disabled || view.pending || document.hidden) return;
  const target = view.target;
  const workdir = activeWorkdir();
  view.pending = target;
  updateWorkflowControls();
  try {
    const result = await api('api/events', { workdir });
    if (view.target !== target || result.workdir !== activeWorkdir()) return;
    view.events = result.events;
    view.realm = result.realm;
    $('#event-error').hidden = true;
    $('#event-updated').textContent = 'Last checked ' + new Date().toLocaleTimeString([], { hour12: false }) + ' · Up to 300 recent events · Local time';
    renderEvents();
  } catch (error) {
    if (view.target !== target) return;
    $('#event-error').hidden = false;
    $('#event-error').textContent = 'Could not refresh events. ' + error.message;
  } finally {
    if (view.pending === target) view.pending = null;
    updateWorkflowControls();
  }
}

function latestRun(events) {
  // A silent request to App B is the second half of the same SSO exercise.
  const start = events.findLastIndex(item => ['CODE_REQUEST', 'AUTHN_REQUEST', 'SERVICE_REQUEST'].includes(item.event));
  const silent = events.findLastIndex(item => item.event === 'SILENT_REQUEST');
  const end = events.findLastIndex(item => item.event === 'LOGOUT');
  if (silent > Math.max(end, start) && (end > start || start < 0)) return events.slice(silent);
  return events.slice(Math.max(0, start));
}

function summarize(events) {
  const index = events.findLastIndex(item => item.stage !== 'Authorization');
  const identity = events[index];
  const checks = events.slice(index + 1);
  const decisions = checks.filter(item => item.event === 'ACCESS_CHECK');
  const apiError = checks.some(item => item.event === 'API_ERROR');
  let authentication = 'Waiting for sign-in';
  if (identity?.event === 'SESSION_REUSED') authentication = 'Same session verified in App B';
  else if (identity?.outcome === 'Verified') authentication = (identity.subject || identity.client) + ' verified';
  else if (identity?.outcome === 'Failed') authentication = 'Failed · ' + (identity.details.error || identity.event);
  else if (identity?.event === 'LOGOUT') authentication = 'Signed out';
  else if (identity?.outcome === 'Success') authentication = 'Keycloak accepted · awaiting app verification';
  else if (identity?.outcome === 'Started') authentication = 'Request in progress';
  const authorization = apiError ? 'Reports API unavailable' : decisions.map(item => {
    const { status, action } = item.details;
    const label = status === 401 ? 'No token' : action === 'read' ? 'Read' : 'Publish';
    return label + ' ' + status;
  }).join(' · ') || 'No decision observed';
  return { authentication, authorization };
}

function eventNode(item) {
  const li = document.createElement('li');
  const details = document.createElement('details');
  const summary = document.createElement('summary');
  const time = document.createElement('time');
  time.dateTime = item.time;
  time.textContent = new Date(item.time).toLocaleTimeString([], { hour12: false }) + '.' + item.time.slice(20, 23);
  const name = document.createElement('strong');
  name.textContent = item.event;
  const outcome = document.createElement('span');
  const tone = { Allowed: 'success', Verified: 'success', Success: 'success', Failed: 'danger', Unauthorized: 'warning', Denied: 'warning' };
  outcome.className = 'badge ' + (tone[item.outcome] || 'neutral');
  outcome.textContent = (item.details.status ? item.details.status + ' ' : '') + item.outcome;
  const source = document.createElement('span');
  source.className = 'event-origin';
  source.textContent = [item.source, item.client, item.subject !== item.client && item.subject,
    item.session && 'Session ' + item.session].filter(Boolean).join(' · ');
  const message = document.createElement('span');
  message.className = 'event-message';
  message.textContent = item.text;
  summary.append(time, name, outcome, source, message);
  const fields = document.createElement('code');
  fields.textContent = Object.entries({ type: item.event, clientId: item.client, ...item.details })
    .map(([key, value]) => key + '=' + value).join('  ');
  details.append(summary, fields);
  li.append(details);
  return li;
}

function renderEvents() {
  const all = view.events.filter(item => item.workflow === view.flow);
  const latest = latestRun(all);
  const source = $('#event-source').value;
  const history = $('#event-range').value === 'history';
  const rows = (history ? all : latest).filter(item => !source || source === item.source);
  const key = JSON.stringify([view.flow, source, history, all]);
  if (key === view.rendered) return;
  view.rendered = key;
  view.filtered = rows;
  $('#export-events').disabled = !rows.length;
  $('#event-count').textContent = rows.length;
  $('#events-empty').hidden = Boolean(rows.length);
  $('#no-events').textContent = source && all.length ? 'No matching events' : 'No events for this workflow yet';
  $('#event-help').textContent = source && all.length ? 'Choose All sources to see the other events.' : 'Run this exercise to see real events here.';
  $('#event-verdict').hidden = !latest.length || history || Boolean(source);
  const summary = summarize(latest);
  $('#authn-summary').textContent = summary.authentication;
  $('#authz-summary').textContent = summary.authorization;
  const list = $('#event-list');
  const expanded = new Set(Array.from(list.querySelectorAll('details[open] time'), time => time.dateTime));
  list.replaceChildren(...rows.map(item => {
    const node = eventNode(item);
    if (expanded.has(item.time)) node.querySelector('details').open = true;
    return node;
  }));
}

function exportEvents() {
  if (!view.filtered?.length) return;
  const realm = view.realm;
  const lines = view.filtered.map(item => JSON.stringify({ realm, ...item }) + '\n');
  const url = URL.createObjectURL(new Blob(lines, { type: 'application/x-ndjson' }));
  const link = document.createElement('a');
  link.href = url;
  link.download = realm + '-' + view.flow + '.ndjson';
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
