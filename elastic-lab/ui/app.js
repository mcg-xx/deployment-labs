'use strict';

// Product rules for the shared deployment dashboard.
const lab = {
  name: 'Elastic',
  overview: 'Stack overview',
  firstDeployment: 'Elastic stack',
  exampleVersion: '9.1.2',
  catalogMessage: 'Checking the Elastic registry for compatible releases…',
  releaseRange: (setup) => setup.minMajor >= 8 ? '8.x–9.x' : '6.x–9.x',
  setupHint: (setup) => setup.minMajor >= 8 ? 'Elastic 8–9 · Docker Compose V2 required.' : 'Elastic 6–9 · Three-node cluster.',
  defaultSetup: { id: 'cluster', label: 'Cluster lab', components: '3 Elasticsearch nodes + Kibana', description: 'Shards, replicas, node failures and recovery', minMajor: 6, features: [] },
  account: 'elastic',
  passwordKey: 'ELASTIC_PASSWORD',
  primaryLink: '#kibana-link',
  oneShotServices: ['setup', 'create_certs', 'wait_until_ready', 'mc'],
  componentHints: {
    fleet: 'Agent management · 7.13+', monitor: 'Metrics & logs · 6.5+', snapshot: 'MinIO repository',
    entsearch: 'Search apps · 7.7–8.x', apm: 'Legacy APM · before 7.16', ldap: 'Directory realm · 7.x+',
    datagen: '24 synthetic web requests',
  },
  conflicts: [['fleet', 'apm', 'Fleet and standalone APM both use port 8200. Use Fleet for modern APM integrations.']],
  imageNames: {
    elasticsearch: 'Elasticsearch', kibana: 'Kibana', metricbeat: 'Metricbeat', filebeat: 'Filebeat',
    'elastic-agent': 'Elastic Agent', 'elastic-agent-complete': 'Elastic Agent',
    'enterprise-search': 'Enterprise Search', 'apm-server': 'APM Server',
    minio: 'MinIO', 'minio-client': 'MinIO Client', mc: 'MinIO Client', openldap: 'OpenLDAP',
  },
};

function componentIssue(id, setup, version) {
  if (id === 'apm' && setup.minMajor >= 8) return 'This preset requires Elastic 8 or later. Choose Fleet for APM.';
  if (!version) return '';
  const [major, minor] = version.split('.').map(Number);
  if (id === 'fleet' && (major < 7 || (major === 7 && minor < 13))) return 'Fleet requires Elastic 7.13 or later.';
  if (id === 'monitor' && major === 6 && minor < 5) return 'Monitoring requires Elastic 6.5 or later.';
  if (id === 'entsearch' && (major < 7 || major > 8 || (major === 7 && minor < 7))) return 'Enterprise Search requires Elastic 7.7 through 8.x.';
  if (id === 'apm' && (major > 7 || (major === 7 && minor >= 16))) return 'Use Fleet for APM on Elastic 7.16 or later.';
  if (id === 'ldap' && major < 7) return 'LDAP requires Elastic 7 or later.';
  return '';
}

function containerLogo(container) {
  const image = container.image.split('/').pop().split(/[:@]/)[0].toLowerCase();
  const product = ['elasticsearch', 'kibana', 'elastic-agent', 'metricbeat', 'filebeat', 'enterprise-search', 'apm-server', 'logstash', 'beats', 'minio']
    .find((name) => image === name || image.startsWith(`${name}-`));
  if (image === 'openldap') return 'icons/openldap.gif';
  return `icons/${product || (image === 'mc' ? 'minio' : 'docker')}.svg`;
}

// Only link known browser endpoints with a live local Docker port binding.
// The MinIO mapping is the S3 API, not its console.
const endpoints = {
  kibana: [5601, 'https', 'Open UI', 'Kibana'],
  entsearch: [3002, 'http', 'Open UI', 'Enterprise Search'],
  es01: [9200, 'https', 'Open API', 'Elasticsearch API'],
  es02: [9200, 'https', 'Open API', 'Elasticsearch API'],
  fleet: [8220, 'https', 'View status', 'Fleet status', '/api/status'],
  apm: [8200, 'http', 'View status', 'APM status'],
  minio01: [9000, 'http', 'View health', 'MinIO health', '/minio/health/live'],
};

function serviceLink(container) {
  const service = container.service || container.name;
  if (!Object.hasOwn(endpoints, service)) return null;
  const [target, protocol, label, name, path = ''] = endpoints[service];
  for (const binding of (container.ports || '').split(/,\s*/)) {
    const match = /^(?:127\.0\.0\.1|0\.0\.0\.0|\[::1?\]):([1-9]\d{0,4})->(\d+)\/tcp$/.exec(binding);
    if (match && Number(match[1]) <= 65535 && Number(match[2]) === target) {
      return { url: `${protocol}://localhost:${match[1]}${path}`, label, name, primary: service === 'kibana' };
    }
  }
  return null;
}
