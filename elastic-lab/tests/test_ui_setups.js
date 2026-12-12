'use strict';

const assert = require('node:assert/strict');
const { test } = require('node:test');
const vm = require('node:vm');

const source = require('../../tests/dashboard_source')(__dirname);
const setups = [
  ['minimal', 'Minimal lab', '1 Elasticsearch node + Kibana', 'Learning, demos, lower resource use'],
  ['cluster', 'Cluster lab', '3 Elasticsearch nodes + Kibana', 'Shards, replicas, node failures and recovery'],
  ['lifecycle', 'Data lifecycle lab', 'Hot/content node + warm node + Kibana', 'Practicing how older data moves between storage tiers'],
  ['ingestion', 'Ingestion lab', 'Elasticsearch + Kibana + Fleet/Elastic Agent', 'Collecting and processing logs, metrics and traces'],
  ['multi-cluster', 'Multi-cluster lab', 'Two separate Elasticsearch clusters + Kibana', 'Cross-cluster search and replication experiments'],
  ['dedicated', 'Dedicated-role lab', '3 master nodes + separate data and ingest nodes + Kibana', 'Learning larger deployment architectures'],
].map(([id, label, components, description]) => ({ id, label, components, description, minMajor: id === 'cluster' ? 6 : 8, features: id === 'ingestion' ? ['fleet'] : [] }));

function fixture({ installed = false } = {}) {
  const elements = new Map();
  function node() {
    return {
      value: '', textContent: '', checked: false, children: [], listeners: {}, open: false, attributes: {}, style: {}, dataset: {},
      classList: { toggle() {}, add() {} },
      setAttribute(name, value) { this.attributes[name] = String(value); },
      focus() { this.focused = true; },
      addEventListener(event, handler) { this.listeners[event] = handler; },
      append(...children) { this.children.push(...children); },
      replaceChildren() { this.children = []; },
      showModal() { this.open = true; },
      close() { this.open = false; this.listeners.close?.(); },
    };
  }
  function element(selector) {
    if (!elements.has(selector)) elements.set(selector, node());
    return elements.get(selector);
  }
  element('#architecture-panel').hidden = true;
  const fleet = element('#components input[value="fleet"]');
  fleet.value = 'fleet';
  fleet.parentElement = { querySelector: () => element('fleet-hint') };
  const apm = element('#components input[value="apm"]');
  apm.value = 'apm';
  apm.parentElement = { querySelector: () => element('apm-hint') };
  const datagen = element('#components input[value="datagen"]');
  datagen.value = 'datagen';
  datagen.parentElement = { querySelector: () => element('datagen-hint') };
  const components = [fleet, apm, datagen];
  const requests = [];
  const previews = [];
  function preview(data) {
    previews.push(JSON.parse(JSON.stringify(data)));
    return { ...data, workdir: `${data.workdir.trim().replace(/\/+$/, '')}_${data.version.replaceAll('.', '')}`, portOffset: 1000, ports: [
      { service: 'Elasticsearch', hostPort: 10200, containerPort: 9200, protocol: 'tcp', enabled: true },
      { service: 'MinIO', hostPort: 10000, containerPort: 9000, protocol: 'tcp', enabled: false },
    ] };
  }
  const context = vm.createContext({
    document: { querySelector: element, querySelectorAll: (selector) => selector === '#components input' ? components : selector === '#components input:checked' ? components.filter((input) => input.checked) : [], createElement: node, createTextNode: () => ({}) },
    requests,
  });
  vm.runInContext(source, context);
  const realSubmit = context.submit;
  vm.runInContext(`
    state.config = { exitMode: 'keep', setups: ${JSON.stringify(setups)}, instanceId: 'test', workdirBase: '/tmp/labs', workdir: '/tmp/labs' };
    state.status = { instanceId: 'test', exitMode: 'keep', docker: { available: true }, deployment: { exists: ${installed}, setup: '${installed ? 'minimal' : 'cluster'}', version: '9.0.0', features: ${installed ? "['stack']" : '[]'}, workdirBase: '/tmp/labs', workdir: '/tmp/labs' }, containers: [] };
    state.connected = true;
    state.catalog = { versions: ['9.0.0'] };
    loadVersions = () => {};
    renderContainers = () => {};
    renderJob = () => {};
    submit = (path, data) => requests.push({ path, data });
  `, context);
  element('#version').value = '9.0.0';
  element('#setup-variant').value = 'cluster';
  element('#workdir-base').value = '/tmp/labs';
  context.api = async (path, data) => {
    assert.equal(path, 'api/deploy-preview');
    return preview(data);
  };
  return { context, element, fleet, apm, requests, previews, preview, realSubmit, state: vm.runInContext('state', context), fire(selector, event) { return element(selector).listeners[event]({ preventDefault() {} }); } };
}

