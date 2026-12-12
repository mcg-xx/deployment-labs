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
