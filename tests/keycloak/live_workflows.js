'use strict';

// Opt in with an existing local Identity lab. This uses fresh browser contexts,
// generates real lab events and leaves the deployment and its configuration intact.
const { chromium } = require('playwright');
const assert = require('node:assert/strict');

const port = Number(process.argv[2] || 8765);
assert.ok(Number.isInteger(port) && port > 0 && port <= 65535);
const dashboard = 'http://127.0.0.1:' + port;
let step = 'open the dashboard';

async function exercise(browser, flow, account, expected) {
  const context = await browser.newContext();
  try {
    await context.grantPermissions(['clipboard-write', 'clipboard-read'], { origin: dashboard });
    const page = await context.newPage();
    page.setDefaultTimeout(20000);
    await page.goto(dashboard + '/keycloak/workflows');
    await page.locator('#flow-picker button[value="' + flow + '"]').click();
    await page.locator('#flow-launch').waitFor();
    await page.locator('.flow-diagram summary').click();
    await page.locator('#sequence-image').evaluate(node => node.decode());
    assert.equal(await page.locator('#sequence-link').getAttribute('href'), 'architectures/' + flow + '.svg');
    const [issuer, apps] = await page.evaluate(() => state.status.deployment.ports.map(item => 'http://127.0.0.1:' + item.hostPort));
    assert.equal(new URL(await page.locator('#flow-launch').getAttribute('href')).origin, apps);
    let password;
    if (account) {
      step = 'copy the demo password';
      await page.locator('#copy-' + account).click();
      await page.waitForFunction(() => document.querySelector('#notice').textContent.includes('copied to clipboard'));
      password = await page.evaluate(() => navigator.clipboard.readText());
      assert.ok(password.length >= 32);
    }

    await page.waitForFunction(() => document.querySelector('#event-updated').textContent);
    const previous = await page.locator('#event-list time').evaluateAll(nodes => nodes.at(-1)?.dateTime || '');
    step = 'launch ' + flow;
    const [client] = await Promise.all([context.waitForEvent('page'), page.locator('#flow-launch').click()]);
    if (account) {
      step = 'sign in to Keycloak';
      await client.waitForURL(url => url.origin === issuer);
      await client.locator('#username').fill(account);
      if (flow === 'sso') {
        await client.locator('#password').fill('incorrect-demo-password');
        await client.locator('#kc-login').click();
        await client.getByText('Invalid username or password.', { exact: false }).first().waitFor();
        await client.locator('#username').fill(account);
      }
      await client.locator('#password').fill(password);
      await client.locator('#kc-login').click();
    }
    await client.waitForURL(apps + '/result');
    step = 'check the verified identity and decisions';
    assert.match(await client.locator('.verified').innerText(), /Verified/);
    const decisions = await client.locator('.check b').allTextContents();
    assert.deepEqual(decisions.map(label => parseInt(label, 10)), expected);
    const facts = () => client.locator('dl div').evaluateAll(rows => Object.fromEntries(rows.map(row =>
      [row.querySelector('dt').textContent, row.querySelector('dd').textContent])));
    const first = await facts();
    if (flow === 'saml') {
      assert.equal(first.NameID, account);
      assert.equal(first['Assertion · audience'], 'lab-saml');
    } else {
      assert.equal(first['Access token · audience'], 'reports-api');
      if (account) assert.equal(first['ID token · audience'], flow === 'sso' ? 'lab-app-a' : 'lab-oidc');
      else assert.equal(first.Grant, 'client_credentials');
    }
    if (flow === 'sso') {
      step = 'verify silent sign-in in App B';
      await client.locator('a.primary').click();
      await client.getByText('Same session as App A').waitFor();
      assert.equal(await client.locator('#password').count(), 0);
      const second = await facts();
      assert.equal(second['ID token · audience'], 'lab-app-b');
      assert.match(second['Session fingerprint'], /^[0-9a-f]{10}$/);
      assert.equal(first['Session fingerprint'], second['Session fingerprint']);
    }
    step = 'verify the event timeline';
    await page.bringToFront();
    await page.locator('#refresh-events').click();
    const event = { oidc: 'IDENTITY_VERIFIED', sso: 'SESSION_REUSED', saml: 'ASSERTION_VERIFIED', oauth2: 'SERVICE_VERIFIED' }[flow];
    await page.locator('#event-list strong').filter({ hasText: event }).first().waitFor();
    await page.waitForFunction(previous => {
      const current = Array.from(document.querySelectorAll('#event-list time')).at(-1)?.dateTime;
      return current && current > previous && document.querySelector('#authz-summary').textContent.includes('Publish');
    }, previous);
    const text = await page.locator('#authz-summary').innerText();
    assert.ok(text.includes('Publish ' + expected.at(-1)));
    if (flow === 'sso') {
      assert.ok((await page.locator('#event-list').innerText()).includes('LOGIN_ERROR'));
      step = 'end the session and confirm that silent sign-in now fails';
      await client.locator('a[href="/logout"]').click();
      await client.locator('#kc-logout').click();
      await client.waitForURL(apps + '/');
      const response = await client.goto(apps + '/sso/b');
      assert.equal(response.status(), 401);
      assert.match(await client.locator('body').innerText(), /login_required/);
    }
    step = 'check the filtered, redacted export';
    await page.locator('#event-source').selectOption({ label: 'Keycloak' });
    await page.locator('#event-range').selectOption('history');
    const [download] = await Promise.all([page.waitForEvent('download'), page.locator('#export-events').click()]);
    const stream = await download.createReadStream();
    let data = '';
    for await (const chunk of stream) data += chunk;
    const events = data.trim().split('\n').map(line => JSON.parse(line));
    assert.ok(events.every(item => item.source === 'Keycloak' && item.workflow === flow));
    assert.ok(events.some(item => item.event === (flow === 'oauth2' ? 'CLIENT_LOGIN' : 'LOGIN')));
    if (flow === 'oidc' || flow === 'sso') {
      const exchanges = events.filter(item => item.event === 'CODE_TO_TOKEN' && item.session === first['Session fingerprint']);
      assert.deepEqual(exchanges.map(item => item.client), flow === 'oidc' ? ['lab-oidc'] : ['lab-app-a', 'lab-app-b']);
    }
    if (flow === 'saml') assert.ok(!events.some(item => item.event === 'CODE_TO_TOKEN'));
    if (flow === 'sso') assert.ok(events.some(item => item.event === 'LOGIN_ERROR'));
    assert.ok(!data.match(/access_token|refresh_token|SAMLResponse|sessionId|token_id|code_id|redirect_uri|client_secret/));
    if (password) assert.ok(!data.includes(password));
    console.log(flow, account || 'service', expected.join('/'), 'passed');
  } finally {
    await context.close();
  }
}

async function main() {
  const browser = await chromium.launch({ executablePath: process.env.CHROME_BIN || undefined });
  try {
    await exercise(browser, 'oidc', 'alice', [200, 403]);
    await exercise(browser, 'oidc', 'bob', [200, 200]);
    await exercise(browser, 'sso', 'alice', [200, 403]);
    await exercise(browser, 'saml', 'alice', [200, 403]);
    await exercise(browser, 'saml', 'bob', [200, 200]);
    await exercise(browser, 'oauth2', null, [401, 200, 403]);
  } finally {
    await browser.close();
  }
}

main().catch(error => {
  // Browser call logs can contain credentials or callback parameters.
  console.error('Could not ' + step + ' (' + error.name + '). Check the selected deployment and its events.');
  process.exitCode = 1;
});
