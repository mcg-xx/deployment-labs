'use strict';

const assert = require('node:assert/strict');
const { test } = require('node:test');
const vm = require('node:vm');
const forEachDashboard = require('./dashboard_source');

forEachDashboard(({ source, name, version, suffix, isCribl }) => {
  const installedSetup = isCribl ? 'cluster' : 'minimal';
  const installedVersion = isCribl ? '4.15.0' : '9.0.0';
  const installedSuffix = installedVersion.replaceAll('.', '');
  const addon = isCribl ? 'edge' : 'fleet';
  const extra = isCribl ? 'datagen' : 'apm';
  const ports = isCribl ? [
    { service: 'Cribl Leader UI', hostPort: 10000, containerPort: 9000, protocol: 'tcp', enabled: true },
    { service: 'Edge UI', hostPort: 10030, containerPort: 9000, protocol: 'tcp', enabled: false },
  ] : [
    { service: 'Elasticsearch', hostPort: 10200, containerPort: 9200, protocol: 'tcp', enabled: true },
    { service: 'MinIO', hostPort: 10000, containerPort: 9000, protocol: 'tcp', enabled: false },
  ];

  function criblSetups() {
    const setups = [
      ['minimal', 'Standalone Stream', '1 Stream instance', 'Learning, demos and lower resource use'],
      ['cluster', 'Distributed Stream', 'Leader + 2 Stream Workers', 'Routing, processing and distributed data collection'],
      ['scaled', 'Scaled Stream', 'Leader + 4 Stream Workers', 'Worker distribution and capacity experiments'],
      ['edge', 'Standalone Edge', '1 Edge instance', 'Local collection and processing'],
      ['hybrid', 'Stream + Edge', 'Leader + 2 Stream Workers + 2 Edge nodes', 'End-to-end collection and routing'],
      ['multi-instance', 'Independent Stream instances', '2 standalone Stream instances', 'Independent configurations and destinations'],
    ].map(([id, label, components, description]) => ({ id, label, components, description, minMajor: 4, features: ['edge', 'hybrid'].includes(id) ? ['edge'] : [] }));
    for (const [id, preset] of [
      ['security-onboarding', 'minimal'], ['sensitive-data', 'minimal'], ['noise-reduction', 'minimal'],
      ['processing-comparison', 'multi-instance'], ['configuration-rollout', 'scaled'],
      ['worker-recovery', 'cluster'], ['leader-outage', 'cluster'], ['edge-to-stream', 'hybrid'],
    ]) {
      const base = setups.find((setup) => setup.id === preset);
      setups.push({ ...base, id, preset, label: id, features: ['worker-recovery', 'leader-outage'].includes(id) ? ['datagen'] : base.features,
        scenario: { steps: [`Follow ${id} instructions`, 'Inspect captured events'], success: `Complete ${id}` } });
    }
    return setups;
  }

  function elasticSetups() {
    const setups = [
      ['minimal', 'Minimal lab', '1 Elasticsearch node + Kibana', 'Learning, demos, lower resource use'],
      ['cluster', 'Cluster lab', '3 Elasticsearch nodes + Kibana', 'Shards, replicas, node failures and recovery'],
      ['lifecycle', 'Data lifecycle lab', 'Hot/content node + warm node + Kibana', 'Practicing how older data moves between storage tiers'],
      ['ingestion', 'Ingestion lab', 'Elasticsearch + Kibana + Fleet/Elastic Agent', 'Collecting and processing logs, metrics and traces'],
      ['multi-cluster', 'Multi-cluster lab', 'Two separate Elasticsearch clusters + Kibana', 'Cross-cluster search and replication experiments'],
      ['dedicated', 'Dedicated-role lab', '3 master nodes + separate data and ingest nodes + Kibana', 'Learning larger deployment architectures'],
    ].map(([id, label, components, description]) => ({ id, label, components, description, minMajor: id === 'cluster' ? 6 : 8, features: id === 'ingestion' ? ['fleet'] : [] }));
    return setups;
  }

  const setups = isCribl ? criblSetups() : elasticSetups();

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
    const controls = {};
    for (const id of isCribl ? ['edge', 'datagen'] : ['fleet', 'apm', 'datagen']) {
      const input = element(`#components input[value="${id}"]`);
      input.value = id;
      input.parentElement = { querySelector: () => element(`${id}-hint`) };
      controls[id] = input;
    }
    const components = Object.values(controls);
    const requests = [];
    const previews = [];
    function preview(data) {
      previews.push(JSON.parse(JSON.stringify(data)));
      return { ...data, workdir: `${data.workdir.trim().replace(/\/+$/, '')}_${data.version.replaceAll('.', '')}`, portOffset: 1000, ports };
    }
    const context = vm.createContext({
      document: { querySelector: element, querySelectorAll: (selector) => selector === '#components input' ? components : selector === '#components input:checked' ? components.filter((input) => input.checked) : [], createElement: node, createTextNode: () => ({}) },
      requests,
    });
    vm.runInContext(source, context);
    const realSubmit = context.submit;
    vm.runInContext(`
      state.config = { exitMode: 'keep', setups: ${JSON.stringify(setups)}, instanceId: 'test', workdirBase: '/tmp/labs', workdir: '/tmp/labs' };
      state.status = { instanceId: 'test', exitMode: 'keep', docker: { available: true }, deployment: { exists: ${installed}, setup: '${installed ? installedSetup : 'cluster'}', version: '${installedVersion}', features: ${installed ? "['stack']" : '[]'}, workdirBase: '/tmp/labs', workdir: '/tmp/labs' }, containers: [] };
      state.connected = true;
      state.catalog = { versions: ['${installedVersion}'] };
      loadVersions = () => {};
      renderContainers = () => {};
      renderJob = () => {};
      submit = (path, data) => requests.push({ path, data });
    `, context);
    element('#version').value = installedVersion;
    element('#setup-variant').value = 'cluster';
    element('#workdir-base').value = '/tmp/labs';
    context.api = async (path, data) => {
      assert.equal(path, 'api/deploy-preview');
      return preview(data);
    };
    return {
      context, element, ...controls, requests, previews, preview, realSubmit,
      state: vm.runInContext('state', context),
      fire(selector, event, overrides = {}) {
        return element(selector).listeners[event]({ preventDefault() {}, ...overrides });
      },
    };
  }

  if (isCribl) {
    test('architecture preview opens every preset and scenario without creating a deployment', () => {
      const page = fixture();
      page.context.updateControls();
      assert.equal(page.element('#architecture-panel').hidden, true);
      assert.equal(page.element('#architecture-image').src, undefined);
      assert.equal(page.element('#preview-architecture').ariaExpanded, 'false');
      assert.equal(page.element('#preview-architecture').disabled, false);
      page.fire('#preview-architecture', 'click');
      assert.equal(page.element('#architecture-title').focused, true);
      for (const setup of setups) {
        page.element('#setup-variant').value = setup.id;
        page.fire('#setup-variant', 'change');
        assert.equal(page.element('#architecture-panel').hidden, false);
        assert.equal(page.element('#preview-architecture').ariaExpanded, 'true');
        assert.equal(page.element('#architecture-title').textContent, setup.label);
        assert.equal(page.element('#architecture-image').src, `architectures/${setup.id}.svg`);
        assert.ok(page.element('#architecture-image').alt.includes(setup.components));
        assert.equal(page.element('#architecture-loading').hidden, false);
        assert.equal(page.element('#architecture-image').hidden, true);
        page.fire('#architecture-image', 'load');
        assert.equal(page.element('#architecture-loading').hidden, true);
        assert.equal(page.element('#architecture-image').hidden, false);
        assert.equal(page.element('#architecture-error').hidden, true);
      }
      assert.deepEqual(page.requests, []);
      assert.deepEqual(page.previews, []);
    });

    test('architecture zoom is bounded, survives polling, and fits or resets when the preset changes', () => {
      const page = fixture();
      page.fire('#preview-architecture', 'click');
      page.fire('#architecture-zoom-in', 'click');
      page.context.updateControls();
      assert.equal(page.element('#architecture-zoom').textContent, '125%');
      for (let click = 0; click < 15; click++) page.fire('#architecture-zoom-in', 'click');
      assert.equal(page.element('#architecture-zoom').textContent, '300%');
      assert.equal(page.element('#architecture-image').style.width, '300%');
      assert.equal(page.element('#architecture-image').style.height, '300%');
      assert.equal(page.element('#architecture-zoom-in').disabled, true);
      assert.equal(page.element('#architecture-zoom-out').disabled, false);
      for (let click = 0; click < 15; click++) page.fire('#architecture-zoom-out', 'click');
      assert.equal(page.element('#architecture-zoom').textContent, '50%');
      assert.equal(page.element('#architecture-zoom-out').disabled, true);
      assert.equal(page.element('#architecture-zoom-in').disabled, false);
      page.element('#architecture-viewport').scrollTop = 200;
      page.element('#architecture-viewport').scrollLeft = 120;
      page.fire('#architecture-fit', 'click');
      assert.equal(page.element('#architecture-zoom').textContent, '100%');
      assert.equal(page.element('#architecture-viewport').scrollTop, 0);
      assert.equal(page.element('#architecture-viewport').scrollLeft, 0);
      page.fire('#architecture-zoom-in', 'click');
      page.element('#setup-variant').value = 'configuration-rollout';
      page.fire('#setup-variant', 'change');
      assert.equal(page.element('#architecture-zoom').textContent, '100%');
    });

    test('architecture preview follows saved deployments and remains usable with Docker disconnected', () => {
      const page = fixture({ installed: true });
      page.fire('#preview-architecture', 'click');
      page.state.status.deployment.setup = 'configuration-rollout';
      page.context.updateControls();
      assert.equal(page.element('#architecture-image').src, 'architectures/configuration-rollout.svg');
      page.state.connected = false;
      page.context.updateControls();
      assert.equal(page.element('#preview-architecture').disabled, false);
      page.fire('#close-architecture', 'click');
      assert.equal(page.element('#architecture-panel').hidden, true);
      assert.equal(page.element('#preview-architecture').ariaExpanded, 'false');
      assert.equal(page.element('#preview-architecture').focused, true);
      page.fire('#preview-architecture', 'click');
      let prevented = false;
      page.fire('#architecture-panel', 'keydown', { key: 'Escape', preventDefault() { prevented = true; } });
      assert.equal(prevented, true);
      assert.equal(page.element('#architecture-panel').hidden, true);
    });

    test('architecture image failures show a useful error and reopening retries the selected image', () => {
      const page = fixture();
      page.fire('#preview-architecture', 'click');
      page.fire('#architecture-image', 'error');
      assert.equal(page.element('#architecture-loading').hidden, true);
      assert.equal(page.element('#architecture-image').hidden, true);
      assert.equal(page.element('#architecture-error').hidden, false);
      page.context.updateControls();
      assert.equal(page.element('#architecture-error').hidden, false);
      page.fire('#close-architecture', 'click');
      page.fire('#preview-architecture', 'click');
      assert.equal(page.element('#architecture-error').hidden, true);
      assert.equal(page.element('#architecture-loading').hidden, false);
      page.fire('#architecture-image', 'load');
      assert.equal(page.element('#architecture-image').hidden, false);
    });

    test('the preset picker lists architectures and scenarios with their selected details', () => {
      const page = fixture();
      page.context.renderSetups();
      assert.deepEqual(page.element('#setup-variant').children.map((option) => option.textContent), setups.map((setup) => setup.label));
      for (const setup of setups) {
        page.element('#setup-variant').value = setup.id;
        page.fire('#setup-variant', 'change');
        assert.equal(page.element('#setup-name').textContent, setup.label);
        assert.equal(page.element('#setup-components').textContent, setup.components);
        assert.equal(page.element('#setup-description').textContent, `Best for: ${setup.description}`);
      }
    });

    test('scenario guides follow the selected type and scenario requests preserve its ID', async () => {
      const page = fixture();
      for (const setup of setups.filter((setup) => setup.scenario)) {
        page.element('#setup-variant').value = setup.id;
        page.fire('#setup-variant', 'change');
        assert.equal(page.element('#scenario-guide').hidden, false);
        assert.deepEqual(page.element('#scenario-steps').children.map((step) => step.textContent), setup.scenario.steps);
        assert.equal(page.element('#scenario-success').textContent, `Success: ${setup.scenario.success}`);
        assert.equal(page.datagen.checked, setup.features.includes('datagen'));
        assert.equal(page.datagen.disabled, setup.features.includes('datagen'));
        assert.equal(page.edge.disabled, !['cluster', 'scaled'].includes(setup.preset));
        await page.fire('#deploy-form', 'submit');
        assert.equal(page.previews.at(-1).setup, setup.id);
        page.fire('#cancel-deployment', 'click');
      }
      page.element('#setup-variant').value = 'minimal';
      page.fire('#setup-variant', 'change');
      assert.equal(page.element('#scenario-guide').hidden, true);
      assert.equal(page.element('#scenario-steps').children.length, 0);
    });

    test('hybrid requires Edge once, preserves datagen, and releases Edge on a new selection', async () => {
      const page = fixture();
      page.datagen.checked = true;
      page.element('#setup-variant').value = 'hybrid';
      page.fire('#setup-variant', 'change');
      assert.equal(page.edge.checked, true);
      assert.equal(page.edge.disabled, true);
      assert.equal(page.datagen.checked, true);
      assert.equal(page.datagen.disabled, false);
      assert.equal(page.element('edge-hint').textContent, 'Included in this preset');
      await page.fire('#deploy-form', 'submit');
      assert.equal(page.requests.length, 0);
      assert.deepEqual(page.previews, [{ version: '4.15.0', setup: 'hybrid', features: ['stack', 'edge', 'datagen'], workdir: '/tmp/labs', currentWorkdir: '/tmp/labs', create: false }]);
      page.fire('#cancel-deployment', 'click');
      page.element('#setup-variant').value = 'minimal';
      page.fire('#setup-variant', 'change');
      assert.equal(page.edge.checked, false);
      assert.equal(page.edge.disabled, true);
    });

    test('Edge is optional only for distributed Stream and required for Edge presets', () => {
      const page = fixture();
      for (const id of ['cluster', 'scaled']) {
        page.element('#setup-variant').value = id;
        page.fire('#setup-variant', 'change');
        assert.equal(page.edge.disabled, false);
        page.edge.checked = true;
        page.element('#setup-variant').value = 'minimal';
        page.fire('#setup-variant', 'change');
        assert.equal(page.edge.disabled, true);
        assert.equal(page.edge.checked, false);
        assert.match(page.element('edge-hint').textContent, /needs a Stream Leader/);
        assert.match(page.element('#notice').textContent, /Distributed Stream/);
        assert.deepEqual(Array.from(page.context.selectedFeatures()), ['stack']);
      }
      for (const id of ['edge', 'hybrid']) {
        page.element('#setup-variant').value = id;
        page.fire('#setup-variant', 'change');
        assert.equal(page.edge.checked, true);
        assert.equal(page.edge.disabled, true);
        assert.deepEqual(Array.from(page.context.selectedFeatures()), ['stack', 'edge']);
      }
    });
  } else {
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
  }

  test('an existing deployment restores and locks its preset', () => {
    const page = fixture({ installed: true });
    page.context.updateControls();
    assert.equal(page.element('#setup-variant').value, installedSetup);
    assert.equal(page.element('#setup-variant').disabled, true);
    assert.match(page.element('#setup-hint').textContent, /keeps its preset/);
    page.fire('#preview-architecture', 'click');
    assert.equal(page.element('#architecture-image').src, `architectures/${installedSetup}.svg`);
  });

  test('editing the directory previews the selected version suffix and reviews the base path', async () => {
    const page = fixture();
    page.element('#workdir-base').value = '/tmp/my lab/';
    page.fire('#workdir-base', 'input');
    assert.equal(page.element('#workdir-base').disabled, false);
    assert.equal(page.element('#workdir-preview-label').textContent, 'Will use');
    assert.equal(page.element('#workdir').textContent, `/tmp/my lab_${installedSuffix}`);
    page.state.catalog.versions.push(version);
    page.element('#version').value = version;
    page.fire('#version', 'change');
    assert.equal(page.element('#workdir').textContent, `/tmp/my lab_${suffix}`);
    await page.fire('#deploy-form', 'submit');
    assert.equal(page.previews[0].workdir, '/tmp/my lab/');
    page.fire('#cancel-deployment', 'click');
    page.element('#workdir-base').value = ` /tmp/my lab_${suffix}/ `;
    page.fire('#workdir-base', 'input');
    assert.equal(page.element('#workdir').textContent, `/tmp/my lab_${suffix}`);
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
    page.context.nextStatus.deployment.workdir = `/tmp/accepted_${installedSuffix}`;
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
    const second = { ...first, workdir: `/tmp/other_${installedSuffix}`, workdirBase: '/tmp/other' };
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
    page[extra].checked = true;
    page.element('#deployment-select').value = second.workdir;
    await page.fire('#deployment-select', 'change');
    assert.deepEqual(page.requests, [{ path: 'api/select', data: { workdir: second.workdir, currentWorkdir: first.workdir } }]);
    assert.equal(page.element('#workdir-base').value, second.workdirBase);
    assert.equal(page[extra].checked, false);
    assert.equal(page.state.config.exitMode, 'keep');
    assert.equal(page.element('#deployment-select').children.length, 2);
    assert.ok(page.element('#deployment-target').textContent.includes(`other_${installedSuffix}`));
  });

  test('new deployment unlocks the form while monitoring the existing lab and preserves drafts on polling', async () => {
    const page = fixture({ installed: true });
    page.state.status.deployment.features.push(addon);
    page.state.status.containers = [{ state: 'running', ports: '' }];
    page.context.api = async (path, data) => path === 'api/deploy-preview' ? page.preview(data) : JSON.parse(JSON.stringify(page.state.status));
    await page.context.refreshStatus();
    assert.equal(page[addon].checked, true);
    await page.fire('#new-deployment', 'click');
    assert.equal(page.state.newDeployment, true);
    for (const selector of ['#workdir-base', '#setup-variant', '#version']) assert.equal(page.element(selector).disabled, false);
    assert.equal(page[addon].checked, false);
    assert.equal(page[addon].disabled, false);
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
    assert.equal(page[addon].checked, true);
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
    nextStatus.deployment = { ...nextStatus.deployment, workdir: `/tmp/new_${installedSuffix}`, workdirBase: '/tmp/new' };
    page.context.api = async (path, data) => path === 'api/deploy-preview' ? page.preview(data) : path === 'api/deploy' ? { job: { status: 'running' } } : nextStatus;
    await page.fire('#deploy-form', 'submit');
    assert.equal(page.element('#deploy-error').hidden, true);
    assert.equal(page.state.newDeployment, true);
    await page.fire('#deployment-review-form', 'submit');
    assert.equal(page.state.newDeployment, false);
    assert.equal(page.state.status.deployment.workdir, `/tmp/new_${installedSuffix}`);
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
    selectedStatus.deployment = { ...selectedStatus.deployment, workdir: `/tmp/selected_${installedSuffix}`, workdirBase: '/tmp/selected' };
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
    assert.equal(page.state.status.deployment.workdir, `/tmp/selected_${installedSuffix}`);
    assert.equal(page.element('#workdir-base').value, '/tmp/selected');
  });

  test('new deployment review shows the exact new version, directory and ports before any create', async () => {
    const page = fixture({ installed: true });
    page.context.updateControls();
    page.fire('#new-deployment', 'click');
    page.state.catalog.versions.push(version);
    page.element('#version').value = version;
    page.element('#workdir-base').value = '/tmp/parallel';
    page.context.updateControls();
    assert.match(page.element('#setup-title').textContent, /Create a new deployment/);
    assert.equal(page.element('#setup-mode').textContent, `NEW · ${name} ${version}`);
    assert.ok(page.element('#deploy-button').textContent.includes(`Review new ${name} ${version}`));
    await page.fire('#deploy-form', 'submit');
    assert.equal(page.requests.length, 0);
    assert.equal(page.element('#deployment-dialog').open, true);
    assert.equal(page.element('#deployment-review-title').textContent, `Create NEW deployment — ${name} ${version}`);
    assert.equal(page.element('#deployment-review-workdir').textContent, `/tmp/parallel_${suffix}`);
    assert.match(page.element('#deployment-review-current').textContent, new RegExp(`${name} ${installedVersion}.*/tmp/labs.*continues separately`));
    assert.deepEqual(page.element('#deployment-review-ports').children.map((row) => row.children.map((cell) => cell.textContent)), [
      isCribl ? ['Cribl Leader UI', '10000/tcp', '9000/tcp', 'Enabled'] : ['Elasticsearch', '10200/tcp', '9200/tcp', 'Enabled'],
      isCribl ? ['Edge UI', '10030/tcp', '9000/tcp', 'Reserved for optional component'] : ['MinIO', '10000/tcp', '9000/tcp', 'Reserved for optional component'],
    ]);
    for (const selector of ['#deployment-select', '#new-deployment', '#workdir-base', '#version', '#setup-variant', '#refresh-versions', '#exit-dashboard']) {
      assert.equal(page.element(selector).disabled, true, selector);
    }
    assert.equal(page[addon].disabled, true);
    // Submission uses the reviewed snapshot, even if a field is changed programmatically.
    page.element('#version').value = installedVersion;
    page.element('#workdir-base').value = '/tmp/unreviewed';
    await page.fire('#deployment-review-form', 'submit');
    assert.equal(page.element('#deployment-dialog').open, false);
    assert.deepEqual(JSON.parse(JSON.stringify(page.requests)), [{ path: 'api/deploy', data: {
      version, setup: 'cluster', features: ['stack'], workdir: '/tmp/parallel', currentWorkdir: '/tmp/labs', create: true, portOffset: 1000,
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
    page.element('#version').value = version;
    page.state.catalog.versions.push(version);
    page.context.updateControls();
    await page.fire('#deploy-form', 'submit');
    assert.equal(page.previews.length, 2);
    assert.equal(page.element('#deployment-review-workdir').textContent, `/tmp/draft_${suffix}`);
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
    page.state.status.deployment.workdir = `/tmp/another_${installedSuffix}`;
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
    nextStatus.deployment.workdir = `/tmp/another_${installedSuffix}`;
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
      throw new Error(`Host port ${ports[0].hostPort} is no longer available.`);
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
    page.state.status.deployment.ports = page.preview({ version: installedVersion, workdir: '/tmp/labs' }).ports;
    page.context.renderDeployments();
    assert.equal(page.element('#deployment-ports-empty').hidden, true);
    assert.equal(page.element('#deployment-port-rows').children[0].children[1].textContent, isCribl ? '10000/tcp' : '10200/tcp');
    page.state.status.deployment = { ...page.state.status.deployment, version, workdir: `/tmp/other_${suffix}`, ports: [
      isCribl ? { service: 'Cribl UI', hostPort: 11000, containerPort: 9000, protocol: 'tcp', enabled: true }
        : { service: 'Kibana', hostPort: 7601, containerPort: 5601, protocol: 'tcp', enabled: true },
    ] };
    page.context.renderDeployments();
    assert.equal(page.element('#deployment-port-rows').children.length, 1);
    assert.equal(page.element('#deployment-port-rows').children[0].children[1].textContent, isCribl ? '11000/tcp' : '7601/tcp');
    assert.equal(page.element('#deployment-ports-target').textContent, `${name} ${version} · /tmp/other_${suffix}`);
    page.state.status.deployment.ports = [];
    page.context.renderDeployments();
    assert.equal(page.element('#deployment-ports-empty').hidden, false);
  });

  test('adding components to an existing deployment keeps the direct submission flow', async () => {
    const page = fixture({ installed: true });
    page[addon].checked = true;
    page.context.updateControls();
    await page.fire('#deploy-form', 'submit');
    assert.equal(page.previews.length, 0);
    assert.equal(page.element('#deployment-dialog').open, false);
    assert.equal(page.requests[0].path, 'api/deploy');
    assert.equal(page.requests[0].data.create, false);
    assert.equal(page.requests[0].data.portOffset, undefined);
  });


  test('failed diagram downloads can be retried and Fit restores the zoom and scroll position', () => {
    const page = fixture();
    page.context.updateControls();
    page.fire('#preview-architecture', 'click');
    assert.equal(page.element('#architecture-loading').hidden, false);
    page.fire('#architecture-image', 'error');
    assert.equal(page.element('#architecture-error').hidden, false);
    assert.equal(page.element('#architecture-loading').hidden, true);
    page.element('#architecture-image').src = '';
    page.fire('#architecture-retry', 'click');
    assert.equal(page.element('#architecture-image').src, 'architectures/cluster.svg');
    assert.equal(page.element('#architecture-error').hidden, true);
    page.fire('#architecture-image', 'load');
    assert.equal(page.element('#architecture-image').hidden, false);
    page.fire('#architecture-zoom-in', 'click');
    page.element('#architecture-viewport').scrollLeft = 100;
    page.fire('#architecture-fit', 'click');
    assert.equal(page.element('#architecture-zoom').textContent, '100%');
    assert.equal(page.element('#architecture-viewport').scrollLeft, 0);
    assert.deepEqual(page.requests, []);
  });
});
