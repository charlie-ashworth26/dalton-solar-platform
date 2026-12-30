/*
 * RUNTIME PROOF: the Minnesota account fields and the monthly usage section.
 *
 * THE SERVER HALF is asserted in test/test_minnesota_enrollment.py and
 * test/test_monthly_usage_rules.py. This is the OTHER half, and it exists
 * because the substring assertions in those suites cannot tell whether the
 * code RUNS: the whole Minnesota account problem was a client-side test that
 * rejected a correct account number before any published rule was consulted,
 * which is exactly the class of bug a substring check reports as fixed.
 *
 * So app.js is evaluated and its real functions are called:
 *   - a hyphenated Xcel account number must enable Continue, and a bare
 *     ten-digit one must not;
 *   - the second identifier must be validated by the market's pattern and
 *     LABELLED with the market's name for it;
 *   - the usage rows must be built from the server's plan and from nothing
 *     else, and the set must be judged against the limits the server sent;
 *   - and NEW YORK must behave exactly as it did, which is checked in the
 *     same run on the same loaded module.
 *
 * Every value below is invented for this harness except the published
 * patterns and constraints, which are the shapes Perch staging returns.
 *
 * node test/minnesota_usage_harness.js
 */
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const ROOT = path.join(__dirname, '..');
const src = fs.readFileSync(path.join(ROOT, 'static', 'js', 'app.js'), 'utf8');
const html = fs.readFileSync(path.join(ROOT, 'templates', 'index.html'), 'utf8');
const REAL_IDS = new Set([...html.matchAll(/id="([^"]+)"/g)].map((m) => m[1]));

const results = [];
function check(label, cond) {
  results.push({ label, ok: !!cond });
  console.log(`  [${cond ? 'PASS' : 'FAIL'}] ${label}`);
}
function section(t) {
  console.log('\n' + '-'.repeat(72) + '\n' + t + '\n' + '-'.repeat(72));
}

function makeEl(id) {
  const el = {
    id, value: '', checked: false, disabled: false, textContent: '', innerHTML: '',
    title: '', type: 'text', style: {}, dataset: {}, options: [], files: null,
    maxLength: 0, placeholder: '', offsetWidth: 1, _listeners: {},
    classList: {
      _s: new Set(),
      add(c) { this._s.add(c); }, remove(c) { this._s.delete(c); },
      toggle(c, on) {
        if (on === undefined) { this._s.has(c) ? this._s.delete(c) : this._s.add(c); }
        else if (on) { this._s.add(c); } else { this._s.delete(c); }
      },
      contains(c) { return this._s.has(c); },
    },
    setAttribute() {}, getAttribute() { return null; }, removeAttribute() {},
    appendChild() {}, insertBefore() {}, removeChild() {},
    addEventListener(ev, fn) { (this._listeners[ev] = this._listeners[ev] || []).push(fn); },
    removeEventListener() {},
    focus() {}, click() {}, closest() { return null; },
    querySelector() { return null; }, querySelectorAll() { return []; },
    scrollIntoView() {}, getContext() { return null; }, reset() {},
  };
  el.parentNode = null; el.firstChild = null;
  return el;
}

let routes = {};
const fetchLog = [];
const elCache = new Map();
// The secondary identifier's LABEL is reached by selector rather than by id -
// it has no id in the markup - so the stub resolves that one selector. Any
// other selector still returns null, as the other harnesses have it.
const SECONDARY_LABEL_SELECTOR = '#pod-id-field label';
const secondaryLabel = makeEl('secondary-label');
secondaryLabel.textContent = 'POD ID';

const documentStub = {
  getElementById(id) {
    if (!REAL_IDS.has(id)) return null;
    if (!elCache.has(id)) elCache.set(id, makeEl(id));
    return elCache.get(id);
  },
  querySelector(sel) {
    return sel === SECONDARY_LABEL_SELECTOR ? secondaryLabel : null;
  },
  querySelectorAll() { return []; },
  createElement(tag) { return makeEl('created-' + tag); },
  addEventListener() {}, removeEventListener() {},
  body: makeEl('body'), documentElement: makeEl('html'), activeElement: null,
  visibilityState: 'visible',
};
documentStub.body.style = {};
const storageStub = {
  _d: {},
  getItem(k) { return Object.prototype.hasOwnProperty.call(this._d, k) ? this._d[k] : null; },
  setItem(k, v) { this._d[k] = String(v); },
  removeItem(k) { delete this._d[k]; }, clear() { this._d = {}; },
};

const sandbox = {
  console, document: documentStub, sessionStorage: storageStub, localStorage: storageStub,
  setTimeout(fn) { if (typeof fn === 'function') fn(); return 0; },
  clearTimeout() {}, setInterval() { return 0; }, clearInterval() {},
  alert() {}, confirm() { return true; },
  fetch(url, opts) {
    fetchLog.push({
      url: String(url), method: (opts && opts.method) || 'GET',
      body: (opts && opts.body) || null,
    });
    for (const key of Object.keys(routes)) {
      if (String(url).includes(key)) {
        const r = routes[key];
        return Promise.resolve({
          ok: (r.status || 200) < 400, status: r.status || 200,
          json: () => Promise.resolve(r.body || {}),
        });
      }
    }
    return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve({}) });
  },
  FormData: function () { this.append = function () {}; },
  FileReader: function () { this.readAsDataURL = function () {}; },
  Blob: function () {},
  URL: { createObjectURL() { return 'blob:stub'; }, revokeObjectURL() {} },
  navigator: { userAgent: 'harness' }, location: { href: '', reload() {} },
  requestAnimationFrame() { return 0; },
  pdfjsLib: { getDocument() { return { promise: Promise.resolve({ numPages: 0 }) }; }, GlobalWorkerOptions: {} },
  Tesseract: { recognize() { return Promise.resolve({ data: { text: '' } }); } },
};
sandbox.scrollTo = function () {};
sandbox.window = sandbox;
sandbox.globalThis = sandbox;

