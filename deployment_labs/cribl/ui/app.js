'use strict';

// Product rules for the shared deployment dashboard.
const lab = {
  name: 'Cribl',
  overview: 'Deployment overview',
  firstDeployment: 'Cribl deployment',
  exampleVersion: '4.17.0',
  catalogMessage: 'Checking Docker Hub for compatible Cribl releases…',
  releaseRange: () => '4.x and later',
  setupHint: () => 'Self-hosted Cribl Stream and Edge · Docker Compose V2 required.',
  defaultSetup: { id: 'cluster', label: 'Distributed Stream', components: 'Leader + 2 Stream Workers', description: 'Routing, processing and distributed data collection', minMajor: 4, features: [] },
  account: 'admin',
  passwordKey: 'CRIBL_ADMIN_PASSWORD',
  primaryLink: '#cribl-link',
  oneShotServices: ['setup'],
  componentHints: { edge: 'Collect at the edge', datagen: 'Sample events → DevNull' },
  imageNames: { cribl: 'Cribl Stream / Edge', 'cribl-edge': 'Cribl Edge' },
};

function componentIssue(id, setup) {
  if (id === 'edge' && !setup.features.includes(id) && !['cluster', 'scaled', 'hybrid'].includes(setup.preset || setup.id)) {
    return 'Managed Edge needs a Stream Leader. Choose Distributed Stream, Scaled Stream or Stream + Edge.';
  }
  return '';
}

function containerLogo(container) {
  const image = container.image.split('/').pop().split(/[:@]/)[0].toLowerCase();
  if (image !== 'cribl' && image !== 'cribl-edge') return 'icons/docker.svg';
  const service = container.service || '';
  if (/^edge\d*$/.test(service) || image === 'cribl-edge') return 'icons/cribl-edge.svg';
  if (/^(?:worker|stream)\d*$/.test(service)) return 'icons/cribl-stream.svg';
  return 'icons/cribl.svg';
}

function serviceLink(container, status) {
  const url = container.criblUrl;
  const match = /^https?:\/\/(?:localhost|127\.0\.0\.1|\[::1\]):([1-9]\d{0,4})\/?$/.exec(url || '');
  if (!match || Number(match[1]) > 65535) return null;
  return { url, label: 'Open UI', name: 'Cribl UI', primary: url === status.criblUrl };
}