test('the preset picker lists the six base architectures and their selected details', () => {
  const page = fixture();
  page.context.renderSetups();
  page.fire('#preview-architecture', 'click');
  assert.deepEqual(page.element('#setup-variant').children.map((option) => option.textContent), setups.map((setup) => setup.label));
  for (const setup of setups) {
    page.element('#setup-variant').value = setup.id;
    page.fire('#setup-variant', 'change');
    assert.equal(page.element('#setup-name').textContent, setup.label);
    assert.equal(page.element('#setup-components').textContent, setup.components);
    assert.equal(page.element('#setup-description').textContent, `Best for: ${setup.description}`);
    assert.equal(page.element('#architecture-image').src, `architectures/${setup.id}.svg`);
    assert.equal(page.element('#architecture-image').alt, `Architecture example for ${setup.label}: ${setup.components}.`);
    assert.equal(page.element('#architecture-title').textContent, setup.label);
  }
});

test('Preview toggles the architecture pane and Close returns focus without submitting', () => {
  const page = fixture();
  page.context.updateControls();
  assert.equal(page.element('#architecture-panel').hidden, true);
  assert.equal(page.element('#preview-architecture').disabled, false);
  page.fire('#preview-architecture', 'click');
  assert.equal(page.element('#architecture-panel').hidden, false);
  assert.equal(page.element('#preview-architecture').ariaExpanded, 'true');
  assert.equal(page.element('#architecture-title').focused, true);
  page.fire('#preview-architecture', 'click');
  assert.equal(page.element('#architecture-panel').hidden, true);
  assert.equal(page.element('#preview-architecture').ariaExpanded, 'false');
  page.fire('#preview-architecture', 'click');
  page.fire('#close-architecture', 'click');
  assert.equal(page.element('#architecture-panel').hidden, true);
  assert.equal(page.element('#preview-architecture').ariaExpanded, 'false');
  assert.equal(page.element('#preview-architecture').focused, true);
  assert.equal(page.requests.length, 0);
});

test('architecture zoom is bounded and survives polling, then resets on a new preset or reopening', () => {
  const page = fixture();
  page.context.updateControls();
  page.fire('#preview-architecture', 'click');
  for (let i = 0; i < 12; i++) page.fire('#architecture-zoom-in', 'click');
  assert.equal(page.element('#architecture-image').style.width, '300%');
  assert.equal(page.element('#architecture-zoom').textContent, '300%');
  assert.equal(page.element('#architecture-zoom-in').disabled, true);
  page.context.updateControls();
  assert.equal(page.element('#architecture-panel').hidden, false);
  assert.equal(page.element('#architecture-image').style.width, '300%');
  for (let i = 0; i < 12; i++) page.fire('#architecture-zoom-out', 'click');
  assert.equal(page.element('#architecture-image').style.width, '50%');
  assert.equal(page.element('#architecture-zoom-out').disabled, true);
  page.element('#setup-variant').value = 'lifecycle';
  page.fire('#setup-variant', 'change');
  assert.equal(page.element('#architecture-panel').hidden, false);
  assert.equal(page.element('#architecture-title').textContent, 'Data lifecycle lab');
  assert.equal(page.element('#architecture-image').src, 'architectures/lifecycle.svg');
  assert.equal(page.element('#architecture-image').style.width, '100%');
  assert.equal(page.element('#architecture-zoom').textContent, '100%');
  assert.equal(page.element('#architecture-zoom-in').disabled, false);
  assert.equal(page.element('#architecture-zoom-out').disabled, false);
  page.fire('#architecture-zoom-in', 'click');
  page.fire('#close-architecture', 'click');
  page.fire('#preview-architecture', 'click');
  assert.equal(page.element('#architecture-image').style.width, '100%');
  page.element('#architecture-panel').listeners.keydown({ key: 'Escape', preventDefault() {} });
  assert.equal(page.element('#architecture-panel').hidden, true);
  assert.equal(page.element('#preview-architecture').ariaExpanded, 'false');
});