console.log('='.repeat(72));
console.log('RUNTIME PROOF - MINNESOTA ACCOUNT FIELDS AND MONTHLY USAGE');
console.log('='.repeat(72));

const ctx = vm.createContext(sandbox);
vm.runInContext(src, ctx, { filename: 'app.js' });
check('app.js evaluates without throwing', true);

function el(id) { return documentStub.getElementById(id); }
function run(code) { return vm.runInContext(code, ctx); }

// ── THE PUBLISHED SHAPES. Patterns and constraints as Perch staging returns
//    them; every value in an account number or a premises number below is
//    invented and belongs to nobody. ─────────────────────────────────────────
const MN_FIELDS = [
  { field_type: 'account_number', field_name: 'Account Number',
    help_text: 'Starts with 51, with or without the hyphen',
    patterns: ['^51-[0-9]{8,11}$', '^51[0-9]{8,11}$'], constraints: {} },
  { field_type: 'secondary_account_identifier', field_name: 'Premises Number',
    help_text: 'Nine digits, printed beside the account number',
    patterns: ['^[0-9]{9}$'], constraints: {} },
  { field_type: 'monthly_usages', field_name: 'Monthly Usages',
    help_text: 'Enter the kWh from the bill for each month',
    patterns: [],
    constraints: {
      recent_window_months: 3, max_months_back: 12,
      current_month_cutoff_day: 20,
      customer_types: [{ customer_type: null, usage_collection_type: 'monthly',
                         min_annual_usage_kwh: 1000, max_annual_usage_kwh: null }],
    } },
];

// The plan the server derives. Months are fixed here on purpose: a harness
// whose expectations move with the calendar cannot pin a window at all, and
// the derivation itself is asserted against the real clock in
// test_monthly_usage_rules.py.
const MONTHS = [
  { year: 2026, month: 11, label: 'November 2026', recent: true },
  { year: 2026, month: 10, label: 'October 2026', recent: true },
  { year: 2026, month: 9, label: 'September 2026', recent: true },
  { year: 2026, month: 8, label: 'August 2026', recent: false },
  { year: 2026, month: 7, label: 'July 2026', recent: false },
  { year: 2026, month: 6, label: 'June 2026', recent: false },
];
const MN_PLAN = { months: MONTHS, min_annual_usage_kwh: 1000,
                  max_annual_usage_kwh: null };

const MN_RULE = {
  slug: 'xcel-energy-mn', display_name: 'Xcel Energy',
  requires_pod_id: true,
  // No length at all - the market's pattern is the rule. This is what the
  // /utilities endpoint serves for this utility.
  account_number_lengths: [], account_number_description: null,
  pod_id: { required: true, length: 9, prefix: null, description: '9 digits' },
};
const NG_RULE = {
  slug: 'national-grid-ny', display_name: 'National Grid',
  requires_pod_id: false,
  account_number_lengths: [10], account_number_description: '10 digits',
  pod_id: null,
};

