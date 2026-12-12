'use strict';

const assert = require('node:assert/strict');
const { test } = require('node:test');

// Run the same interaction checks with each product's DOM and configuration.
exports.activity = (fixture) => {
  test('dismissed activity stays hidden when polled and returns for a new outcome', () => {
    const page = fixture([]);
    const job = { id: 'a', status: 'running', phase: 'deploying', feature: 'stack', logs: ['Starting'] };
    page.state.status.job = job;
    page.renderJob();
    page.element('#notice-close').listeners.click();
    page.element('#monitor-job-close').listeners.click();
    page.state.status.job = { ...job, logs: ['More output'] };
    page.renderJob();
    assert.equal(page.element('#notice-bar').hidden, true);
    assert.equal(page.element('#monitor-job').hidden, true);
    assert.equal(page.element('#job-log').textContent, 'More output');
    page.message('Clipboard denied', true);
    assert.equal(page.element('#notice-bar').hidden, false);
    assert.equal(page.element('#notice-job').hidden, true);
    page.message('');
    page.state.status.job = { ...job, status: 'failed', phase: 'failed' };
    page.renderJob();
    assert.equal(page.element('#notice-job').hidden, false);
    assert.equal(page.element('#monitor-job').hidden, false);
    assert.equal(page.element('#log-details').open, true);
    page.element('#log-details').open = false;
    page.element('#notice-close').listeners.click();
    page.renderJob();
    assert.equal(page.element('#log-details').open, false);
    assert.equal(page.element('#notice-bar').hidden, true);
    page.state.status.job.id = 'b';
    page.renderJob();
    assert.equal(page.element('#log-details').open, true);
    assert.equal(page.element('#notice-bar').hidden, false);
    assert.deepEqual(page.requests, []);
  });
};

exports.navigation = (fixture) => {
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
};

exports.architecture = (fixture) => {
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
};