test('ingestion requires Fleet once, reviews the preset, and releases Fleet on a new selection', async () => {
  const page = fixture();
  page.apm.checked = true;
  page.element('#setup-variant').value = 'ingestion';
  page.fire('#setup-variant', 'change');
  assert.equal(page.fleet.checked, true);
  assert.equal(page.fleet.disabled, true);
  assert.equal(page.apm.checked, false);
  assert.equal(page.apm.disabled, true);
  assert.match(page.element('apm-hint').textContent, /requires Elastic 8/);
  assert.equal(page.element('fleet-hint').textContent, 'Included in this preset');
  await page.fire('#deploy-form', 'submit');
  assert.equal(page.requests.length, 0);
  assert.deepEqual(page.previews, [{ version: '9.0.0', setup: 'ingestion', features: ['stack', 'fleet'], workdir: '/tmp/labs', currentWorkdir: '/tmp/labs', create: false }]);
  page.fire('#cancel-deployment', 'click');
  page.element('#setup-variant').value = 'minimal';
  page.fire('#setup-variant', 'change');
  assert.equal(page.fleet.checked, false);
  assert.equal(page.fleet.disabled, false);
});

test('status polling keeps the selected architecture image without reloading it', () => {
  const page = fixture();
  let source;
  let assignments = 0;
  Object.defineProperty(page.element('#architecture-image'), 'src', {
    get() { return source; },
    set(value) { source = new URL(value, 'http://localhost:8765/elastic/').href; assignments++; },
  });
  page.context.updateControls();
  assert.equal(assignments, 0);
  page.fire('#preview-architecture', 'click');
  page.context.updateControls();
  assert.equal(assignments, 1);
  page.element('#setup-variant').value = 'minimal';
  page.context.updateControls();
  assert.equal(assignments, 2);
  assert.equal(source, 'http://localhost:8765/elastic/architectures/minimal.svg');
});

test('an existing deployment restores and locks its preset', () => {
  const page = fixture({ installed: true });
  page.context.updateControls();
  assert.equal(page.element('#setup-variant').value, 'minimal');
  assert.equal(page.element('#setup-variant').disabled, true);
  page.fire('#preview-architecture', 'click');
  assert.equal(page.element('#architecture-image').src, 'architectures/minimal.svg');
  assert.match(page.element('#setup-hint').textContent, /keeps its preset/);
});

test('editing the directory previews the selected version suffix and reviews the base path', async () => {
  const page = fixture();
  page.element('#workdir-base').value = '/tmp/my lab/';
  page.fire('#workdir-base', 'input');
  assert.equal(page.element('#workdir-base').disabled, false);
  assert.equal(page.element('#workdir-preview-label').textContent, 'Will use');
  assert.equal(page.element('#workdir').textContent, '/tmp/my lab_900');
  page.state.catalog.versions.push('9.1.2');
  page.element('#version').value = '9.1.2';
  page.fire('#version', 'change');
  assert.equal(page.element('#workdir').textContent, '/tmp/my lab_912');
  await page.fire('#deploy-form', 'submit');
  assert.equal(page.previews[0].workdir, '/tmp/my lab/');
  page.fire('#cancel-deployment', 'click');
  page.element('#workdir-base').value = ' /tmp/my lab_912/ ';
  page.fire('#workdir-base', 'input');
  assert.equal(page.element('#workdir').textContent, '/tmp/my lab_912');
});

