/*
 * RUNTIME PROOF: the qualification-route chooser and the program picker.
 *
 * THE DEFECT THIS IS FOR. New Jersey and Maryland publish TWO source types
 * with single_source_type true and an EMPTY required_source_types. The old
 * code answered that with `source_types[0]` - silently attesting under
 * qualifying income because it happened to be listed first. For New Jersey
 * that also decided, invisibly, that assistance programs were not required.
 *
 * A substring check cannot catch that class of bug: the code reads the market
 * either way. What matters is which value ends up selected, which controls
 * appear, and what the payload carries - so app.js is evaluated and its real
 * functions are called.
 *
 * THE FIVE MARKETS, with the three shapes they produce:
 *
 *   NY, VA, MN   no chooser, no picker - nothing to ask
 *   MD           chooser, never a picker (lmi_programs: none)
 *   NJ           chooser, and a picker on the assistance route only
 *
 * Every options body below is the shape live staging returned on
 * 2026-11-22/23, program values included - the three NJ programs used here
 * are live values, reconciled on 2026-11-23.
 *
 * Which values they are does not matter to anything this file proves: the
 * picker is built from whatever the market returns, so these three could be
 * any strings and every check below would still be meaningful. The exact
 * live lists are pinned where it DOES matter, in test_nj_md_enrollment.py -
 * see the note in its section 5b for why that pinning exists.
 *
 * node test/qualification_route_harness.js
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
console.log('RUNTIME PROOF - QUALIFICATION ROUTE AND PROGRAM PICKER');
console.log('='.repeat(72));

const ctx = vm.createContext(sandbox);
vm.runInContext(src, ctx, { filename: 'app.js' });
check('app.js evaluates without throwing', true);

function el(id) { return documentStub.getElementById(id); }
function run(code) { return vm.runInContext(code, ctx); }


const INCOME = 'self_attestation_qualifying_income';
const ASSIST = 'self_attestation_assistance_programs';

/* The derived `qualification` payload, exactly as the backend builds it.
   Mirrored here rather than imported because this harness is proving the
   FRONTEND renders it correctly; the backend's own derivation is asserted in
   test_nj_md_enrollment.py. */
function qualification(sources, choiceRequired, defaults, rule, programs,
                       requiredFor, allowedFor) {
  return {
    source_choice_required: choiceRequired,
    sources: sources.map(function (v) {
      return { value: v, label: v === INCOME ? 'Qualifying income'
                                             : 'Assistance program' };
    }),
    default_sources: defaults,
    programs_rule: rule,
    programs: programs,
    programs_required_for: requiredFor,
    programs_allowed_for: allowedFor,
  };
}

const NJ_PROGRAMS = [
  { value: 'self_attestation_liheap', label: 'LIHEAP' },
  { value: 'self_attestation_snap', label: 'SNAP' },
  { value: 'self_attestation_wic', label: 'WIC' },
];

const MARKETS = {
  NY: qualification([], false, [], null, [], {}, {}),
  VA: qualification([INCOME], false, [INCOME], 'optional',
                    [{ value: 'self_attestation_snap', label: 'SNAP' }],
                    { [INCOME]: false }, { [INCOME]: true }),
  MN: qualification([INCOME, ASSIST], false, [INCOME, ASSIST],
                    'derived_from_proof_doc', [],
                    { [INCOME]: false, [ASSIST]: false },
                    { [INCOME]: false, [ASSIST]: false }),
  NJ: qualification([INCOME, ASSIST], true, [],
                    'required_with_self_attestation_assistance_programs',
                    NJ_PROGRAMS,
                    { [INCOME]: false, [ASSIST]: true },
                    { [INCOME]: false, [ASSIST]: true }),
  MD: qualification([INCOME, ASSIST], true, [], 'none', [],
                    { [INCOME]: false, [ASSIST]: false },
                    { [INCOME]: false, [ASSIST]: false }),
};

/* Put the form in the state it would be in on arrival at the attestation
   step for this market, with the household answers already given so the
   submit gate turns on the route and programs alone. */
