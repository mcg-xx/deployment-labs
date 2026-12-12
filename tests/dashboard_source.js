'use strict';

const { readFileSync } = require('node:fs');
const path = require('node:path');

// Execute the same ordered pair of deferred scripts as each product page.
// The fixtures supply their own status and never start the polling timer.
module.exports = function dashboardSource(testDir) {
  const product = readFileSync(path.join(__dirname, '../deployment_labs', path.basename(testDir), 'ui/app.js'), 'utf8');
  const shared = readFileSync(path.join(__dirname, '../deployment_labs/dashboard.js'), 'utf8');
  return product + '\n' + shared.replace(/\ninitialize\(\);\s*$/, '');
};

// Use the same template and product metadata as the production HTTP handler.
module.exports.html = function dashboardHtml(product) {
  return require('node:child_process').execFileSync('python3', [
    '-c', 'import sys; from deployment_labs.web import dashboard_page; sys.stdout.buffer.write(dashboard_page(sys.argv[1]))',
    product,
  ], { cwd: path.join(__dirname, '..'), encoding: 'utf8' });
};