test('blank directories prevent deployment', () => {
  const page = fixture();
  page.element('#workdir-base').value = '   ';
  page.fire('#workdir-base', 'input');
  assert.equal(page.element('#deploy-button').disabled, true);
  page.fire('#deploy-form', 'submit');
  assert.equal(page.requests.length, 0);
});

test('existing deployments, containers and running actions lock the directory and show the actual path', () => {
  const page = fixture();
  page.element('#workdir-base').value = '/tmp/unsaved';
  for (const active of ['deployment', 'containers', 'job']) {
    page.state.status.deployment.exists = active === 'deployment';
    page.state.status.containers = active === 'containers' ? [{}] : [];
    page.state.status.job = active === 'job' ? { status: 'running' } : null;
    page.context.updateControls();
    assert.equal(page.element('#workdir-base').disabled, true);
    assert.equal(page.element('#workdir-preview-label').textContent, 'In use');
    assert.equal(page.element('#workdir').textContent, '/tmp/labs');
  }
});

test('polling preserves a directory draft until the active server path changes or reconnects', async () => {
  const page = fixture();
  page.context.nextStatus = JSON.parse(JSON.stringify(page.state.status));
  vm.runInContext("api = async (path) => path === 'api/status' ? nextStatus : state.config", page.context);
  await page.context.refreshStatus();
  page.element('#workdir-base').value = '/tmp/draft';
  page.element('#deploy-error').hidden = false;
  await page.context.refreshStatus();
  assert.equal(page.element('#workdir-base').value, '/tmp/draft');
  assert.equal(page.element('#deploy-error').hidden, false);
  page.context.nextStatus = JSON.parse(JSON.stringify(page.state.status));
  page.context.nextStatus.deployment.workdirBase = '/tmp/accepted';
  page.context.nextStatus.deployment.workdir = '/tmp/accepted_900';
  await page.context.refreshStatus();
  assert.equal(page.element('#workdir-base').value, '/tmp/accepted');
  assert.equal(page.element('#deploy-error').hidden, true);
  page.element('#workdir-base').value = '/tmp/other draft';
  page.state.connected = false;
  await page.context.refreshStatus();
  assert.equal(page.element('#workdir-base').value, '/tmp/accepted');
});

test('switching between labs with the same version resets form drafts and targets the displayed path', async () => {
  const page = fixture({ installed: true });
  const first = { ...page.state.status.deployment };
  const second = { ...first, workdir: '/tmp/other_900', workdirBase: '/tmp/other' };
  page.state.status.deployments = [first, second];
  page.context.nextStatus = JSON.parse(JSON.stringify(page.state.status));
  page.context.api = async (path, data) => {
    if (path === 'api/select') {
      page.requests.push({ path, data: JSON.parse(JSON.stringify(data)) });
      page.context.nextStatus.deployment = second;
      return {};
    }
    return JSON.parse(JSON.stringify(page.context.nextStatus));
  };
  await page.context.refreshStatus();
  page.apm.checked = true;
  page.element('#deployment-select').value = second.workdir;
  await page.fire('#deployment-select', 'change');
  assert.deepEqual(page.requests, [{ path: 'api/select', data: { workdir: second.workdir, currentWorkdir: first.workdir } }]);
  assert.equal(page.element('#workdir-base').value, second.workdirBase);
  assert.equal(page.apm.checked, false);
  assert.equal(page.state.config.exitMode, 'keep');
  assert.equal(page.element('#deployment-select').children.length, 2);
  assert.match(page.element('#deployment-target').textContent, /other_900/);
});

