'use strict';

const assert = require('node:assert/strict');
const { test } = require('node:test');
const vm = require('node:vm');
const forEachDashboard = require('./dashboard_source');

forEachDashboard(({ source, html, name, product, version, suffix, isCribl }) => {
  function fixture(initialPath = '/', fetch = async () => ({ ok: true, json: async () => ({ docker: { available: true, error: null }, images: [] }) })) {
    let currentUrl = new URL(initialPath, 'http://localhost:8080');
    let activeElement = null;
    let historyIndex = 0;
    const entries = [currentUrl.href];
    const listeners = {};
    const nodes = [];
    function node(tagName = 'div', attributes = {}, parentElement = null) {
      const element = {
        tagName: tagName.toUpperCase(), attributes, parentElement, children: [], listeners: {},
        value: '', textContent: '', hidden: 'hidden' in attributes, disabled: 'disabled' in attributes,
        className: attributes.class || '', dataset: {},
        set innerHTML(value) { throw new Error(`HTML interpolation is unsafe: ${value}`); },
        get href() { return new URL(attributes.href, currentUrl).href; },
        get pathname() { return new URL(this.href).pathname; },
        setAttribute(name, value) { attributes[name] = String(value); },
        getAttribute(name) { return attributes[name] ?? null; },
        removeAttribute(name) { delete attributes[name]; },
        addEventListener(event, handler) { this.listeners[event] = handler; },
        append(...children) { this.children.push(...children); },
        replaceChildren(...children) { this.children = children; },
        focus() { activeElement = this; },
      };
      element.classList = {
        contains(value) { return element.className.split(/\s+/).includes(value); },
        toggle(value, enabled) {
          const classes = new Set(element.className.split(/\s+/).filter(Boolean));
          if (enabled ?? !classes.has(value)) classes.add(value); else classes.delete(value);
          element.className = [...classes].join(' ');
        },
      };
      for (const [name, value] of Object.entries(attributes)) {
        if (name.startsWith('data-')) element.dataset[name.slice(5).replace(/-([a-z])/g, (_, letter) => letter.toUpperCase())] = value;
      }
      return element;
    }
    const stack = [];
    for (const match of html.matchAll(/<!--[\s\S]*?-->|<\/?([a-z][\w:-]*)\b([^>]*?)>/gi)) {
      if (!match[1]) continue;
      if (match[0].startsWith('</')) { stack.pop(); continue; }
      const attributes = Object.fromEntries([...match[2].matchAll(/([\w:-]+)(?:="([^"]*)")?/g)].map(([, name, value]) => [name, value || '']));
      const element = node(match[1], attributes, stack.at(-1));
      nodes.push(element);
      element.parentElement?.append(element);
      if (!match[0].endsWith('/>') && !['meta', 'link', 'input', 'br', 'hr', 'img'].includes(match[1])) stack.push(element);
    }
    function matches(element, selector) {
      if (selector.startsWith('#')) return element.attributes.id === selector.slice(1);
      if (selector.startsWith('.')) return element.classList.contains(selector.slice(1));
      const attribute = selector.match(/^\[([^=\]]+)(?:="([^"]*)")?\]$/);
      return attribute && attribute[1] in element.attributes && (attribute[2] === undefined || element.attributes[attribute[1]] === attribute[2]);
    }
    const document = {
      title: '',
      get activeElement() { return activeElement; },
      querySelector: (selector) => nodes.find((element) => matches(element, selector)),
      querySelectorAll: (selector) => nodes.filter((element) => matches(element, selector)),
      createElement: node,
    };
    const history = {
      pushState(_state, _unused, url) {
        currentUrl = new URL(url, currentUrl);
        entries.splice(++historyIndex, entries.length, currentUrl.href);
      },
      replaceState(_state, _unused, url) {
        currentUrl = new URL(url, currentUrl);
        entries[historyIndex] = currentUrl.href;
      },
    };
    const window = { get location() { return currentUrl; }, history, addEventListener(event, handler) { listeners[event] = handler; }, scrollTo() {} };
    const context = vm.createContext({ document, window, history, URL, fetch, get location() { return currentUrl; } });
    vm.runInContext(source, context);
    context.initializeNavigation();
    const pages = document.querySelectorAll('[data-page]');
    const navigation = document.querySelectorAll('.nav-item');
    return {
      context, document, pages, navigation, entries,
      element: document.querySelector,
      get pathname() { return currentUrl.pathname; },
      visible(element) {
        for (let ancestor = element; ancestor; ancestor = ancestor.parentElement) if (ancestor.hidden) return false;
        return true;
      },
      click(url, overrides = {}) {
        const link = nodes.find((element) => 'data-navigation' in element.attributes && element.pathname === url);
        assert.ok(link, `navigation link for ${url}`);
        const event = { button: 0, defaultPrevented: false, preventDefault() { this.defaultPrevented = true; }, ...overrides };
        link.listeners.click(event);
        return event;
      },
      traverse(offset) {
        historyIndex += offset;
        currentUrl = new URL(entries[historyIndex]);
        listeners.popstate();
      },
    };
  }

  test('the hidden architecture preview shares the Monitor column and its toggle belongs to Configure', () => {
    const page = fixture();
    const panel = page.element('#architecture-panel');
    const column = page.element('.monitor-column');
    assert.equal(panel.hidden, true);
    assert.equal(panel.parentElement, column);
    assert.equal(column.children[0], panel);
    assert.equal(column.children[1], page.element('.containers-panel'));
    const preview = page.element('#preview-architecture');
    assert.equal(preview.tagName, 'BUTTON');
    assert.equal(preview.getAttribute('type'), 'button');
    assert.equal(preview.getAttribute('aria-controls'), 'architecture-panel');
    assert.equal(preview.getAttribute('aria-expanded'), 'false');
    assert.equal(preview.parentElement.parentElement, page.element('#deploy-form'));
    panel.hidden = false;
    page.click('/activity');
    assert.equal(page.visible(panel), false);
  });

  for (const [pathname, pageName, title] of [['/', 'overview', isCribl ? 'Deployment overview' : 'Stack overview'], ['/ports', 'ports', 'Port assignments'], ['/images', 'images', 'Docker images'], ['/activity', 'activity', 'Activity']]) {
    test(`${pathname} opens only its page and marks the matching navigation item`, () => {
      const page = fixture(pathname);
      assert.ok(page.pages.length >= 4);
      for (const section of page.pages) assert.equal(section.hidden, section.dataset.page !== pageName);
      assert.equal(page.element('#page-title').textContent, title);
      assert.match(page.document.title, new RegExp(title));
      for (const link of page.navigation) {
        const active = link.pathname === pathname;
        assert.equal(link.classList.contains('active'), active);
        assert.equal(link.getAttribute('aria-current'), active ? 'page' : null);
      }
      assert.equal(page.visible(page.element('#setup')), pageName === 'overview');
      assert.equal(page.visible(page.element('#container-rows')), pageName === 'overview');
      assert.equal(page.visible(page.element('#deployment-ports-panel')), pageName === 'ports');
      assert.equal(page.visible(page.element('#ports-deployment-select')), pageName === 'ports');
      assert.equal(page.visible(page.element('#images-panel')), pageName === 'images');
      assert.equal(page.visible(page.element('#activity')), pageName === 'activity');
    });
  }

  test('navigation preserves setup and search drafts through back and forward', () => {
    const page = fixture();
    const workdir = page.element('#workdir-base');
    workdir.value = '/tmp/my unfinished lab';
    page.element('#container-search').value = 'es01';
    assert.equal(page.click('/ports').defaultPrevented, true);
    assert.equal(page.pathname, '/ports');
    assert.equal(page.document.activeElement, page.element('#main'));
    page.click('/images');
    assert.equal(page.pathname, '/images');
    page.click('/activity');
    assert.equal(page.pathname, '/activity');
    page.traverse(-1);
    assert.equal(page.pathname, '/images');
    assert.equal(page.element('#images-panel').hidden, false);
    page.traverse(-1);
    assert.equal(page.pathname, '/ports');
    assert.equal(page.element('#deployment-ports-panel').hidden, false);
    page.traverse(-1);
    assert.equal(page.pathname, '/');
    assert.equal(page.element('#overview-page').hidden, false);
    page.traverse(1);
    assert.equal(page.pathname, '/ports');
    assert.equal(page.element('#workdir-base'), workdir);
    assert.equal(workdir.value, '/tmp/my unfinished lab');
    assert.equal(page.element('#container-search').value, 'es01');
    const previousEntries = page.entries.length;
    page.click('/ports');
    assert.equal(page.entries.length, previousEntries);
  });

  test('the shared action banner links to Activity from every page without losing drafts', () => {
    for (const pathname of ['/', '/ports', '/images', '/activity']) {
      const page = fixture(pathname);
      const state = vm.runInContext('state', page.context);
      state.config = { features: [] };
      state.status = { job: { id: 'completed-action', status: 'succeeded', phase: 'completed', feature: 'stack', logs: [] } };
      page.context.renderJob();
      assert.equal(page.visible(page.element('#notice-bar')), true, pathname);
      assert.equal(page.visible(page.element('#notice-job')), true, pathname);
      assert.equal(page.element('#notice-job-title').textContent, 'Action completed');
      const link = page.element('#notice-activity-link');
      assert.equal(page.visible(link), true, pathname);
      assert.equal(link.pathname, '/activity');
      const click = (overrides = {}) => {
        const event = { button: 0, defaultPrevented: false, preventDefault() { this.defaultPrevented = true; }, ...overrides };
        link.listeners.click(event);
        return event;
      };
      for (const overrides of [{ ctrlKey: true }, { metaKey: true }, { shiftKey: true }, { altKey: true }, { button: 1 }]) {
        assert.equal(click(overrides).defaultPrevented, false);
        assert.equal(page.pathname, pathname);
        assert.equal(page.entries.length, 1);
      }
      page.element('#workdir-base').value = '/tmp/unfinished deployment';
      assert.equal(click().defaultPrevented, true);
      assert.equal(page.pathname, '/activity');
      assert.equal(page.visible(page.element('#activity')), true);
      assert.equal(page.document.activeElement, page.element('#main'));
      assert.equal(page.entries.length, pathname === '/activity' ? 1 : 2);
      assert.equal(page.element('#workdir-base').value, '/tmp/unfinished deployment');
      assert.equal(page.visible(page.element('#notice-bar')), true);
    }
  });

  test('images page loads image versions safely and supports manual refresh', async () => {
    let requests = 0;
    const images = [
      { repository: 'registry.example:5000/team/search', tag: version, id: 'sha256:abc123', size: '1.4GB' },
      { repository: '<none>', tag: '<none>', id: 'sha256:untagged', size: '100MB' },
      { repository: '<img src=x onerror=alert(1)>', tag: '<script>alert(1)</script>', id: 'sha256:<custom>', size: '2MB' },
    ];
    const page = fixture('/images', async (url) => {
      assert.equal(url, 'api/images');
      requests += 1;
      return { ok: true, json: async () => ({ docker: { available: true, error: null }, images }) };
    });
    assert.equal(page.element('#images-loading').hidden, false);
    assert.equal(page.element('#refresh-images').disabled, true);
    await page.context.refreshImages();
    assert.equal(requests, 1);
    assert.equal(String(page.element('#image-count').textContent), '3');
    const rows = page.element('#image-rows').children;
    assert.deepEqual(rows.map((row) => row.children.slice(1).map((cell) => cell.textContent)), [
      [version, 'sha256:abc123', '1.4GB'],
      ['Untagged', 'sha256:untagged', '100MB'],
      ['<script>alert(1)</script>', 'sha256:<custom>', '2MB'],
    ]);
    for (const [index, name] of ['search', 'Untagged image', images[2].repository].entries()) {
      const identity = rows[index].children[0];
      assert.equal(identity.rowSpan, 1);
      assert.equal(identity.className, 'image-group-identity');
      const [logo, copy] = identity.children[0].children;
      assert.equal(logo.src, 'icons/docker.svg');
      assert.deepEqual(copy.children.map((child) => child.textContent), [name, images[index].repository]);
      assert.ok(copy.children.every((child) => child.children.length === 0));
      assert.ok(rows[index].children.slice(1).every((cell) => cell.children.length === 0));
    }
    assert.equal(page.element('#images-empty').hidden, true);
    assert.equal(page.element('#images-error').hidden, true);
    assert.equal(page.element('#images-loading').hidden, true);
    assert.equal(page.element('#refresh-images').disabled, false);
    const refreshed = page.element('#refresh-images').listeners.click();
    assert.equal(page.element('#images-loading').hidden, true);
    assert.equal(page.element('#image-rows').children.length, 3);
    await refreshed;
    assert.equal(requests, 2);
    assert.equal(page.element('#image-rows').children.length, 3);
    assert.notEqual(page.element('#image-rows').children[0], rows[0]);
  });

  test('images group nonadjacent versions by repository and keep each tag paired with its image details', async () => {
    const repository = isCribl ? 'cribl/cribl' : 'docker.elastic.co/elasticsearch/elasticsearch';
    const secondary = isCribl ? 'registry.example/cribl/cribl' : 'docker.elastic.co/kibana/kibana';
    const otherId = isCribl ? 'cribl' : 'kibana';
    const [older, newer, replacement] = isCribl ? ['4.20.2', '4.20.5', '4.21.0'] : ['9.4.2', '9.4.5', '9.5.0'];
    let images = [
      { repository, tag: older, id: 'older', size: '2.5GB' },
      { repository: secondary, tag: older, id: otherId, size: '2.6GB' },
      { repository, tag: newer, id: 'newer', size: '2.51GB' },
      { repository, tag: 'latest', id: 'newer', size: '2.51GB' },
    ];
    const page = fixture('/images', async () => ({ ok: true, json: async () => ({ docker: { available: true }, images }) }));
    await page.context.refreshImages();
    assert.equal(String(page.element('#image-count').textContent), '4');
    const rows = page.element('#image-rows').children;
    assert.equal(rows.length, 4);
    assert.equal(rows[0].children[0].rowSpan, 3);
    assert.equal(rows[3].children[0].rowSpan, 1);
    assert.deepEqual(rows.map((row) => row.children.length), [4, 3, 3, 4]);
    assert.deepEqual(rows.map((row) => row.className), ['image-group-start', '', '', 'image-group-start']);
    assert.deepEqual(rows.map((row) => row.children.slice(row.children.length === 4 ? 1 : 0).map((cell) => cell.textContent)), [
      [older, 'older', '2.5GB'],
      [newer, 'newer', '2.51GB'],
      ['latest', 'newer', '2.51GB'],
      [older, otherId, '2.6GB'],
    ]);
    assert.equal(rows[0].children[0].children[0].children[1].children[1].textContent, repository);
    assert.equal(rows[3].children[0].children[0].children[1].children[1].textContent, images[1].repository);
    images = [{ repository, tag: replacement, id: 'replacement', size: '2.7GB' }];
    await page.element('#refresh-images').listeners.click();
    const refreshed = page.element('#image-rows').children;
    assert.equal(refreshed.length, 1);
    assert.equal(refreshed[0].children[0].rowSpan, 1);
    assert.deepEqual(refreshed[0].children.slice(1).map((cell) => cell.textContent), [replacement, 'replacement', '2.7GB']);
    assert.equal(String(page.element('#image-count').textContent), '1');
  });

  test('image groups show product names and the existing product logos beside their repositories', async () => {
    const products = isCribl ? [
      ['cribl/cribl', 'Cribl Stream / Edge', 'cribl.svg'],
      ['registry.example/team/cribl', 'Cribl Stream / Edge', 'cribl.svg'],
      ['registry.example/team/cribl-edge', 'Cribl Edge', 'cribl-edge.svg'],
      ['registry.example/team/custom-source', 'custom-source', 'docker.svg'],
    ] : [
      ['docker.elastic.co/elasticsearch/elasticsearch', 'Elasticsearch', 'elasticsearch.svg'],
      ['docker.elastic.co/kibana/kibana', 'Kibana', 'kibana.svg'],
      ['docker.elastic.co/beats/metricbeat', 'Metricbeat', 'metricbeat.svg'],
      ['docker.elastic.co/beats/filebeat', 'Filebeat', 'filebeat.svg'],
      ['docker.elastic.co/elastic-agent/elastic-agent-complete', 'Elastic Agent', 'elastic-agent.svg'],
      ['docker.elastic.co/enterprise-search/enterprise-search', 'Enterprise Search', 'enterprise-search.svg'],
      ['docker.elastic.co/apm/apm-server', 'APM Server', 'apm-server.svg'],
      ['minio/minio', 'MinIO', 'minio.svg'],
      ['cgr.dev/chainguard/minio-client', 'MinIO Client', 'minio.svg'],
      ['minio/mc', 'MinIO Client', 'minio.svg'],
      ['osixia/openldap', 'OpenLDAP', 'openldap.gif'],
      ['registry.example/team/custom-search', 'custom-search', 'docker.svg'],
    ];
    const images = products.map(([repository], index) => ({ repository, tag: 'latest', id: String(index), size: '1GB' }));
    const page = fixture('/images', async () => ({ ok: true, json: async () => ({ docker: { available: true }, images }) }));
    await page.context.refreshImages();
    for (const [index, [repository, name, logoFile]] of products.entries()) {
      const identity = page.element('#image-rows').children[index].children[0].children[0];
      assert.equal(identity.className, 'container-identity');
      const [logo, copy] = identity.children;
      assert.equal(logo.tagName, 'IMG');
      assert.equal(logo.className, 'container-logo');
      assert.equal(logo.src, `icons/${logoFile}`);
      assert.equal(logo.alt, '');
      assert.equal(logo.width, 32);
      assert.equal(logo.height, 32);
      assert.equal(copy.className, 'container-copy');
      assert.deepEqual(copy.children.map((child) => [child.className, child.textContent]), [
        ['container-name', name], ['container-image', repository],
      ]);
    }
  });

  test('images errors clear stale rows and recover to an empty result', async () => {
    let result = { docker: { available: true, error: null }, images: [{ repository: 'search', tag: version, id: 'abc', size: '1GB' }] };
    const page = fixture('/images', async () => {
      if (result instanceof Error) throw result;
      return { ok: true, json: async () => result };
    });
    await page.context.refreshImages();
    assert.equal(page.element('#image-rows').children.length, 1);
    for (const failure of [{ docker: { available: false, error: 'Docker daemon is unavailable.' }, images: [] }, new Error('Connection refused.')]) {
      result = failure;
      await page.context.refreshImages();
      assert.equal(page.element('#image-rows').children.length, 0);
      assert.equal(page.element('#image-count').textContent, '—');
      assert.equal(page.element('#images-empty').hidden, true);
      assert.equal(page.element('#images-error').hidden, false);
      assert.ok(page.element('#images-error').textContent.includes(failure.message || failure.docker.error));
      assert.equal(page.element('#refresh-images').disabled, false);
    }
    result = { docker: { available: true, error: null }, images: [] };
    await page.context.refreshImages();
    assert.equal(String(page.element('#image-count').textContent), '0');
    assert.equal(page.element('#images-empty').hidden, false);
    assert.equal(page.element('#images-error').hidden, true);
  });

  test('image refreshes share the pending request across navigation', async () => {
    let resolveRequest;
    let requests = 0;
    const page = fixture('/images', () => {
      requests += 1;
      return new Promise((resolve) => { resolveRequest = resolve; });
    });
    const pending = page.context.refreshImages();
    page.click('/ports');
    page.click('/images');
    assert.equal(page.context.refreshImages(), pending);
    assert.equal(requests, 1);
    assert.equal(page.element('#refresh-images').disabled, true);
    resolveRequest({ ok: true, json: async () => ({ docker: { available: true, error: null }, images: [] }) });
    await pending;
    assert.equal(page.pathname, '/images');
    assert.equal(page.element('#images-loading').hidden, true);
    assert.equal(page.element('#refresh-images').disabled, false);
  });

  test('modified navigation clicks keep the browser default behavior', () => {
    const page = fixture();
    for (const overrides of [{ ctrlKey: true }, { metaKey: true }, { shiftKey: true }, { altKey: true }, { button: 1 }]) {
      assert.equal(page.click('/activity', overrides).defaultPrevented, false);
      assert.equal(page.pathname, '/');
    }
    assert.equal(page.entries.length, 1);
  });

  const service = isCribl ? 'Cribl UI' : 'Kibana';
  const optional = isCribl ? 'Edge UI' : 'MinIO';
  const containerPort = isCribl ? 9000 : 5601;
  const forwardedPort = containerPort + 2000;

  test('deployment updates keep ports isolated and show a useful empty ports page', () => {
    const page = fixture();
    const state = vm.runInContext('state', page.context);
    state.connected = true;
    state.config = { workdir: `/tmp/selected_${suffix}` };
    state.status = { deployment: { version, workdir: `/tmp/selected_${suffix}`, ports: [
      { service, hostPort: forwardedPort, containerPort, protocol: 'tcp', enabled: true },
    ] } };
    page.context.renderDeployments();
    assert.equal(page.element('#deployment-ports-panel').hidden, true);
    assert.equal(page.element('#deployment-ports-empty').hidden, true);
    assert.equal(page.element('#deployment-port-rows').children[0].children[1].textContent, `${forwardedPort}/tcp`);
    page.click('/ports');
    assert.equal(page.element('#deployment-ports-panel').hidden, false);
    state.status.deployment.ports = [];
    page.context.renderDeployments();
    assert.equal(page.element('#deployment-ports-panel').hidden, false);
    assert.equal(page.element('#deployment-ports-empty').hidden, false);
    assert.equal(page.element('#deployment-port-rows').children.length, 0);
    page.click('/activity');
    page.context.renderDeployments();
    assert.equal(page.element('#deployment-ports-panel').hidden, true);
    assert.equal(page.element('#activity-target').textContent, `${name} ${version} · /tmp/selected_${suffix}`);
  });

  test('the ports picker browses stopped labs without changing controls, activity or exit behavior', () => {
    const page = fixture('/ports', () => { throw new Error('Browsing saved ports must not send a request'); });
    const state = vm.runInContext('state', page.context);
    const running = { version, workdir: `/tmp/running_${suffix}`, runtimeStatus: 'UP', ports: [
      { service, hostPort: containerPort, containerPort, protocol: 'tcp', enabled: true },
    ] };
    const stopped = { version, workdir: `/tmp/stopped_${suffix}`, runtimeStatus: 'STOPPED', ports: [
      { service, hostPort: forwardedPort, containerPort, protocol: 'tcp', enabled: true },
      { service: optional, hostPort: 11000, containerPort: 9000, protocol: 'tcp', enabled: false },
    ] };
    const job = { status: 'running' };
    state.connected = true;
    state.config = { workdir: running.workdir, exitMode: 'delete-images' };
    state.status = { deployment: running, deployments: [running, stopped], job };
    page.context.renderDeployments();
    const select = page.element('#ports-deployment-select');
    assert.equal(select.disabled, false);
    assert.equal(select.value, running.workdir);
    assert.deepEqual(select.children.map((option) => option.textContent), [
      `UP · ${version} · /tmp/running_${suffix}`, `STOPPED · ${version} · /tmp/stopped_${suffix}`,
    ]);
    select.value = stopped.workdir;
    select.listeners.change();
    assert.equal(select.className, 'deployment-status-stopped');
    assert.equal(page.element('#deployment-ports-target').textContent, `${name} ${version} · /tmp/stopped_${suffix}`);
    assert.deepEqual(page.element('#deployment-port-rows').children.map((row) => row.children.map((cell) => cell.textContent)), [
      [service, `${forwardedPort}/tcp`, `${containerPort}/tcp`, 'Enabled'],
      [optional, '11000/tcp', '9000/tcp', 'Reserved for optional component'],
    ]);
    assert.equal(state.status.deployment, running);
    assert.equal(state.status.job, job);
    assert.equal(state.config.exitMode, 'delete-images');
    assert.equal(page.element('#deployment-select').value, running.workdir);
    assert.equal(page.element('#activity-target').textContent, `${name} ${version} · /tmp/running_${suffix}`);
    page.click('/');
    stopped.ports[0].hostPort = 8601;
    page.context.renderDeployments();
    page.click('/ports');
    assert.equal(select.value, stopped.workdir);
    assert.equal(page.element('#deployment-port-rows').children[0].children[1].textContent, '8601/tcp');
  });

  test('saved ports can be browsed with Docker unavailable or the dashboard disconnected', () => {
    const page = fixture('/ports', () => { throw new Error('Browsing saved ports must not send a request'); });
    const state = vm.runInContext('state', page.context);
    const labs = [containerPort, forwardedPort].map((hostPort, index) => ({
      version, workdir: `/tmp/lab${index}_${suffix}`, runtimeStatus: 'UNKNOWN',
      ports: [{ service, hostPort, containerPort, protocol: 'tcp', enabled: true }],
    }));
    state.config = { workdir: labs[0].workdir };
    state.status = { deployment: labs[0], deployments: labs, docker: { available: false } };
    for (const connected of [true, false]) {
      state.connected = connected;
      page.context.renderDeployments();
      const select = page.element('#ports-deployment-select');
      assert.equal(select.disabled, false);
      for (const lab of labs) {
        select.value = lab.workdir;
        select.listeners.change();
        assert.equal(select.value, lab.workdir);
        assert.match(select.children[0].textContent, /^UNKNOWN/);
        assert.equal(page.element('#deployment-port-rows').children[0].children[1].textContent, `${lab.ports[0].hostPort}/tcp`);
        assert.equal(page.element('#deployment-ports-target').textContent.includes('Dashboard disconnected'), !connected);
      }
    }
    state.status.deployments = [labs[0]];
    page.context.renderDeployments();
    assert.equal(page.element('#ports-deployment-select').value, labs[0].workdir);
    assert.equal(page.element('#deployment-port-rows').children[0].children[1].textContent, `${containerPort}/tcp`);
  });

  test('product pages preserve their URL prefix across navigation and history', () => {
    const page = fixture(`/${product}/activity`);
    assert.equal(page.element('#activity').hidden, false);
    assert.equal(page.element('.switch-product').pathname, '/');
    page.click(`/${product}/ports`);
    assert.equal(page.pathname, `/${product}/ports`);
    assert.equal(page.element('#deployment-ports-panel').hidden, false);
    page.click(`/${product}/`);
    assert.equal(page.pathname, `/${product}/`);
    assert.equal(page.element('#overview-page').hidden, false);
    page.traverse(-1);
    assert.equal(page.pathname, `/${product}/ports`);
    assert.equal(page.element('#deployment-ports-panel').hidden, false);
  });

  test('Activity has a Close action returning to Overview without changing the deployment', () => {
    const page = fixture('/activity');
    const close = page.element('#close-activity');
    assert.ok(page.visible(close));
    close.listeners.click({ button: 0, preventDefault() {} });
    assert.equal(page.pathname, '/');
    assert.equal(page.visible(close), false);
    assert.ok(page.visible(page.element('#deploy-form')));
    page.traverse(-1);
    assert.ok(page.visible(close));
  });
});