function arriveAt(state, opts) {
  const o = opts || {};
  elCache.clear();
  run('selfAttestation = {reference: null, occupancy: null, county: "",'
    + ' choice: null, countyIncomeLimits: null, source: "", programs: []};');
  run('selfAttestation.reference = ' + JSON.stringify({
    state: state,
    sends_status: state === 'NY',
    income_basis: state === 'NY' ? 'statewide_table' : 'per_county',
    counties: ['Essex County'],
    thresholds: [{ occupancy: 3, income_level_cents: 5000000 }],
    county: null, county_locked: false,
    qualification: MARKETS[state],
  }) + ';');
  run('selfAttestation.occupancy = 3;');
  run('selfAttestation.county = "Essex County";');
  run('selfAttestation.choice = "below";');
  if (o.source) run('selfAttestation.source = ' + JSON.stringify(o.source) + ';');
  if (o.programs) run('selfAttestation.programs = ' + JSON.stringify(o.programs) + ';');
  run('renderQualificationRoutes();');
  run('updateSelfAttestationReady();');
}

function routeButtons() {
  return [...(el('sa-routes').innerHTML || '')
    .matchAll(/data-source="([^"]+)"/g)].map((m) => m[1]);
}
function selectedRoutes() {
  return [...(el('sa-routes').innerHTML || '')
    .matchAll(/class="sa-opt selected"[^>]*data-source="([^"]+)"/g)].map((m) => m[1]);
}
function programBoxes() {
  return [...(el('sa-programs').innerHTML || '')
    .matchAll(/value="([^"]+)"/g)].map((m) => m[1]);
}
function submitEnabled() {
  run('updateSelfAttestationReady();');
  return el('sa-submit').disabled === false;
}
function payload() { return run('buildSelfAttestationPayload()'); }