test('new deployment unlocks the form while monitoring the existing lab and preserves drafts on polling', async () => {
  const page = fixture({ installed: true });
  page.state.status.deployment.features.push('fleet');
  page.state.status.containers = [{ state: 'running', ports: '' }];
  page.context.api = async (path, data) => path === 'api/deploy-preview' ? page.preview(data) : JSON.parse(JSON.stringify(page.state.status));
  await page.context.refreshStatus();
  assert.equal(page.fleet.checked, true);
  await page.fire('#new-deployment', 'click');
  assert.equal(page.state.newDeployment, true);
  for (const selector of ['#workdir-base', '#setup-variant', '#version']) assert.equal(page.element(selector).disabled, false);
  assert.equal(page.fleet.checked, false);
  assert.equal(page.fleet.disabled, false);
  assert.equal(page.element('#setup-variant').value, 'cluster');
  page.element('#workdir-base').value = '/tmp/new-lab';
  await page.context.refreshStatus();
  assert.equal(page.element('#workdir-base').value, '/tmp/new-lab');
  assert.equal(page.state.status.deployment.workdir, '/tmp/labs');
  assert.match(page.element('#deployment-target').textContent, /Container controls and exit behavior apply to \/tmp\/labs/);
  await page.fire('#deploy-form', 'submit');
  assert.equal(page.previews[0].create, true);
  assert.equal(page.previews[0].currentWorkdir, '/tmp/labs');
  assert.equal(page.previews[0].workdir, '/tmp/new-lab');
  page.fire('#cancel-deployment', 'click');
  await page.fire('#new-deployment', 'click');
  assert.equal(page.state.newDeployment, false);
  assert.equal(page.element('#workdir-base').value, '/tmp/labs');
  assert.equal(page.fleet.checked, true);
});

test('a failed create preserves the new form and a successful create selects the new deployment', async () => {
  const page = fixture({ installed: true });
  page.context.submit = page.realSubmit;
  page.context.updateControls();
  await page.fire('#new-deployment', 'click');
  page.element('#workdir-base').value = '/tmp/new';
  const error = 'That deployment directory already exists. Select it from the list or choose another base directory.';
  page.context.api = async () => { throw new Error(error); };
  await page.fire('#deploy-form', 'submit');
  assert.equal(page.state.newDeployment, true);
  assert.equal(page.element('#workdir-base').value, '/tmp/new');
  assert.equal(page.state.status.deployment.workdir, '/tmp/labs');
  assert.equal(page.element('#notice').textContent, `Could not review the new deployment: ${error}`);
  assert.equal(page.element('#deploy-error').textContent, page.element('#notice').textContent);
  assert.equal(page.element('#deploy-error').hidden, false);
  page.context.updateControls();
  assert.equal(page.element('#deploy-error').hidden, false);
  const nextStatus = JSON.parse(JSON.stringify(page.state.status));
  nextStatus.deployment = { ...nextStatus.deployment, workdir: '/tmp/new_900', workdirBase: '/tmp/new' };
  page.context.api = async (path, data) => path === 'api/deploy-preview' ? page.preview(data) : path === 'api/deploy' ? { job: { status: 'running' } } : nextStatus;
  await page.fire('#deploy-form', 'submit');
  assert.equal(page.element('#deploy-error').hidden, true);
  assert.equal(page.state.newDeployment, true);
  await page.fire('#deployment-review-form', 'submit');
  assert.equal(page.state.newDeployment, false);
  assert.equal(page.state.status.deployment.workdir, '/tmp/new_900');
  assert.equal(page.element('#workdir-base').disabled, true);
});

