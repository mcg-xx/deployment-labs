'use strict';

const { execFileSync } = require('node:child_process');
const { readFileSync } = require('node:fs');
const path = require('node:path');
const { describe } = require('node:test');

const root = path.resolve(__dirname, '..');
const dashboard = readFileSync(path.join(root, 'deployment_labs/dashboard.js'), 'utf8');
const products = {
  cribl: { name: 'Cribl', version: '4.17.0', account: 'admin' },
  elastic: { name: 'Elastic', version: '9.1.2', account: 'elastic' },
};

// Exercise the real deferred scripts in page order. Fixtures supply status and skip polling.
module.exports = function forEachDashboard(register) {
  for (const [product, settings] of Object.entries(products)) {
    const directory = path.join(root, 'deployment_labs', product, 'ui');
    const app = readFileSync(path.join(directory, 'app.js'), 'utf8');
    const source = app + '\n' + dashboard.replace(/\ninitialize\(\);\s*$/, '');
    describe(settings.name, () => register({
      ...settings, product, directory, source, isCribl: product === 'cribl',
      suffix: settings.version.replaceAll('.', ''),
      get html() {
        // Use the server's renderer so tests see the actual product labels and markup.
        return execFileSync('python3', [
          '-c', 'import sys; from deployment_labs.web import dashboard_page; sys.stdout.buffer.write(dashboard_page(sys.argv[1]))',
          product,
        ], { cwd: root, encoding: 'utf8' });
      },
    }));
  }
};