async function main() {
// ============================================================================
section('1. THE CHOOSER APPEARS ONLY WHERE THE MARKET ASKS');
// ============================================================================
for (const st of ['NY', 'VA', 'MN']) {
  arriveAt(st);
  check(`${st}: no chooser - the market has nothing to ask`,
        el('sa-route-wrap').style.display === 'none');
  check('  ...and no route buttons rendered', routeButtons().length === 0);
  check('  ...and no program picker',
        el('sa-programs-wrap').style.display === 'none');
}
for (const st of ['NJ', 'MD']) {
  arriveAt(st);
  check(`${st}: the chooser is shown`,
        el('sa-route-wrap').style.display !== 'none');
  check('  ...offering both routes',
        routeButtons().length === 2
        && routeButtons().indexOf(INCOME) !== -1
        && routeButtons().indexOf(ASSIST) !== -1);
  check('  ...labelled for a rep, not with the API value',
        /Qualifying income/.test(el('sa-routes').innerHTML)
        && /Assistance program/.test(el('sa-routes').innerHTML));
}

// ============================================================================
section('2. NO ROUTE IS EVER AUTO-SELECTED');
// ============================================================================
// The defect, stated directly: with required_source_types empty, the old code
// returned source_types[0].
for (const st of ['NJ', 'MD']) {
  arriveAt(st);
  check(`${st}: nothing is selected on arrival`, selectedRoutes().length === 0);
  check('  ...the stored route is empty', run('selfAttestation.source') === '');
  check('  ...and it is NOT the first source type',
        run('selfAttestation.source') !== INCOME);
  check('  ...so Continue is disabled until the rep chooses', !submitEnabled());
  check('  ...and the payload carries no route',
        payload().lmi_source_selection === undefined);
}
// Where the market HAS decided, the route resolves without a choice.
arriveAt('MN');
check('MN resolves both sources without asking',
      run('selectedQualificationSource()') === INCOME
      && (MARKETS.MN.default_sources || []).length === 2);
check('  ...and Continue is enabled with no route chosen', submitEnabled());
arriveAt('VA');
check('VA resolves its single source', run('selectedQualificationSource()') === INCOME);
check('  ...and Continue is enabled', submitEnabled());

// ============================================================================
section('3. NEW JERSEY: THE PICKER FOLLOWS THE ROUTE');
// ============================================================================
arriveAt('NJ');
run(`selectQualificationSource(${JSON.stringify(INCOME)});`);
check('income route selected', selectedRoutes()[0] === INCOME);
check('  ...NO program picker on the income route',
      el('sa-programs-wrap').style.display === 'none');
check('  ...Continue is enabled', submitEnabled());
let p = payload();
check('  ...the payload sends exactly one route',
      JSON.stringify(p.lmi_source_selection) === JSON.stringify([INCOME]));
check('  ...and NO lmi_programs key at all', !('lmi_programs' in p));

run(`selectQualificationSource(${JSON.stringify(ASSIST)});`);
check('assistance route selected', selectedRoutes()[0] === ASSIST);
check('  ...the program picker appears',
      el('sa-programs-wrap').style.display !== 'none');
check('  ...populated from the market, not from the markup',
      programBoxes().length === NJ_PROGRAMS.length
      && programBoxes()[0] === NJ_PROGRAMS[0].value);
check('  ...labelled with the market\'s own labels',
      /LIHEAP/.test(el('sa-programs').innerHTML));
check('  ...Continue is DISABLED until a program is chosen', !submitEnabled());
check('  ...and the payload carries no programs yet',
      !('lmi_programs' in payload()));

run(`toggleQualificationProgram(${JSON.stringify(NJ_PROGRAMS[0].value)}, true);`);
check('choosing one program enables Continue', submitEnabled());
p = payload();
check('  ...and the payload carries it',
      JSON.stringify(p.lmi_programs) === JSON.stringify([NJ_PROGRAMS[0].value]));
run(`toggleQualificationProgram(${JSON.stringify(NJ_PROGRAMS[1].value)}, true);`);
check('a second program is carried too', payload().lmi_programs.length === 2);
run(`toggleQualificationProgram(${JSON.stringify(NJ_PROGRAMS[0].value)}, false);`);
check('unticking one removes it',
      JSON.stringify(payload().lmi_programs) === JSON.stringify([NJ_PROGRAMS[1].value]));
run(`toggleQualificationProgram(${JSON.stringify(NJ_PROGRAMS[1].value)}, false);`);
check('unticking the last one disables Continue again', !submitEnabled());

// SWITCHING BACK MUST DROP THE PROGRAMS. Leaving them would send programs
// alongside an income attestation, which New Jersey forbids - and the rep
// could not see they were still set, because the picker is hidden.
run(`selectQualificationSource(${JSON.stringify(ASSIST)});`);
run(`toggleQualificationProgram(${JSON.stringify(NJ_PROGRAMS[0].value)}, true);`);
check('programs are set on the assistance route',
      run('chosenPrograms()').length === 1);
run(`selectQualificationSource(${JSON.stringify(INCOME)});`);
check('switching to income CLEARS the programs',
      run('chosenPrograms()').length === 0);
check('  ...and the payload carries none', !('lmi_programs' in payload()));
check('  ...with Continue enabled, since income needs no program',
      submitEnabled());

// ============================================================================
section('4. MARYLAND: A CHOICE, AND NEVER A PICKER');
// ============================================================================
for (const route of [INCOME, ASSIST]) {
  arriveAt('MD');
  run(`selectQualificationSource(${JSON.stringify(route)});`);
  const name = route === INCOME ? 'income' : 'assistance';
  check(`MD ${name}: the route is selected`, selectedRoutes()[0] === route);
  check('  ...NO program picker - lmi_programs is `none`',
        el('sa-programs-wrap').style.display === 'none');
  check('  ...no program checkboxes at all', programBoxes().length === 0);
  check('  ...Continue is enabled with no program', submitEnabled());
  const mp = payload();
  check('  ...exactly one route is sent',
        JSON.stringify(mp.lmi_source_selection) === JSON.stringify([route]));
  check('  ...NEVER an lmi_programs key', !('lmi_programs' in mp));
  check('  ...and NEVER a status key', !('status' in mp));
}
// THE NJ/MD DIFFERENCE, on adjacent lines.
arriveAt('NJ');
run(`selectQualificationSource(${JSON.stringify(ASSIST)});`);
const njPickerShown = el('sa-programs-wrap').style.display !== 'none';
arriveAt('MD');
run(`selectQualificationSource(${JSON.stringify(ASSIST)});`);
const mdPickerShown = el('sa-programs-wrap').style.display !== 'none';
check('the SAME assistance route shows a picker in NJ and not in MD',
      njPickerShown === true && mdPickerShown === false);

// ============================================================================
section('5. STATUS, AND THE THREE LIVE MARKETS UNCHANGED');
// ============================================================================
arriveAt('NY');
const nyp = payload();
check('NY still sends status', nyp.status === 'accepted');
check('  ...and no route key - the market publishes no choice',
      !('lmi_source_selection' in nyp));
check('  ...and no programs', !('lmi_programs' in nyp));
for (const st of ['VA', 'MN']) {
  arriveAt(st);
  const q = payload();
  check(`${st} sends NO status`, !('status' in q));
  check('  ...carries the qualifies answer instead', q.qualifies === true);
  check('  ...no route key, since there is no choice to make',
        !('lmi_source_selection' in q));
  check('  ...and no programs', !('lmi_programs' in q));
}
for (const st of ['NJ', 'MD']) {
  arriveAt(st);
  run(`selectQualificationSource(${JSON.stringify(INCOME)});`);
  check(`${st} sends NO status`, !('status' in payload()));
}

// ============================================================================
section('6. A RESUMED ENROLLMENT RESTORES THE REP\'S OWN CHOICE');
// ============================================================================
arriveAt('NJ', { source: ASSIST, programs: [NJ_PROGRAMS[0].value] });
check('the restored route is selected', selectedRoutes()[0] === ASSIST);
check('  ...the picker is shown',
      el('sa-programs-wrap').style.display !== 'none');
check('  ...with the restored program ticked',
      /value="self_attestation_liheap" checked/.test(el('sa-programs').innerHTML));
check('  ...and Continue is enabled, not asking again', submitEnabled());

// ============================================================================
section('7. NOTHING SURVIVES INTO THE NEXT ENROLLMENT');
// ============================================================================
arriveAt('NJ', { source: ASSIST, programs: [NJ_PROGRAMS[0].value] });
run('resetWizardState();');
check('reset clears the route', run('selfAttestation.source') === '');
check('  ...and the programs', run('chosenPrograms()').length === 0);
check('  ...and the reference with them', run('selfAttestation.reference') === null);

// ============================================================================
section('8. A MISSING programs FIELD DOES NOT TAKE THE FORM DOWN');
// ============================================================================
// selfAttestation is rebuilt in several places, and `programs` is newer than
// all of them - including the other runtime harnesses, which is how this was
// found. Reading .length off a missing field threw.
run('selfAttestation = {reference: null, occupancy: 3, county: "Essex County",'
  + ' choice: "below", countyIncomeLimits: null};');
run('selfAttestation.reference = {sends_status: false, qualification: '
  + JSON.stringify(MARKETS.NJ) + '};');
let threw = null;
try { run('renderQualificationRoutes(); updateSelfAttestationReady();'); }
catch (e) { threw = String(e); }
check('a selfAttestation built without `programs` does not throw', threw === null);
check('  ...and the field is repaired in place', run('chosenPrograms()').length === 0);
}

main().then(function () {
  const failed = results.filter((r) => !r.ok);
  console.log('\n' + '='.repeat(72));
  if (failed.length) {
    console.log(`QUALIFICATION ROUTE HARNESS - ${failed.length} FAILED`);
    failed.forEach((f) => console.log('  FAIL: ' + f.label));
    console.log('='.repeat(72));
    process.exit(1);
  }
  console.log(`QUALIFICATION ROUTE HARNESS - ALL ${results.length} CHECKS PASSED`);
  console.log('='.repeat(72));
}, function (err) {
  console.error('\nQUALIFICATION ROUTE HARNESS - THREW');
  console.error(err && err.stack ? err.stack : err);
  process.exit(1);
});