test('review errors are shown in the initial form and clear when editing, resetting or retrying', async () => {
  const page = fixture();
  page.context.api = async () => { throw new Error('Directory is unavailable.'); };
  page.context.updateControls();
  await page.fire('#deploy-form', 'submit');
  assert.equal(page.element('#deploy-error').hidden, false);
  assert.equal(page.element('#deployment-dialog').open, false);
  assert.equal(page.element('#deploy-button').disabled, false);
  page.fire('#deploy-form', 'input');
  assert.equal(page.element('#deploy-error').hidden, true);
  await page.fire('#deploy-form', 'submit');
  assert.equal(page.element('#deploy-error').hidden, false);
  page.fire('#new-deployment', 'click');
  assert.equal(page.element('#deploy-error').hidden, true);
  await page.fire('#deploy-form', 'submit');
  let finishReview;
  page.context.api = async (_path, data) => new Promise((resolve) => { finishReview = () => resolve(page.preview(data)); });
  const reviewing = page.fire('#deploy-form', 'submit');
  assert.equal(page.element('#deploy-error').hidden, true);
  finishReview();
  await reviewing;
  assert.equal(page.element('#deployment-dialog').open, true);
});

test('switching and new deployment are locked during actions, exit saves and confirmation dialogs', () => {
  const page = fixture({ installed: true });
  for (const kind of ['job', 'savingExit', 'dialog']) {
    page.state.status.job = kind === 'job' ? { status: 'running' } : null;
    page.state.savingExit = kind === 'savingExit';
    page.element('#cleanup-dialog').open = kind === 'dialog';
    page.context.updateControls();
    assert.equal(page.element('#deployment-select').disabled, true);
    assert.equal(page.element('#new-deployment').disabled, true);
  }
});

test('selecting a deployment waits for an older poll and then fetches the selected lab', async () => {
  const page = fixture({ installed: true });
  const oldStatus = JSON.parse(JSON.stringify(page.state.status));
  const selectedStatus = JSON.parse(JSON.stringify(oldStatus));
  selectedStatus.deployment = { ...selectedStatus.deployment, workdir: '/tmp/selected_900', workdirBase: '/tmp/selected' };
  let finishOldPoll;
  let statusReads = 0;
  page.context.api = async (path) => {
    if (path === 'api/status') {
      statusReads++;
      return statusReads === 1 ? new Promise((resolve) => { finishOldPoll = resolve; }) : selectedStatus;
    }
    return {};
  };
  const polling = page.context.refreshStatus();
  page.element('#deployment-select').value = selectedStatus.deployment.workdir;
  const switching = page.fire('#deployment-select', 'change');
  finishOldPoll(oldStatus);
  await Promise.all([polling, switching]);
  assert.equal(statusReads, 2);
  assert.equal(page.state.status.deployment.workdir, '/tmp/selected_900');
  assert.equal(page.element('#workdir-base').value, '/tmp/selected');
});

test('new deployment review shows the exact new version, directory and ports before any create', async () => {
  const page = fixture({ installed: true });
  page.context.updateControls();
  page.fire('#new-deployment', 'click');
  page.state.catalog.versions.push('9.1.2');
  page.element('#version').value = '9.1.2';
  page.element('#workdir-base').value = '/tmp/parallel';
  page.context.updateControls();
  assert.match(page.element('#setup-title').textContent, /Create a new deployment/);
  assert.equal(page.element('#setup-mode').textContent, 'NEW · Elastic 9.1.2');
  assert.match(page.element('#deploy-button').textContent, /Review new Elastic 9.1.2/);
  await page.fire('#deploy-form', 'submit');
  assert.equal(page.requests.length, 0);
  assert.equal(page.element('#deployment-dialog').open, true);
  assert.equal(page.element('#deployment-review-title').textContent, 'Create NEW deployment — Elastic 9.1.2');
  assert.equal(page.element('#deployment-review-workdir').textContent, '/tmp/parallel_912');
  assert.match(page.element('#deployment-review-current').textContent, /Elastic 9.0.0.*\/tmp\/labs.*continues separately/);
  assert.deepEqual(page.element('#deployment-review-ports').children.map((row) => row.children.map((cell) => cell.textContent)), [
    ['Elasticsearch', '10200/tcp', '9200/tcp', 'Enabled'],
    ['MinIO', '10000/tcp', '9000/tcp', 'Reserved for optional component'],
  ]);
  for (const selector of ['#deployment-select', '#new-deployment', '#workdir-base', '#version', '#setup-variant', '#refresh-versions', '#exit-dashboard']) {
    assert.equal(page.element(selector).disabled, true, selector);
  }
  assert.equal(page.fleet.disabled, true);
  // Submission uses the reviewed snapshot, even if a field is changed programmatically.
  page.element('#version').value = '9.0.0';
  page.element('#workdir-base').value = '/tmp/unreviewed';
  await page.fire('#deployment-review-form', 'submit');
  assert.equal(page.element('#deployment-dialog').open, false);
  assert.deepEqual(JSON.parse(JSON.stringify(page.requests)), [{ path: 'api/deploy', data: {
    version: '9.1.2', setup: 'cluster', features: ['stack'], workdir: '/tmp/parallel', currentWorkdir: '/tmp/labs', create: true, portOffset: 1000,
  } }]);
  await page.fire('#deployment-review-form', 'submit');
  assert.equal(page.requests.length, 1);
});

