/*
 * Capacity Report screen (static/js/capacity_report.js).
 *
 * The simplified screen: state tabs, one expandable row per utility, and each
 * utility's open capacity buckets (customer type, savings, remaining kW,
 * county restriction). Renders saved report models built by the report model
 * from the production fixture (market data only). Checks:
 *   - the nav entry shows only for an admin AND when the feature answers
 *   - five state tabs, New York first; a tab shows only that state
 *   - buckets show type, savings, kW and the county restriction in the row
 *   - no summary cards, totals, rankings, estimates or assumptions on screen,
 *     even when the backend has an estimate factor configured
 *   - a utility with no confirmed reading never shows "0 kW"
 *
 * Run: node test/capacity_report_ui_harness.js
 */
'use strict';
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const ROOT = path.resolve(__dirname, '..');
const src = fs.readFileSync(path.join(ROOT, 'static', 'js', 'capacity_report.js'), 'utf8');
const kwOnly = JSON.parse(fs.readFileSync(path.join(ROOT, 'test', 'fixtures', 'capacity_report_view_kw_only.json'), 'utf8'));
const illus = JSON.parse(fs.readFileSync(path.join(ROOT, 'test', 'fixtures', 'capacity_report_view_illustrative.json'), 'utf8'));

let fails = 0;
function check(label, cond){
  console.log('  [' + (cond ? 'PASS' : 'FAIL') + '] ' + label);
  if(!cond) fails += 1;
}
function section(t){ console.log('\n' + '='.repeat(72) + '\n' + t + '\n' + '='.repeat(72)); }