const MN_ACCT_HYPHEN = '51-90000001';
const MN_ACCT_PLAIN = '5190000001';
const MN_PREMISES = '900000001';
const NG_ACCT = '9000000001';

function onUtility(rule, fields, plan) {
  elCache.clear();
  secondaryLabel.textContent = 'POD ID';
  run(`utilityRules = ${JSON.stringify({ [rule.slug]: rule })};`);
  run(`perchContext.utilitySlug = ${JSON.stringify(rule.slug)};`);
  run(`marketAccountFields = ${JSON.stringify(fields || null)};`);
  run(`usagePlan = ${JSON.stringify(plan || null)};`);
  run('Object.keys(monthlyUsage).forEach(function(k){ delete monthlyUsage[k]; });');
  run('lastBillParse = null;');
  run('availablePrograms = []; selectedProgram = null;');
  run('state.customer = Object.assign(state.customer || {}, {first:"",last:"",email:"",phone:"",acct:"",podId:"",meterNumber:""});');
  run('state.address = Object.assign(state.address || {}, {street:"",unit:"",city:"",state:"NY",zip:""});');
  run("state.bill = Object.assign(state.bill || {}, {fileName:'', documentId:null, uploadError:null});");
  run('currentDraft = {enrollment_id: 11};');
  run('perchContext.enrollmentSubmitted = false;');
  el('pod-id-field').style.display = rule.pod_id ? 'block' : 'none';
  el('meter-number-field').style.display = 'none';
  el('a-state').options = [{ value: 'NY' }, { value: 'MN' }];
  el('a-state').value = 'NY';
  el('billing-same').checked = true;
}

function fillForm(opts) {
  const o = opts || {};
  el('c-first').value = 'Dana';
  el('c-last').value = 'Reyes';
  el('c-email').value = 'dana@example.com';
  el('c-acct').value = o.acct === undefined ? '' : o.acct;
  el('c-pod').value = o.pod === undefined ? '' : o.pod;
  el('a-street').value = '742 Example Way';
  el('a-city').value = 'Minneapolis';
  el('a-zip').value = '55401';
  run("state.bill.fileName = 'bill.pdf'; state.bill.documentId = 31;");
}

/* The readiness reasons the step is currently showing. */
function missingReasons() {
  run('checkBillReady();');
  const html_ = el('bill-requirements').innerHTML || '';
  return [...html_.matchAll(/<li>(.*?)<\/li>/g)].map((m) => m[1]);
}
function continueEnabled() {
  run('checkBillReady();');
  return el('btn-bill-next').disabled === false;
}
function setUsage(pairs) {
  run('Object.keys(monthlyUsage).forEach(function(k){ delete monthlyUsage[k]; });');
  pairs.forEach(function (p) {
    run(`onMonthlyUsageInput(${JSON.stringify(p[0])}, ${JSON.stringify(String(p[1]))});`);
  });
}

/* Wrapped in an async function for ONE reason: applyMarketAccountFields() is
   async - it fetches the market's fields - and section 2 drives it for real
   rather than calling the label function directly, because the wiring from
   that response to the label is exactly what a substring check cannot see. */
