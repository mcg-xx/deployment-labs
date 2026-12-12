'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const { test } = require('node:test');
const vm = require('node:vm');
const path = require('node:path');

const source = fs.readFileSync(path.join(__dirname, '../deployment_labs/keycloak/ui/app.js'), 'utf8');

function lab() {
  const context = vm.createContext({});
  vm.runInContext(source, context);
  return context;
}

test('Keycloak uses the correct local links for the matching service only', () => {
  const page = lab();
  const link = (service, url) => page.serviceLink({ service, serviceUrl: url });
  assert.equal(link('keycloak', 'http://127.0.0.1:8080/admin/').primary, true);
  assert.equal(link('demo', 'http://127.0.0.1:8100/').primary, false);
  for (const url of ['http://127.0.0.1:8100/admin/', 'http://127.0.0.1:99999/', 'javascript:example',
    'http://127.0.0.1:8100/?x', 'http://example.test:8100/', 'http://127.0.0.1:8000@elsewhere/']) {
    assert.equal(link('demo', url), null);
  }
  assert.equal(link('reports', 'http://127.0.0.1:8100/'), null);
});

test('Latest run retains both SSO clients, then resets after logout', () => {
  const page = lab();
  const events = names => names.split(' ').map(event => ({ event }));
  const items = events('CODE_REQUEST LOGIN CODE_REQUEST LOGIN CODE_TO_TOKEN SILENT_REQUEST LOGIN SESSION_REUSED');
  assert.deepEqual(page.latestRun(items), items.slice(2));
  items.push(...events('LOGOUT'));
  assert.deepEqual(page.latestRun(items), items.slice(2));
  items.push(...events('SILENT_REQUEST LOGIN_REQUIRED'));
  assert.deepEqual(page.latestRun(items), items.slice(-2));
  assert.deepEqual(page.latestRun([]), []);
});

test('A stopped minimal deployment explains why adding the apps is unavailable', () => {
  const page = lab();
  page.state = { status: { deployment: { features: ['stack'] }, containers: [] } };
  assert.equal(page.componentIssue('apps', {}, null), '');
  const keycloak = { service: 'keycloak', state: 'exited', health: '' };
  page.state.status.containers.push(keycloak);
  assert.match(page.componentIssue('apps', {}, '26.8.2'), /Start Keycloak/);
  Object.assign(keycloak, { state: 'running', health: 'healthy' });
  assert.equal(page.componentIssue('apps', {}, '26.8.2'), '');
});

test('Verification, denied permissions and failed sign-in give independent verdicts', () => {
  const page = lab();
  const request = { stage: 'Request', outcome: 'Started', event: 'CODE_REQUEST' };
  const error = { stage: 'Sign-in', outcome: 'Failed', event: 'LOGIN_ERROR', details: { error: 'invalid_user_credentials' } };
  const verified = { stage: 'Identity', outcome: 'Verified', subject: 'alice', event: 'IDENTITY_VERIFIED' };
  const read = { stage: 'Authorization', event: 'ACCESS_CHECK', details: { action: 'read', status: 200 } };
  const publish = { stage: 'Authorization', event: 'ACCESS_CHECK', details: { action: 'publish', status: 403 } };
  const finished = [request, verified, read, publish];
  assert.equal(page.summarize(finished).authentication, 'alice verified');
  assert.equal(page.summarize(finished).authorization, 'Read 200 · Publish 403');
  assert.equal(page.summarize([...finished, request]).authorization, 'No decision observed');
  assert.equal(page.summarize([...finished, request, error]).authentication, 'Failed · invalid_user_credentials');
  assert.equal(page.summarize([...finished, request, error]).authorization, 'No decision observed');
  const missing = { ...read, details: { action: 'read', status: 401 } };
  assert.equal(page.summarize([verified, missing, read, publish]).authorization, 'No token 401 · Read 200 · Publish 403');
  assert.match(page.summarize([{ ...verified, event: 'SESSION_REUSED' }]).authentication, /Same session/);
  assert.match(page.summarize([verified, { stage: 'Authorization', event: 'API_ERROR' }]).authorization, /unavailable/);
});

test('A pending event request cannot populate a newly selected lab', async () => {
  const page = lab();
  const nodes = {};
  page.$ = selector => nodes[selector] ||= {};
  page.document = { hidden: false };
  page.state = { status: {} };
  page.activeWorkdir = () => '/first';
  page.updateWorkflowControls = () => {};
  let respond;
  page.api = () => new Promise(resolve => { respond = resolve; });
  vm.runInContext("Object.assign(view, { page: 'workflows', target: 'first' });", page);
  const reading = page.refreshEvents();
  vm.runInContext("view.target = 'second';", page);
  respond({ workdir: '/first', events: [{ event: 'LOGIN' }] });
  await reading;
  assert.equal(vm.runInContext('view.events.length', page), 0);
});