test('canceling a review discards its confirmation and preserves the draft without creating a lab', async () => {
  const page = fixture();
  page.element('#workdir-base').value = '/tmp/draft';
  page.context.updateControls();
  await page.fire('#deploy-form', 'submit');
  page.fire('#cancel-deployment', 'click');
  await page.fire('#deployment-review-form', 'submit');
  assert.equal(page.requests.length, 0);
  assert.equal(page.element('#workdir-base').value, '/tmp/draft');
  assert.equal(page.element('#workdir-base').disabled, false);
  page.element('#version').value = '9.1.2';
  page.state.catalog.versions.push('9.1.2');
  page.context.updateControls();
  await page.fire('#deploy-form', 'submit');
  assert.equal(page.previews.length, 2);
  assert.equal(page.element('#deployment-review-workdir').textContent, '/tmp/draft_912');
});

test('preview locks the form and rejects a response after another tab selects a different deployment', async () => {
  const page = fixture();
  let resolve;
  page.context.api = async (_path, data) => new Promise((done) => { resolve = () => done(page.preview(data)); });
  page.context.updateControls();
  const reviewing = page.fire('#deploy-form', 'submit');
  assert.equal(page.state.previewing, true);
  for (const selector of ['#deployment-select', '#workdir-base', '#version', '#setup-variant', '#new-deployment']) {
    assert.equal(page.element(selector).disabled, true, selector);
  }
  page.state.status.deployment.workdir = '/tmp/another_900';
  resolve();
  await reviewing;
  assert.equal(page.state.previewing, false);
  assert.equal(page.element('#deployment-dialog').open, false);
  assert.equal(page.requests.length, 0);
  assert.match(page.element('#notice').textContent, /selected deployment or dashboard session changed/);
});

test('polling closes the review when another tab changes the selected deployment', async () => {
  const page = fixture();
  page.context.updateControls();
  await page.fire('#deploy-form', 'submit');
  const nextStatus = JSON.parse(JSON.stringify(page.state.status));
  nextStatus.deployment.workdir = '/tmp/another_900';
  page.context.api = async () => nextStatus;
  await page.context.refreshStatus();
  assert.equal(page.element('#deployment-dialog').open, false);
  await page.fire('#deployment-review-form', 'submit');
  assert.equal(page.requests.length, 0);
});

test('a rejected port assignment clears confirmation and requires a fresh review', async () => {
  const page = fixture();
  page.context.submit = page.realSubmit;
  page.context.updateControls();
  page.context.api = async (path, data) => {
    if (path === 'api/deploy-preview') return page.preview(data);
    throw new Error('Host port 10200 is no longer available.');
  };
  await page.fire('#deploy-form', 'submit');
  await page.fire('#deployment-review-form', 'submit');
  assert.equal(page.element('#deployment-dialog').open, false);
  assert.equal(page.element('#deploy-button').disabled, false);
  assert.match(page.element('#notice').textContent, /no longer available.*Review the new deployment again/);
  await page.fire('#deploy-form', 'submit');
  assert.equal(page.previews.length, 2);
  assert.equal(page.element('#deployment-dialog').open, true);
});