async function main() {
let reasons;

// ════════════════════════════════════════════════════════════════════════════
section('1. THE XCEL ACCOUNT FORMAT IS ACCEPTED AS THE BILL PRINTS IT');
// ════════════════════════════════════════════════════════════════════════════
// THE BUG THIS IS FOR. acctLengthOk() began with /^\d+$/, so a hyphenated
// account number was rejected by the browser before any published pattern was
// consulted - and the published pattern is the only rule that exists for this
// utility, since it has no length in the local table.
onUtility(MN_RULE, MN_FIELDS, MN_PLAN);
check('the hyphenated account number is accepted',
      run(`acctLengthOk(${JSON.stringify(MN_RULE)}, ${JSON.stringify(MN_ACCT_HYPHEN)})`) === true);
check('  ...and so is the unhyphenated form',
      run(`acctLengthOk(${JSON.stringify(MN_RULE)}, ${JSON.stringify(MN_ACCT_PLAIN)})`) === true);
check('a bare ten-digit number is REFUSED - it lacks the prefix',
      run(`acctLengthOk(${JSON.stringify(MN_RULE)}, "1234567890")`) === false);
check('  ...and so is the prefix with too short a tail',
      run(`acctLengthOk(${JSON.stringify(MN_RULE)}, "51-123")`) === false);
check('  ...and an empty value',
      run(`acctLengthOk(${JSON.stringify(MN_RULE)}, "")`) === false);

// THE REASON SHOWN. It used to be a count of digits for a format that is not
// a count of digits.
fillForm({ acct: '1234567890', pod: MN_PREMISES });
setUsage([['2026-09', 900], ['2026-10', 900], ['2026-11', 900]]);
reasons = missingReasons();
check('a wrong account number gives a reason naming the market format',
      reasons.some((r) => /Account Number does not match the format/.test(r)));
check('  ...and NOT a digit count the market never published',
      !reasons.some((r) => /must be\s+digits/.test(r) || /you entered/.test(r)));

fillForm({ acct: MN_ACCT_HYPHEN, pod: MN_PREMISES });
setUsage([['2026-09', 900], ['2026-10', 900], ['2026-11', 900]]);
check('with the account, premises and usage right, Continue is enabled',
      continueEnabled());

// ════════════════════════════════════════════════════════════════════════════
section('2. THE SECOND IDENTIFIER IS XCELS, BY ITS OWN NAME AND RULE');
// ════════════════════════════════════════════════════════════════════════════
// DRIVEN THROUGH THE REAL FETCH PATH. The label is set from the response the
// market endpoint returns, so the response is what is stubbed - not the
// label function's argument.
onUtility(MN_RULE, null, null);
routes = { '/api/markets/utility-account-fields': {
  body: { utility_name: MN_RULE.slug, fields: MN_FIELDS,
          usage_plan: MN_PLAN, source: 'perch' } } };
await run('applyMarketAccountFields()');
routes = {};
check('the field is labelled with the name the market published',
      secondaryLabel.textContent === 'Premises Number');
check('  ...and the usage plan came from the same response',
      JSON.stringify(run('usagePlan')) === JSON.stringify(MN_PLAN));
check('  ...and the published fields with it',
      (run('marketAccountFields') || []).length === MN_FIELDS.length);
check('  ...not POD ID, which is not on a Minnesota bill',
      secondaryLabel.textContent !== 'POD ID');

check('a nine-digit premises number is accepted',
      run(`podLooksValid(${JSON.stringify(MN_RULE)}, ${JSON.stringify(MN_PREMISES)})`) === true);
check('  ...eight digits are refused',
      run(`podLooksValid(${JSON.stringify(MN_RULE)}, "12345678")`) === false);
check('  ...and letters are refused',
      run(`podLooksValid(${JSON.stringify(MN_RULE)}, "N01000000")`) === false);

fillForm({ acct: MN_ACCT_HYPHEN, pod: '12345678' });
setUsage([['2026-09', 900], ['2026-10', 900], ['2026-11', 900]]);
reasons = missingReasons();
check('the reason for a bad premises number uses the market name',
      reasons.some((r) => /Premises Number/.test(r)));
check('  ...and never calls it a POD ID',
      !reasons.some((r) => /POD ID/.test(r)));

// ════════════════════════════════════════════════════════════════════════════
section('3. THE USAGE ROWS COME FROM THE SERVERS PLAN AND NOTHING ELSE');
// ════════════════════════════════════════════════════════════════════════════
onUtility(MN_RULE, MN_FIELDS, MN_PLAN);
run('renderMonthlyUsage();');
const rowsHtml = el('monthly-usage-rows').innerHTML;
check('the section is shown for this market',
      el('monthly-usage-field').style.display === 'block');
check('one row per month in the plan',
      (rowsHtml.match(/class="mu-row"/g) || []).length === MONTHS.length);
check('  ...each labelled with the month the server named',
      MONTHS.every((m) => rowsHtml.includes(m.label)));
check('  ...and the recent ones marked as such',
      (rowsHtml.match(/<em>recent<\/em>/g) || []).length === 3);
// Xcel QoL (2026-12-29): the section uses plain rep-facing instructions
// instead of Perch's integrator help text. The months named still come from
// the server's plan (its recent flags), never from a date written in app.js.
const introHtml = el('monthly-usage-intro').innerHTML;
check('the section is titled for reps: Monthly Electricity Usage',
      el('monthly-usage-label').textContent === 'Monthly Electricity Usage');
check('the guidance names the recent months the server flagged',
      introHtml.includes('Accepted months: November, October or September 2026.'));
check('  ...says where the figure comes from and not to skip months',
      introHtml.includes('most recent electric bill')
      && introHtml.includes('do not skip any months'));
check('  ...and does not show the integrator help text',
      !introHtml.includes('Enter the kWh from the bill for each month'));
check('no month outside the plan is offered',
      !/December 2026/.test(rowsHtml) && !/May 2026/.test(rowsHtml));

// ════════════════════════════════════════════════════════════════════════════
section('4. THE SET IS JUDGED AGAINST THE LIMITS THE SERVER SENT');
// ════════════════════════════════════════════════════════════════════════════
onUtility(MN_RULE, MN_FIELDS, MN_PLAN);
fillForm({ acct: MN_ACCT_HYPHEN, pod: MN_PREMISES });

setUsage([]);
check('no months at all blocks Continue',
      !continueEnabled()
      && missingReasons().some((r) => /at least one month of usage/.test(r)));

setUsage([['2026-11', 900]]);
check('one recent month is enough', continueEnabled());

setUsage([['2026-06', 900], ['2026-07', 900], ['2026-08', 900]]);
reasons = missingReasons();
check('a set with no recent month is refused',
      !continueEnabled()
      && reasons.some((r) => /^Enter usage for /.test(r)));
check('  ...naming the months that would do',
      reasons.some((r) => /November, October or September 2026/.test(r)));

setUsage([['2026-11', 900], ['2026-09', 900]]);
reasons = missingReasons();
check('a gap in the middle is refused',
      !continueEnabled() && reasons.some((r) => /every month between/.test(r)));
setUsage([['2026-11', 900], ['2026-10', 900], ['2026-09', 900]]);
check('  ...and filling the gap clears it', continueEnabled());

setUsage([['2026-11', 50]]);
reasons = missingReasons();
check('a set below the published annual floor is refused',
      !continueEnabled()
      && reasons.some((r) => /under the 1,000 kWh minimum/.test(r)));
check('  ...stating the annualized figure it worked out',
      reasons.some((r) => /600 kWh a year/.test(r)));
check('  ...which is the mean times twelve, not the sum',
      (function () {
        setUsage([['2026-11', 1500], ['2026-10', 500]]);
        // mean 1000 -> 12,000 a year, comfortably over the floor
        return continueEnabled();
      })());

setUsage([['2026-11', 'abc']]);
check('a non-numeric value is refused',
      !continueEnabled()
      && missingReasons().some((r) => /whole number of kWh/.test(r)));
setUsage([['2026-11', 0]]);
check('  ...and so is zero', !continueEnabled());
setUsage([['2026-11', '912.5']]);
check('  ...and a fraction', !continueEnabled());

// NO CEILING WAS PUBLISHED, so nothing is capped. A harness that invented one
// would be asserting a rule Perch did not state.
setUsage([['2026-11', 99999]]);
check('with no ceiling published, a large figure is accepted',
      continueEnabled());

// ════════════════════════════════════════════════════════════════════════════
section('5. WHAT IS SENT, AND WHAT IS NOT');
// ════════════════════════════════════════════════════════════════════════════
onUtility(MN_RULE, MN_FIELDS, MN_PLAN);
setUsage([['2026-11', 1000], ['2026-10', 900], ['2026-09', 800]]);
const entries = run('monthlyUsageEntries()');
check('the entries are the months the rep filled in', entries.length === 3);
check('  ...oldest first, as the API takes them',
      entries[0].month === 9 && entries[2].month === 11);
check('  ...each with its year and a NUMERIC value',
      entries.every((e) => e.year === 2026 && typeof e.usage_value === 'number'));
check('  ...and the values as typed',
      entries.map((e) => e.usage_value).join(',') === '800,900,1000');

setUsage([['2026-11', 1000], ['2026-10', ''], ['2026-09', 800]]);
const sparse = run('monthlyUsageEntries()');
check('a blank row is not an entry - it is a month not supplied',
      sparse.length === 2 && !sparse.some((e) => e.month === 10));

// ════════════════════════════════════════════════════════════════════════════
section('6. NEW YORK, ON THE SAME LOADED MODULE');
// ════════════════════════════════════════════════════════════════════════════
// The changes above all touched shared functions. This is the market they are
// shared with, checked in the same run rather than in a different file.
onUtility(NG_RULE, null, null);
check('the usage section is hidden for a NY utility',
      (function () { run('renderMonthlyUsage();');
        return el('monthly-usage-field').style.display === 'none'; })());
check('  ...with no rows rendered at all',
      el('monthly-usage-rows').innerHTML === '');
check('  ...and nothing to send',
      run('monthlyUsageEntries()').length === 0);
check('  ...and no usage reason can be raised',
      run('monthlyUsageProblem()') === null);

check('a ten-digit National Grid account is accepted',
      run(`acctLengthOk(${JSON.stringify(NG_RULE)}, ${JSON.stringify(NG_ACCT)})`) === true);
check('  ...nine digits are refused',
      run(`acctLengthOk(${JSON.stringify(NG_RULE)}, "900000001")`) === false);
check('  ...eleven are refused',
      run(`acctLengthOk(${JSON.stringify(NG_RULE)}, "90000000011")`) === false);
check('  ...and a hyphen is STILL refused here, where no pattern permits one',
      run(`acctLengthOk(${JSON.stringify(NG_RULE)}, "51-90000001")`) === false);

fillForm({ acct: '900000001', pod: '' });
reasons = missingReasons();
check('the NY reason is still the digit count a rep already reads',
      reasons.some((r) => /must be 10 digits for National Grid/.test(r)
                          && /you entered 9/.test(r)));

check('a utility with no POD requirement needs none',
      run(`podLooksValid(${JSON.stringify(NG_RULE)}, "")`) === true);

// The NY utility that DOES use a POD ID keeps its own rule and its own name.
const NYSEG_RULE = {
  slug: 'nyseg', display_name: 'NYSEG', requires_pod_id: true,
  account_number_lengths: [11], account_number_description: '11 digits',
  pod_id: { required: true, length: 15, prefix: 'N01',
            description: '15 digits, starting with N01' },
};
onUtility(NYSEG_RULE, null, null);
check('a NYSEG POD ID of the right shape is accepted',
      run(`podLooksValid(${JSON.stringify(NYSEG_RULE)}, "N01000000000001")`) === true);
check('  ...a short one is refused',
      run(`podLooksValid(${JSON.stringify(NYSEG_RULE)}, "N01")`) === false);
check('  ...the wrong prefix is refused',
      run(`podLooksValid(${JSON.stringify(NYSEG_RULE)}, "R01000000000001")`) === false);
check('  ...and the label stays POD ID, because that is its name there',
      (function () { run('refreshSecondaryIdLabel(null);');
        return secondaryLabel.textContent === 'POD ID'; })());

// ════════════════════════════════════════════════════════════════════════════
section('6b. THE PROOF-DOCUMENT PICKER IS THE MARKETS, TOO');
// ════════════════════════════════════════════════════════════════════════════
// The eight Minnesota accepts, as staging listed them. Three have never been
// in the NY list, and two of NY's are absent - which is why a second
// hardcoded list would have been the same mistake twice.
const MN_PROOF_TYPES = [
  { value: 'proof_doc_medicaid', label: 'Medicaid' },
  { value: 'proof_doc_medicare_d_snp', label: 'Medicare D SNP' },
  { value: 'proof_doc_minnesota_care', label: 'Minnesota Care' },
  { value: 'proof_doc_minnesota_family_investment_program',
    label: 'Minnesota Family Investment Program (MFIP)' },
  { value: 'proof_doc_section_8', label: 'Section 8' },
  { value: 'proof_doc_snap', label: 'SNAP' },
  { value: 'proof_doc_ssi', label: 'Supplemental Security Income (SSI)' },
  { value: 'proof_doc_liheap', label: 'LIHEAP' },
];

onUtility(MN_RULE, MN_FIELDS, MN_PLAN);
// The markup's own options stand in for New York's, which is what they are.
el('lmi-doctype').innerHTML =
  '<option value="">Select a qualifying program</option>'
  + '<option value="proof_doc_snap">SNAP</option>'
  + '<option value="proof_doc_lifeline_usac">Lifeline</option>';
run('lmiProgramMarkupOptions = null; marketProofDocTypes = null;');

check('before the market answers, a Minnesota-only document is NOT submittable',
      run("lmiTypeForLabel('proof_doc_minnesota_care')") === null);

routes = { '/api/markets/proof-doc-source-types': {
  body: { utility_name: MN_RULE.slug, source_types: MN_PROOF_TYPES,
          source: 'perch' } } };
await run('refreshLmiProgramOptions()');
routes = {};

const optionsHtml = el('lmi-doctype').innerHTML;
check('the picker is rebuilt from the published list',
      MN_PROOF_TYPES.every((t) => optionsHtml.includes('value="' + t.value + '"')));
check('  ...showing the market\'s own labels',
      optionsHtml.includes('Minnesota Family Investment Program (MFIP)'));
check('  ...and dropping the documents Minnesota does not accept',
      !optionsHtml.includes('proof_doc_lifeline_usac'));
check('  ...while keeping the empty prompt, so nothing is preselected',
      optionsHtml.includes('<option value="">'));
check('a Minnesota-only document is now submittable',
      (function () {
        const t = run("lmiTypeForLabel('proof_doc_minnesota_care')");
        return t && t.sourceType === 'proof_doc_minnesota_care';
      })());
check('  ...labelled as the market labelled it',
      run("lmiTypeForLabel('proof_doc_minnesota_care')").label === 'Minnesota Care');
check('  ...and it auto-classifies nothing, having no pattern',
      run("lmiTypeForLabel('proof_doc_minnesota_care').re") === undefined);
check('a document in BOTH lists still resolves to the local entry',
      (function () {
        const t = run("lmiTypeForLabel('proof_doc_snap')");
        return t && !!t.re;        // the local SNAP entry has its OCR pattern
      })());
check('a document in NEITHER list is still refused',
      run("lmiTypeForLabel('proof_doc_not_a_real_program')") === null);

// SWITCHING BACK. The options live in the DOM, so resetting the wizard state
// is not enough on its own - the markup has to be put back, or a New York
// enrollment opened after a Minnesota one offers Minnesota's documents.
run('restoreLmiProgramOptions();');
check('restoring puts the markup\'s own options back',
      el('lmi-doctype').innerHTML.includes('proof_doc_lifeline_usac'));
check('  ...and drops the Minnesota-only ones',
      !el('lmi-doctype').innerHTML.includes('proof_doc_minnesota_care'));
check('  ...so the Minnesota-only document is no longer submittable',
      run("lmiTypeForLabel('proof_doc_minnesota_care')") === null);
check('  ...while New York\'s own documents still are',
      !!run("lmiTypeForLabel('proof_doc_snap')"));

// ════════════════════════════════════════════════════════════════════════════
section('7. NOTHING SURVIVES BETWEEN ENROLLMENTS');
// ════════════════════════════════════════════════════════════════════════════
// The rows belong to one enrollment on one utility. Carrying them over would
// show the previous customer's kWh figures under a different account.
onUtility(MN_RULE, MN_FIELDS, MN_PLAN);
setUsage([['2026-11', 1000]]);
check('a value is held before the reset',
      run('monthlyUsageEntries()').length === 1);
run('resetWizardState();');
check('resetWizardState clears the rows',
      run('monthlyUsageEntries()').length === 0);
check('  ...and the plan with them', run('usagePlan') === null);
check('  ...and the market fields too', run('marketAccountFields') === null);
check('  ...so no usage reason is raised on a fresh enrollment',
      run('monthlyUsageProblem()') === null);

}

main().then(function () {
  const failed = results.filter((r) => !r.ok);
  console.log('\n' + '='.repeat(72));
  if (failed.length) {
    console.log(`MINNESOTA USAGE HARNESS - ${failed.length} FAILED`);
    failed.forEach((f) => console.log('  FAIL: ' + f.label));
    console.log('='.repeat(72));
    process.exit(1);
  }
  console.log(`MINNESOTA USAGE HARNESS - ALL ${results.length} CHECKS PASSED`);
  console.log('='.repeat(72));
}, function (err) {
  // A throw inside main() must fail the harness, not resolve it quietly.
  console.error('\nMINNESOTA USAGE HARNESS - THREW');
  console.error(err && err.stack ? err.stack : err);
  process.exit(1);
});