const els = {};
function el(id){
  if(!els[id]) els[id] = {id: id, innerHTML: '', textContent: '', style: {}, disabled: false};
  return els[id];
}
let routes = {};
const calls = [];
const sandbox = {
  console: console, setTimeout: function(){ return 1; }, clearTimeout: function(){},
  document: {getElementById: el},
  currentUser: null,
  esc: function(v){ return String(v == null ? '' : v).replace(/&/g,'&amp;').replace(/</g,'&lt;')
                      .replace(/>/g,'&gt;').replace(/"/g,'&quot;').replace(/'/g,'&#39;'); },
  formatTimestamp: function(v){ return v ? 'TS(' + v + ')' : '—'; },
  apiFetch: function(url){
    calls.push(url);
    const r = routes[url.split('?')[0]];
    if(!r) return Promise.reject(Object.assign(new Error('no route'), {status: 500}));
    if(r.status && r.status >= 400) return Promise.reject(Object.assign(new Error('x'), {status: r.status, body: {}}));
    return Promise.resolve(JSON.parse(JSON.stringify(r.body)));
  },
};
const ctx = vm.createContext(sandbox);
vm.runInContext(src, ctx, {filename: 'capacity_report.js'});
const run = (code) => vm.runInContext(code, ctx);
const settle = async () => { for(let i = 0; i < 8; i++) await new Promise((r) => setImmediate(r)); };
const text = (html) => html.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ');

(async function main(){
  section('1. NAV: ADMIN AND FEATURE FLAG');
  routes = {'/api/admin/capacity-report/status': {body: {enabled: true}}};
  sandbox.currentUser = {id: 7, role: 'sales_rep'};
  run('capacityReportSyncNav(false)');
  await settle();
  check('rep: hidden, and no probe is sent', el('nav-capacity-report').style.display === 'none'
        && !calls.some((c) => c.includes('/status')));
  sandbox.currentUser = {id: 1, role: 'admin'};
  run('capacityReportSyncNav(true)');
  await settle();
  check('admin + feature on: shown', el('nav-capacity-report').style.display === '');
  const probes = calls.filter((c) => c.includes('/status')).length;
  run('capacityReportSyncNav(true)'); await settle();
  check('probe sent once per user, not on every view change',
        calls.filter((c) => c.includes('/status')).length === probes);
  run('_crProbe.userId = null; capacityReportEnabled = null');
  routes = {'/api/admin/capacity-report/status': {status: 404}};
  sandbox.currentUser = {id: 2, role: 'admin'};
  run('capacityReportSyncNav(true)'); await settle();
  check('admin + feature off (404): hidden', el('nav-capacity-report').style.display === 'none');

  section('2. LAYOUT: TABS AND UTILITIES');
  routes = {'/api/admin/capacity-report': {body: kwOnly}};
  await run('loadCapacityReport()'); await settle();
  let html = el('cr-root').innerHTML, t = text(html);
  const tabs = (html.match(/class="ss-seg-btn[^"]*"[^>]*>([^<]+)</g) || []).map((m) => m.replace(/.*>/, '').replace('<', ''));
  check('five state tabs in order (' + tabs.join(', ') + ')',
        tabs.join('|') === 'New York|Virginia|Minnesota|Maryland|New Jersey');
  check('New York selected first', /is-on"[^>]*>New York/.test(html));
  const nyCards = html.split('<article').slice(1);
  check('New York shows its 7 utilities, all collapsed', nyCards.length === 7
        && nyCards.every((c) => !c.includes('cr-util-body')));
  check('last updated timestamp in the heading', el('cr-meta').textContent.startsWith('Last updated'));
  run("crSetState('MN')");
  html = el('cr-root').innerHTML;
  const mn = html.split('<article').slice(1);
  check('Minnesota tab shows only Xcel Energy', mn.length === 1 && mn[0].includes('Xcel Energy'));

  section('3. EXPANDED UTILITY: BUCKETS');
  run("crToggle('xcel-energy-mn')");
  html = el('cr-root').innerHTML; t = text(html);
  const rows = html.split('<tbody>')[1].split('<tr>').slice(1);
  check('15 open buckets listed (closed ones hidden)', rows.length === 15);
  check('columns: customer type, savings, remaining, county restriction',
        t.includes('Customer type') && t.includes('Savings') && t.includes('Remaining') && t.includes('County restriction'));
  check('utility-wide buckets first, county restriction "None"', rows[0].includes('None') && rows[1].includes('None'));
  check('county restriction shown in the bucket row', rows.some((r) => r.includes('Freeborn County') && r.includes('720 kW')));
  check('savings and kW shown (LMI 10%, 15% / 4,809.91 kW)', rows[0].includes('10%, 15%') && rows[0].includes('4,809.91 kW'));

  section('4. NOTHING EXTRA ON SCREEN');
  run("crSetState('NY')");
  t = text(el('cr-root').innerHTML);
  const banned = ['Est.', 'enrollment', 'kWh', 'Assumption', 'Where to focus', 'By capacity type',
                  'County opportunities', 'Utilities with open capacity', 'Since previous refresh',
                  'Test data', 'Illustrative'];
  check('no estimates, totals, rankings, cards or assumptions (' +
        banned.filter((b) => t.includes(b)).join(', ') + ')', banned.every((b) => !t.includes(b)));
  routes = {'/api/admin/capacity-report': {body: illus}};
  await run('loadCapacityReport()'); await settle();
  run("crToggle('national-grid-ny')");
  t = text(el('cr-root').innerHTML);
  check('...still none when the backend has an estimate factor configured',
        banned.every((b) => !t.includes(b)) && !/~\d/.test(t));

  section('5. NO CONFIRMED READING IS NEVER ZERO');
  run("crSetState('MD'); crToggle('pepco-md')");
  html = el('cr-root').innerHTML;
  const pepco = html.split('<article').slice(1).find((c) => c.includes('Pepco'));
  check('Pepco: "No reading yet" and "Not confirmed", no 0 kW',
        pepco.includes('No reading yet') && pepco.includes('Not confirmed') && !pepco.includes('0 kW'));
  check('...expanded, it says no confirmed reading, no table', pepco.includes('not returned a confirmed reading')
        && !pepco.includes('<table'));

  section('6. CLOSED STATES');
  routes = {'/api/admin/capacity-report': {status: 404}};
  run('_cr.data = null');
  await run('loadCapacityReport()'); await settle();
  check('404 -> "not enabled" state, refresh button hidden',
        text(el('cr-root').innerHTML).includes('not enabled') && el('cr-refresh').style.display === 'none');
  routes = {'/api/admin/capacity-report': {status: 403}};
  await run('loadCapacityReport()'); await settle();
  check('403 -> admin-only state, no raw server text', text(el('cr-root').innerHTML).includes('Admin only'));

  console.log('\n' + (fails ? fails + ' FAILED' : 'ALL CHECKS PASSED'));
  process.exit(fails ? 1 : 0);
})();