test('stopped deployment port assignments remain visible and switch with the selected lab', () => {
  const page = fixture({ installed: true });
  page.state.status.deployment.ports = page.preview({ version: '9.0.0', workdir: '/tmp/labs' }).ports;
  page.context.renderDeployments();
  assert.equal(page.element('#deployment-ports-empty').hidden, true);
  assert.equal(page.element('#deployment-port-rows').children[0].children[1].textContent, '10200/tcp');
  page.state.status.deployment = { ...page.state.status.deployment, version: '9.1.2', workdir: '/tmp/other_912', ports: [
    { service: 'Kibana', hostPort: 7601, containerPort: 5601, protocol: 'tcp', enabled: true },
  ] };
  page.context.renderDeployments();
  assert.equal(page.element('#deployment-port-rows').children.length, 1);
  assert.equal(page.element('#deployment-port-rows').children[0].children[1].textContent, '7601/tcp');
  assert.equal(page.element('#deployment-ports-target').textContent, 'Elastic 9.1.2 · /tmp/other_912');
  page.state.status.deployment.ports = [];
  page.context.renderDeployments();
  assert.equal(page.element('#deployment-ports-empty').hidden, false);
});

test('adding components to an existing deployment keeps the direct submission flow', async () => {
  const page = fixture({ installed: true });
  page.fleet.checked = true;
  page.context.updateControls();
  await page.fire('#deploy-form', 'submit');
  assert.equal(page.previews.length, 0);
  assert.equal(page.element('#deployment-dialog').open, false);
  assert.equal(page.requests[0].path, 'api/deploy');
  assert.equal(page.requests[0].data.create, false);
  assert.equal(page.requests[0].data.portOffset, undefined);
});

require('../../tests/dashboard_checks').architecture(fixture);

test('existing labs explain why a conflicting add-on cannot be selected', () => {
  const page = fixture({ installed: true });
  const deployment = page.state.status.deployment;
  deployment.setup = 'cluster';
  deployment.version = '7.15.0';
  deployment.features.push('fleet');
  page.context.updateControls();
  assert.ok(page.apm.disabled);
  assert.match(page.element('apm-hint').textContent, /both use port 8200/);
  deployment.features = ['stack'];
  deployment.version = '7.12.0';
  page.context.updateControls();
  assert.ok(page.fleet.disabled);
  assert.match(page.element('fleet-hint').textContent, /7\.13/);
});

test('guided scenarios render selectable requests and require sample data only while selected', async () => {
  const page = fixture();
  const datagen = page.element('#components input[value="datagen"]');
  const scenario = { steps: ['Count requests.\nGET lab-events/_count', 'Check the response.'], success: '24 requests' };
  page.state.config.setups.push({ ...setups[0], id: 'log-search', preset: 'minimal', features: ['datagen'], scenario });
  page.element('#setup-variant').value = 'log-search';
  page.fire('#setup-variant', 'change');
  assert.equal(page.element('#scenario-guide').hidden, false);
  assert.equal(page.element('#scenario-steps').children[0].children[0].textContent, 'GET lab-events/_count');
  assert.match(page.element('#scenario-success').textContent, /24 requests/);
  assert.ok(datagen.checked && datagen.disabled);
  await page.fire('#deploy-form', 'submit');
  assert.equal(page.previews[0].setup, 'log-search');
  assert.deepEqual(page.previews[0].features, ['stack', 'datagen']);
  page.fire('#cancel-deployment', 'click');
  page.element('#setup-variant').value = 'cluster';
  page.fire('#setup-variant', 'change');
  assert.equal(page.element('#scenario-guide').hidden, true);
  assert.equal(page.element('#scenario-steps').children.length, 0);
  assert.ok(!datagen.checked && !datagen.disabled);
});
