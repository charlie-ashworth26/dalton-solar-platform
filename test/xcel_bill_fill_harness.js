/*
 * RUNTIME PROOF: Xcel bill reading into the existing Customer Information
 * step, account number normalization, and the accepted-months wording.
 *
 * app.js is evaluated and its real functions are called (the setup below is
 * the one test/minnesota_usage_harness.js uses). Checks:
 *   - the server's bill reading fills the EXISTING boxes: first/last name
 *     from the reader's split (no middle-initial box is added), the digits-only
 *     account, the premises number, the address, and the bill's month of usage
 *     into its matching row - only when empty, never over a rep's entry, and
 *     never into a month the server's plan does not offer;
 *   - Xcel account numbers are normalized; other utilities' are not;
 *   - the accepted months read naturally, including across a year end.
 *
 * Every person, number and address below is invented.
 *
 * node test/xcel_bill_fill_harness.js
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
console.log('RUNTIME PROOF - XCEL BILL FILL, ACCOUNT NORMALIZATION, USAGE WORDING');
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


function v(id) { return el(id).value; }
function serverFields(fields) {
  return run(`applyServerBillFields(${JSON.stringify({ extraction: { fields } })})`);
}
// The server publishes which utilities take digits-only account numbers.
MN_RULE.account_number_digits_only = true;
const BILL = {
  account_holder: 'JORDAN Q SAMPLE', first_name: 'Jordan', last_name: 'Sample',
  middle_initial: 'Q', account_number: '5100998877665', pod_id: '900000123',
  service_street: '1234 Testing Ave N', service_unit: 'APT 205',
  service_city: 'Minneapolis', service_state: 'MN', service_zip: '55408',
  usage_kwh: 512, usage_month: 10, usage_year: 2026, statement_date: '2026-11-16',
  utility: 'xcel-energy-mn',
};

// ════════════════════════════════════════════════════════════════════════════
section('1. AN XCEL BILL FILLS THE EXISTING FIELDS');
// ════════════════════════════════════════════════════════════════════════════
onUtility(MN_RULE, MN_FIELDS, MN_PLAN);
run('renderMonthlyUsage();');
serverFields(BILL);
check('first name from the reader\'s split, without the middle initial', v('c-first') === 'Jordan');
check('last name', v('c-last') === 'Sample');
check('account number, digits only (printed 51-0099887766-5)', v('c-acct') === '5100998877665');
check('premises number into the existing secondary field', v('c-pod') === '900000123');
check('street, unit, city and ZIP', v('a-street') === '1234 Testing Ave N'
      && v('a-unit') === 'APT 205' && v('a-city') === 'Minneapolis' && v('a-zip') === '55408');
check('state follows the filled address', v('a-state') === 'MN');
check('October 2026 usage row holds 512', run('monthlyUsage["2026-10"]') === '512');
check('  ...and no other month was filled',
      run('Object.keys(monthlyUsage).length') === 1);
check('  ...and the row is rendered with the value',
      /id="mu-2026-10"[^>]*value="512"/.test(el('monthly-usage-rows').innerHTML));
check('no middle-initial field is invented', !REAL_IDS.has('c-middle'));

// ════════════════════════════════════════════════════════════════════════════
section('2. NOTHING A REP TYPED IS OVERWRITTEN');
// ════════════════════════════════════════════════════════════════════════════
onUtility(MN_RULE, MN_FIELDS, MN_PLAN);
el('c-first').value = 'Jo';
el('c-acct').value = '5100000000001';
el('a-city').value = 'Saint Paul';
run('monthlyUsage["2026-10"] = "430"; renderMonthlyUsage();');
serverFields(BILL);
check('a typed first name stands, and the surname is not filled beside it',
      v('c-first') === 'Jo' && v('c-last') === '');
check('a typed account number stands', v('c-acct') === '5100000000001');
check('a typed city stands', v('a-city') === 'Saint Paul');
check('a typed usage value stands', run('monthlyUsage["2026-10"]') === '430');

// ════════════════════════════════════════════════════════════════════════════
section('3. A BILL MONTH OUTSIDE THE ACCEPTED PLAN FILLS NOTHING');
// ════════════════════════════════════════════════════════════════════════════
onUtility(MN_RULE, MN_FIELDS, MN_PLAN);
run('renderMonthlyUsage();');
serverFields(Object.assign({}, BILL, { usage_month: 3, usage_year: 2026 }));
check('March 2026 is not in the plan, so no usage is filled',
      run('Object.keys(monthlyUsage).length') === 0);
serverFields(Object.assign({}, BILL, { usage_kwh: 0, usage_month: 11 }));
check('a zero reading is not filled', run('Object.keys(monthlyUsage).length') === 0);

// ════════════════════════════════════════════════════════════════════════════
section('4. ACCOUNT NUMBERS: XCEL NORMALIZED, OTHERS UNTOUCHED');
// ════════════════════════════════════════════════════════════════════════════
onUtility(MN_RULE, MN_FIELDS, MN_PLAN);
for (const [raw, want] of [['51-0099887766-5', '5100998877665'], ['5100998877665', '5100998877665'],
                           [' 51 0099887766 5 ', '5100998877665'], ['51\u20130099887766\u20135', '5100998877665'],
                           ['51-0000000001-0', '5100000000010'], ['*********7665', '*********7665']]) {
  check(`xcel ${JSON.stringify(raw)} -> ${want}`, run(`normalizeAcctValue(${JSON.stringify(raw)})`) === want);
}
check('the normalized 13 digits pass Xcel\'s published pattern',
      run("acctLengthOk(currentUtilityRule(), normalizeAcctValue('51-0099887766-5'))") === true);
check('the printed form with two dashes would NOT pass (why it is normalized)',
      run("acctLengthOk(currentUtilityRule(), '51-0099887766-5')") === false);
run('configureBillUtilityRules();');
const acctEl = el('c-acct');
check('paste and input handlers are attached to the existing field',
      (acctEl._listeners.paste || []).length === 1 && (acctEl._listeners.input || []).length === 1);
let prevented = false;
acctEl.value = ''; acctEl.selectionStart = 0; acctEl.selectionEnd = 0;
acctEl._listeners.paste[0]({ preventDefault() { prevented = true; },
                             clipboardData: { getData() { return '51-0099887766-5'; } } });
check('a pasted printed number arrives as all 13 digits', acctEl.value === '5100998877665' && prevented);
acctEl.maxLength = 10;      // even under a tighter limit, the code-set value is not cut
acctEl.value = ''; acctEl.selectionStart = 0; acctEl.selectionEnd = 0;
acctEl._listeners.paste[0]({ preventDefault() {}, clipboardData: { getData() { return '51-0099887766-5'; } } });
check('  ...and is never truncated by the field limit', acctEl.value === '5100998877665');
acctEl.maxLength = 20;
acctEl.value = ''; acctEl.selectionStart = 0; acctEl.selectionEnd = 0;
acctEl._listeners.paste[0]({ preventDefault() {}, clipboardData: { getData() { return '51-0099887766-59999-99999-9'; } } });
check('an over-long paste keeps every digit (23), longer than the field limit',
      acctEl.value === '51009988776659999999999' && acctEl.value.length === 23);
check('  ...and is refused by validation, not silently cut to fit',
      run("acctLengthOk(currentUtilityRule(), '51009988776659999999999')") === false);
acctEl.value = ''; acctEl.selectionStart = 0; acctEl.selectionEnd = 0;
acctEl._listeners.paste[0]({ preventDefault() {}, clipboardData: { getData() { return '51-0000000007-0'; } } });
check('leading zeros and the trailing digit survive a paste', acctEl.value === '5100000000070');
acctEl.value = '51-001'; acctEl.selectionStart = 6;
acctEl._listeners.input[0]();
check('typed dashes are removed as the rep types', acctEl.value === '51001');

onUtility(NG_RULE, null, null);
check('National Grid: value returned exactly as typed', run("normalizeAcctValue('12345-67890')") === '12345-67890');
run('configureBillUtilityRules();');
const ngEl = el('c-acct');
ngEl.value = '';
let ngPrevented = false;
(ngEl._listeners.paste || []).forEach((fn) => fn({ preventDefault() { ngPrevented = true; },
  clipboardData: { getData() { return '12345-67890'; } } }));
check('National Grid: paste is left to the browser', ngPrevented === false);
onUtility({ slug: 'pse-g-nj', display_name: 'PSE&G', account_number_lengths: [] }, null, null);
check('PSE&G NJ: grouped form untouched', run("normalizeAcctValue('1234 5678 901')") === '1234 5678 901');

// ════════════════════════════════════════════════════════════════════════════
section('5. ACCEPTED MONTHS READ NATURALLY');
// ════════════════════════════════════════════════════════════════════════════
const fmt = (ms) => run(`acceptedUsageMonthsText(${JSON.stringify(ms)})`);
check('one year: "December, November or October 2026"',
      fmt([{ month: 12, year: 2026 }, { month: 11, year: 2026 }, { month: 10, year: 2026 }])
      === 'December, November or October 2026');
check('across a year end, each month carries its year',
      fmt([{ month: 1, year: 2027 }, { month: 12, year: 2026 }, { month: 11, year: 2026 }])
      === 'January 2027, December 2026 or November 2026');
check('a single month', fmt([{ month: 10, year: 2026 }]) === 'October 2026');
check('none -> empty', fmt([]) === '');
onUtility(MN_RULE, MN_FIELDS, Object.assign({}, MN_PLAN, { months: MONTHS.map((m) => Object.assign({}, m, { recent: false })) }));
run('renderMonthlyUsage();');
check('no recent months in the plan -> only the no-gaps instruction',
      !el('monthly-usage-intro').innerHTML.includes('Accepted months')
      && el('monthly-usage-intro').innerHTML.includes('do not skip any months'));

const failed = results.filter((r) => !r.ok);
console.log('\n' + '='.repeat(72));
console.log(failed.length ? `XCEL BILL FILL HARNESS - ${failed.length} FAILED`
                          : `XCEL BILL FILL HARNESS - ALL ${results.length} CHECKS PASSED`);
failed.forEach((f) => console.log('  FAIL: ' + f.label));
console.log('='.repeat(72));
process.exit(failed.length ? 1 : 0);
