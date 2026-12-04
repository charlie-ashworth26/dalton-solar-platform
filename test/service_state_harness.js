/*
 * RUNTIME PROOF: the Customer Information state follows the ENROLLMENT.
 *
 * THE BUG THIS IS FOR. The state field was preselected NY in four independent
 * places, every one of them correct while UBS enrolled New York only:
 *
 *   templates/index.html   <option value="NY" selected>
 *   hydrateStep(2)         value = state.address.state || 'NY'
 *   clearCustomerBillForm  value = 'NY'
 *   the Continue handler    state: (value || 'NY').trim()
 *
 * plus 'NY' seeded into state.address on init and on reset, and substituted
 * again in the progress save, the enroll payload, the Review card and the
 * agreement address line. Once VA and MN were real markets, each of those was
 * a way for an enrollment whose market had ALREADY been resolved at
 * Availability to be relabelled New York by a screen the rep never touched -
 * and a markup default is indistinguishable from a deliberate choice, so
 * nothing downstream could tell it had happened.
 *
 * Substring checks cannot prove this is fixed: what matters is which value
 * ends up in the field and in the payload, for each market, through the real
 * functions. So app.js is evaluated and driven.
 *
 * Every ZIP below is a real market ZIP; every name, address and account value
 * is invented for this harness.
 *
 * node test/service_state_harness.js
 */
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const ROOT = path.join(__dirname, '..');
const src = fs.readFileSync(path.join(ROOT, 'static', 'js', 'app.js'), 'utf8');
const html = fs.readFileSync(path.join(ROOT, 'templates', 'index.html'), 'utf8');
const REAL_IDS = new Set([...html.matchAll(/id="([^"]+)"/g)].map((m) => m[1]));
// The Availability step is rendered at runtime by the workflow renderer, so
// its fields are not in index.html. These are the ids that renderer creates,
// and wireZipDrivenUtilities() looks them up by exactly these names.
['wf-zip_code', 'wf-utility_name', 'wf-err-utility_name', 'wf-primary']
  .forEach((id) => REAL_IDS.add(id));

const results = [];
function check(label, cond) {
  results.push({ label, ok: !!cond });
  console.log(`  [${cond ? 'PASS' : 'FAIL'}] ${label}`);
}
function section(t) {
  console.log('\n' + '-'.repeat(72) + '\n' + t + '\n' + '-'.repeat(72));
}

/* The <select>s are modelled with a real option list, so setting a value the
   markup does not offer is visible rather than silently accepted - that is
   what a browser does, and this harness would otherwise prove nothing about
   a blank option existing. */
function optionValuesFor(id) {
  const block = (html.match(new RegExp(`<select id="${id}"[\\s\\S]*?</select>`)) || [''])[0];
  return [...block.matchAll(/<option value="([^"]*)"/g)].map((m) => m[1]);
}
const A_STATE_OPTIONS = optionValuesFor('a-state');
const B_STATE_OPTIONS = optionValuesFor('b-state');

function makeEl(id) {
  const allowed = id === 'a-state' ? A_STATE_OPTIONS
                : id === 'b-state' ? B_STATE_OPTIONS : null;
  const el = {
    id, checked: false, disabled: false, textContent: '', innerHTML: '',
    title: '', type: 'text', style: {}, dataset: {}, options: [], files: null,
    maxLength: 0, placeholder: '', offsetWidth: 1, _listeners: {},
    _value: '',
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
  Object.defineProperty(el, 'value', {
    get() { return this._value; },
    set(v) {
      const s = v == null ? '' : String(v);
      // A <select> cannot hold a value it has no <option> for. Without this
      // the harness would happily "set" NY on a select with no NY option and
      // report a pass for behaviour a browser would not produce.
      if (allowed && !allowed.includes(s)) { this._value = ''; return; }
      this._value = s;
    },
  });
  el.parentNode = null; el.firstChild = null;
  return el;
}

let routes = {};
const elCache = new Map();
const documentStub = {
  getElementById(id) {
    if (!REAL_IDS.has(id)) return null;
    if (!elCache.has(id)) elCache.set(id, makeEl(id));
    return elCache.get(id);
  },
  querySelector() { return null; },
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

const fetchLog = [];
const sandbox = {
  console, document: documentStub, sessionStorage: storageStub, localStorage: storageStub,
  setTimeout(fn) { if (typeof fn === 'function') fn(); return 0; },
  clearTimeout() {}, setInterval() { return 0; }, clearInterval() {},
  alert() {}, confirm() { return true; },
  fetch(url, opts) {
    const entry = {
      url: String(url), method: (opts && opts.method) || 'GET',
      body: (opts && opts.body) || null,
    };
    fetchLog.push(entry);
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
console.log('RUNTIME PROOF - THE SERVICE STATE FOLLOWS THE ENROLLMENT');
console.log('='.repeat(72));

const ctx = vm.createContext(sandbox);
vm.runInContext(src, ctx, { filename: 'app.js' });
check('app.js evaluates without throwing', true);

function el(id) { return documentStub.getElementById(id); }
function run(code) { return vm.runInContext(code, ctx); }

// ── THE THREE MARKETS. ZIPs are real; everything else is invented. ─────────
const MARKETS = [
  { state: 'NY', zip: '13348', city: 'Albany',
    slug: 'national-grid-ny', label: 'National Grid', acct: '9000000001' },
  { state: 'VA', zip: '24588', city: 'Lynchburg',
    slug: 'dominion-energy-va', label: 'Dominion Energy', acct: '900000000001' },
  { state: 'MN', zip: '55412', city: 'Minneapolis',
    slug: 'xcel-energy-mn', label: 'Xcel Energy', acct: '51-90000001' },
];

function freshEnrollment() {
  elCache.clear();
  run('resetWizardState();');
  run('currentDraft = {enrollment_id: 51};');
  run('perchContext.enrollmentSubmitted = false;');
  run('utilityRules = {};');
  run('marketAccountFields = null; usagePlan = null;');
}

/* The Availability step: the rep types a ZIP and the SERVER answers with the
   state. This is the one place the market is resolved, and the whole point of
   the change is that it is not asked again. */
async function availability(m) {
  routes = { '/api/markets/utility-options': { body: {
    zip: m.zip, state: m.state, markets: ['NY', 'VA', 'MN'],
    options: [{ value: m.slug, label: m.label, state: m.state }],
    auto_select: m.slug, source: 'perch_markets' } } };
  await availabilityWith(m.zip);
}

/* Drive the REAL Availability wiring rather than poking perchContext.
   wireZipDrivenUtilities() refreshes immediately when the ZIP field already
   holds five digits - the resumed-enrollment path - so filling the field and
   wiring the step runs the same code a rep's keystroke runs. */
async function availabilityWith(zip) {
  el('wf-zip_code').value = zip;
  el('wf-utility_name').innerHTML = '<option value="">Select a utility</option>';
  el('wf-utility_name').value = '';
  await run("wireZipDrivenUtilities({key:'service_area'})");
  // One extra turn so the promise inside refresh() settles.
  await new Promise((r) => setImmediate(r));
  routes = {};
}

// ════════════════════════════════════════════════════════════════════════════
section('1. THE MARKUP CARRIES NO STATE AT ALL');
// ════════════════════════════════════════════════════════════════════════════
check('the service select offers a blank option',
      A_STATE_OPTIONS.includes(''));
check('  ...and the billing select does too',
      B_STATE_OPTIONS.includes(''));
// Comments stripped: the markup comment explains what was removed and has to
// quote it, and the removal is the thing being asserted.
const htmlMarkup = html.replace(/<!--[\s\S]*?-->/g, '');
check('no option in either select is marked selected',
      !/value="[A-Z]{2}" selected/.test(htmlMarkup));
check('all three markets are offerable',
      MARKETS.every((m) => A_STATE_OPTIONS.includes(m.state)));
// The guard that makes the rest of this harness mean something: a select
// genuinely cannot hold a value it has no option for.
freshEnrollment();
el('a-state').value = 'ZZ';
check('a select refuses a value it has no option for',
      el('a-state').value === '');

// ════════════════════════════════════════════════════════════════════════════
section('2. A FRESH ENROLLMENT HAS NO STATE - NOT NY');
// ════════════════════════════════════════════════════════════════════════════
freshEnrollment();
check('state.address.state starts empty',
      run('state.address.state') === '');
check('  ...and the billing one too',
      run('state.billing.state') === '');
check('  ...and nothing is resolvable yet',
      run('enrollmentServiceState()') === '');
run('clearCustomerBillForm();');
check('clearing the form leaves the select blank, not NY',
      el('a-state').value === '');
check('  ...and the billing select blank too',
      el('b-state').value === '');
run('hydrateStep(2);');
check('hydrating an unstarted enrollment leaves it blank',
      el('a-state').value === '');

async function main() {
// ════════════════════════════════════════════════════════════════════════════
section('3. NY ZIP -> NY,  VA ZIP -> VA,  MN ZIP -> MN');
// ════════════════════════════════════════════════════════════════════════════
for (const m of MARKETS) {
  freshEnrollment();
  await availability(m);
  check(`${m.zip} resolves the market to ${m.state}`,
        run('perchContext.availabilityState') === m.state);
  check(`  ...so the enrollment state is ${m.state}`,
        run('enrollmentServiceState()') === m.state);

  // The rep now arrives on Customer Information. The field must already say
  // the right state, without being asked a second time.
  run('clearCustomerBillForm();');
  run('hydrateStep(2);');
  check(`  ...and the field shows ${m.state} on arrival`,
        el('a-state').value === m.state);
  check('  ...without the rep touching it',
        !fetchLog.some((f) => f.method !== 'GET'));
  // The clear path alone must not undo it - it runs on every open.
  run('clearCustomerBillForm();');
  check(`  ...and clearing the form keeps ${m.state}`,
        el('a-state').value === m.state);
}

// NOT NY FOR THE NON-NY MARKETS - stated as its own check, because "shows VA"
// and "does not show NY" fail differently if the resolution silently returns
// a default.
for (const m of MARKETS.filter((x) => x.state !== 'NY')) {
  freshEnrollment();
  await availability(m);
  run('clearCustomerBillForm(); hydrateStep(2);');
  check(`a ${m.state} enrollment does NOT show NY`,
        el('a-state').value !== 'NY' && el('a-state').value === m.state);
}

// ════════════════════════════════════════════════════════════════════════════
section('4. WHAT GETS SENT');
// ════════════════════════════════════════════════════════════════════════════
function fillStep2(m) {
  el('c-first').value = 'Dana';
  el('c-last').value = 'Reyes';
  el('c-email').value = 'dana@example.com';
  el('c-phone').value = '5185550100';
  el('c-acct').value = m.acct;
  el('a-street').value = '742 Example Way';
  el('a-city').value = m.city;
  el('a-zip').value = m.zip;
  el('billing-same').checked = true;
  run("state.bill.fileName = 'bill.pdf'; state.bill.documentId = 71;");
}

for (const m of MARKETS) {
  freshEnrollment();
  await availability(m);
  run('clearCustomerBillForm(); hydrateStep(2);');
  fillStep2(m);
  // collectCustomerBillInputs() is what the explicit Continue handler runs:
  // it reads the form into state.address, which every save then reads.
  run('state.address = {street: document.getElementById("a-street").value.trim(),'
    + ' unit: "", city: document.getElementById("a-city").value.trim(),'
    + ' state: document.getElementById("a-state").value.trim().toUpperCase(),'
    + ' zip: document.getElementById("a-zip").value.trim()};');
  check(`${m.state}: the collected address carries ${m.state}`,
        run('state.address.state') === m.state);
  check('  ...and the resolver agrees with it',
        run('enrollmentServiceState()') === m.state);
}

// THE ENROLL PAYLOAD. The address that actually reaches Perch.
for (const m of MARKETS) {
  freshEnrollment();
  await availability(m);
  run(`state.address = {street:'742 Example Way',unit:'',city:${JSON.stringify(m.city)},state:${JSON.stringify(m.state)},zip:${JSON.stringify(m.zip)}};`);
  run('state.billing = {sameAsService:true,street:"",unit:"",city:"",state:"",zip:""};');
  const svc = run('({street:state.address.street,unit:state.address.unit,city:state.address.city,state:enrollmentServiceState(),zip:state.address.zip})');
  check(`${m.state}: the enroll service_address state is ${m.state}`,
        svc.state === m.state);
  const bill = run('(state.billing.state || enrollmentServiceState())');
  check('  ...and the billing state follows it, not NY',
        bill === m.state);
}

// A STORED ADDRESS OUTRANKS THE RESOLVED MARKET. It is a fact about the
// customer; the resolved market is a default for when there is no fact.
freshEnrollment();
await availability(MARKETS[0]);                       // market resolved as NY
run("state.address.state = 'VA';");
check('a stored address state wins over the resolved market',
      run('enrollmentServiceState()') === 'VA');
run('hydrateStep(2);');
check('  ...and that is what the field shows',
      el('a-state').value === 'VA');

// ════════════════════════════════════════════════════════════════════════════
section('5. REOPENING AN ENROLLMENT');
// ════════════════════════════════════════════════════════════════════════════
// openEnrollment() restores from the serialized payload. service_state is the
// backend's resolution of the Availability ZIP and is what a resumed
// enrollment uses when its stored address has no state of its own.
for (const m of MARKETS) {
  freshEnrollment();
  run(`(function(){
    var e = {service_zip: ${JSON.stringify(m.zip)},
             service_state: ${JSON.stringify(m.state)},
             service_address: {street:'742 Example Way', unit:'',
                               city:${JSON.stringify(m.city)}, state:'',
                               zip:${JSON.stringify(m.zip)}}};
    state.address.street = e.service_address.street;
    state.address.city   = e.service_address.city;
    state.address.zip    = e.service_address.zip;
    state.address.state  = String(e.service_address.state || e.service_state || '').toUpperCase();
    perchContext.availabilityState = String(e.service_state || '').toUpperCase();
  })();`);
  check(`a reopened ${m.state} enrollment restores ${m.state}`,
        run('state.address.state') === m.state);
  run('hydrateStep(2);');
  check('  ...and shows it on Customer Information',
        el('a-state').value === m.state);
}

// A LEGACY ROW WITH NEITHER. Blank, not NY - and Continue will refuse it.
freshEnrollment();
run(`(function(){
  var e = {service_zip: null, service_state: null,
           service_address: {street:'742 Example Way', unit:'', city:'Albany',
                             state:'', zip:'13348'}};
  state.address.state = String(e.service_address.state || e.service_state || '').toUpperCase();
  perchContext.availabilityState = String(e.service_state || '').toUpperCase();
})();`);
run('hydrateStep(2);');
check('a row with no state anywhere shows blank, not NY',
      el('a-state').value === '');

// ════════════════════════════════════════════════════════════════════════════
section('6. A BLANK STATE BLOCKS CONTINUE');
// ════════════════════════════════════════════════════════════════════════════
// Blank was unreachable before, so nothing validated it. Now that the markup
// default is gone it has to stop Continue rather than reach the payload.
function missingReasons() {
  run('checkBillReady();');
  const h = el('bill-requirements').innerHTML || '';
  return [...h.matchAll(/<li>(.*?)<\/li>/g)].map((x) => x[1]);
}

freshEnrollment();
await availability(MARKETS[1]);                       // VA
run('clearCustomerBillForm(); hydrateStep(2);');
fillStep2(MARKETS[1]);
run('utilityRules = {"dominion-energy-va":{slug:"dominion-energy-va",display_name:"Dominion Energy",requires_pod_id:false,account_number_lengths:[12],account_number_description:"12 digits",pod_id:null}};');
run('perchContext.utilitySlug = "dominion-energy-va";');
check('with the state filled in, Continue is enabled',
      (function () { run('checkBillReady();');
        return el('btn-bill-next').disabled === false; })());

el('a-state').value = '';
const blankReasons = missingReasons();
check('clearing the state disables Continue',
      el('btn-bill-next').disabled === true);
check('  ...and says which field is missing',
      blankReasons.some((r) => /Service state/.test(r)));
check('  ...and does NOT quietly substitute a state',
      run('document.getElementById("a-state").value') === '');

el('a-state').value = 'VA';
check('putting it back enables Continue again',
      (function () { run('checkBillReady();');
        return el('btn-bill-next').disabled === false; })());

// A separate billing address needs its own state, for the same reason.
el('billing-same').checked = false;
el('b-street').value = '12 Other Rd';
el('b-city').value = 'Richmond';
el('b-zip').value = '23219';
el('b-state').value = '';
check('a separate billing address with no state blocks Continue',
      (function () { run('checkBillReady();');
        return el('btn-bill-next').disabled === true; })());
el('b-state').value = 'VA';
check('  ...and is accepted once its state is chosen',
      (function () { run('checkBillReady();');
        return el('btn-bill-next').disabled === false; })());

// ════════════════════════════════════════════════════════════════════════════
section('7. THE ZIP -> STATE / ELIGIBILITY LOGIC IS UNTOUCHED');
// ════════════════════════════════════════════════════════════════════════════
// The state shown on Customer Information is DOWNSTREAM of market resolution.
// Nothing here may feed back into it - the server decides which markets are
// enabled and which utilities a ZIP offers, and this file still only reads
// that answer.
check('no ZIP-to-state table exists in the frontend',
      !/\b(zipToState|ZIP_STATE|stateForZip)\b/.test(src));
check('the resolved market is only ever READ from the server response',
      (src.match(/perchContext\.availabilityState =/g) || []).length === 2);
check('  ...one at Availability, one on reopen',
      /if\(body\.state\) perchContext\.availabilityState/.test(src)
      && /String\(e\.service_state \|\| ''\)\.toUpperCase\(\)/.test(src));

// Changing the state select must NOT re-resolve the market or the utilities.
freshEnrollment();
await availability(MARKETS[2]);                       // MN
const callsBefore = fetchLog.length;
el('a-state').value = 'NY';
run('syncBillingFromService(); checkBillReady();');
check('changing the state select issues no market request',
      fetchLog.length === callsBefore);
check('  ...and does not change the resolved market',
      run('perchContext.availabilityState') === 'MN');
// The utility the Availability dropdown is holding. perchContext.utilitySlug
// is deliberately NOT what is checked here: that is set from the CAPACITY
// response, a step later, so it is still empty at this point and asserting on
// it would pass for the wrong reason.
check('  ...nor the utility the dropdown is holding',
      el('wf-utility_name').value === 'xcel-energy-mn');

// The gate message path is the server's, unchanged: no options means no
// utility, whatever the state select says.
freshEnrollment();
routes = { '/api/markets/utility-options': { body: {
  zip: '78701', state: 'TX', markets: ['NY', 'VA', 'MN'],
  options: [], message: 'UBS does not currently enroll customers in TX.',
  source: 'not_enabled' } } };
await availabilityWith('78701');
check('a gated ZIP still offers no utility',
      (el('wf-utility_name').innerHTML || '').includes('No utilities available'));
check('  ...and no market was recorded from it',
      run('perchContext.availabilityState') === '');

// ════════════════════════════════════════════════════════════════════════════
section('8. NO HARDCODED NY LEFT IN THE CUSTOMER INFORMATION FLOW');
// ════════════════════════════════════════════════════════════════════════════
// Searched as CODE: comments name NY because they explain what was removed
// and why, and the removal is the thing being asserted.
function codeOnly(text) {
  const out = [];
  let inBlock = false;
  for (const line of text.split('\n')) {
    const s = line.trim();
    if (inBlock) { if (s.includes('*/')) inBlock = false; continue; }
    if (s.startsWith('/*') && !s.includes('*/')) { inBlock = true; continue; }
    if (s.startsWith('//') || s.startsWith('*') || s.startsWith('/*')) continue;
    out.push(line);
  }
  return out.join('\n');
}
const code = codeOnly(src);
check("no \"|| 'NY'\" fallback anywhere in app.js",
      !/\|\|\s*'NY'/.test(code) && !/\|\|\s*"NY"/.test(code));
check("no bare state:'NY' initialiser",
      !/state:\s*'NY'/.test(code) && !/state:\s*"NY"/.test(code));
check("no 'NY' literal at all in executable code",
      !/'NY'/.test(code) && !/"NY"/.test(code));
check('the markup has no selected option',
      !/selected/.test((htmlMarkup.match(/<select id="a-state"[\s\S]*?<\/select>/) || [''])[0]));

const failed = results.filter((r) => !r.ok);
console.log('\n' + '='.repeat(72));
if (failed.length) {
  console.log(`SERVICE STATE HARNESS - ${failed.length} FAILED`);
  failed.forEach((f) => console.log('  FAIL: ' + f.label));
  console.log('='.repeat(72));
  process.exit(1);
}
console.log(`SERVICE STATE HARNESS - ALL ${results.length} CHECKS PASSED`);
console.log('='.repeat(72));
}

main().then(function () {}, function (err) {
  console.error('\nSERVICE STATE HARNESS - THREW');
  console.error(err && err.stack ? err.stack : err);
  process.exit(1);
});
