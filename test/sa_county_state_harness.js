/*
 * THE COUNTY ON THE ELIGIBILITY STEP - interaction tests.
 *
 * REPORTED (manual NJ / MD staging testing):
 *
 *   a) BGE / MD / 21201. The capacity there is unrestricted, so Customer &
 *      Bill correctly never asks for a county - and the rep then could not
 *      complete the self-attestation, which needs one regardless.
 *
 *   b) An Eligibility screen showing a DISABLED county selector reading
 *      "Select a county", under help text naming Essex County - a New Jersey
 *      county, on a Maryland enrollment.
 *
 * TWO REQUIREMENTS, ONE NAME. Capacity needs a county only where Perch
 * restricts capacity by county; self-attestation needs one always. An
 * unrestricted location satisfies the first by never asking, which leaves the
 * second with nothing collected.
 *
 * CAUSE of both: renderSelfAttestation() set the county control's options,
 * its disabled flag and its help line ONLY in the bound (county_locked)
 * branch, and nothing ever set them back. resetWizardState() emptied the
 * options and the value but left `disabled` and the help text standing. So a
 * later enrollment rendered a repopulated but still-disabled selector under
 * the previous enrollment's help text - and because the list was populated
 * only while empty, it could also outlive the state it belonged to.
 *
 * The server was already correct and is asserted so in
 * test/test_nj_md_staging_defects.py: for a fresh BGE 21201 enrollment the
 * reference returns county null, county_locked false and all 24 Maryland
 * counties. Everything below DRIVES THE REAL FUNCTIONS against the real
 * markup ids and reads what the rep would see.
 */
const fs = require('fs'), path = require('path'), vm = require('vm');
const ROOT = path.join(__dirname, '..');
const src = fs.readFileSync(path.join(ROOT, 'static', 'js', 'app.js'), 'utf8');
const html = fs.readFileSync(path.join(ROOT, 'templates', 'index.html'), 'utf8');
const IDS = new Set([...html.matchAll(/id="([^"]+)"/g)].map(m => m[1]));
const R = [];
const check = (l, c) => { R.push({l, ok: !!c}); console.log(`  [${c ? 'PASS' : 'FAIL'}] ${l}`); };

const INCOME = 'self_attestation_qualifying_income';
const ASSIST = 'self_attestation_assistance_programs';

/* Perch's complete controlled lists, CONFIRMED 2026-11-24 by
   probe_market_rules.py. Maryland's casing is Perch's own and is NOT tidied:
   "Baltimore City" has a capital C, "Prince George's county" a lowercase one. */
const COUNTIES = {
  NJ: ['Atlantic County', 'Bergen County', 'Burlington County', 'Camden County',
       'Cape May County', 'Cumberland County', 'Essex County',
       'Gloucester County', 'Hudson County', 'Hunterdon County',
       'Mercer County', 'Middlesex County', 'Monmouth County', 'Morris County',
       'Ocean County', 'Passaic County', 'Salem County', 'Somerset County',
       'Sussex County', 'Union County', 'Warren County'],
  MD: ['Allegany County', 'Anne Arundel County', 'Baltimore City',
       'Baltimore County', 'Calvert County', 'Caroline County',
       'Carroll County', 'Cecil County', 'Charles County', 'Dorchester County',
       'Frederick County', 'Garrett County', 'Harford County', 'Howard County',
       'Kent County', 'Montgomery County', "Prince George's county",
       "Queen Anne's County", 'Somerset County', "St. Mary's County",
       'Talbot County', 'Washington County', 'Wicomico County',
       'Worcester County'],
  VA: ['Accomack County', 'Albemarle County', 'Alexandria city',
       'Arlington County', 'Fairfax County', 'Richmond city'],
  MN: ['Anoka County', 'Dakota County', 'Hennepin County', 'Ramsey County',
       'Washington County'],
  NY: ['Albany', 'Erie', 'Monroe', 'Oneida', 'Onondaga'],
};

const QUAL = {
  NY: {source_choice_required:false, sources:[], default_sources:[],
       programs_rule:null, programs:[], programs_required_for:{},
       programs_allowed_for:{}, income_required_default:true,
       income_required_for:{}},
  VA: {source_choice_required:false,
       sources:[{value:INCOME, label:'Qualifying income', is_assistance:false}],
       default_sources:[INCOME], programs_rule:'optional', programs:[],
       programs_required_for:{[INCOME]:false}, programs_allowed_for:{[INCOME]:true},
       income_required_default:true, income_required_for:{[INCOME]:true}},
  MN: {source_choice_required:false,
       sources:[{value:INCOME, label:'Qualifying income', is_assistance:false},
                {value:ASSIST, label:'Assistance programs', is_assistance:true}],
       default_sources:[INCOME, ASSIST], programs_rule:'derived_from_proof_doc',
       programs:[], programs_required_for:{[INCOME]:false, [ASSIST]:false},
       programs_allowed_for:{[INCOME]:false, [ASSIST]:false},
       income_required_default:true,
       income_required_for:{[INCOME]:true, [ASSIST]:true}},
  NJ: {source_choice_required:true,
       sources:[{value:INCOME, label:'Qualifying income', is_assistance:false},
                {value:ASSIST, label:'Assistance programs', is_assistance:true}],
       default_sources:[],
       programs_rule:'required_with_self_attestation_assistance_programs',
       programs:[{value:'self_attestation_comfort_partners',
                  label:'Comfort Partners'},
                 {value:'self_attestation_snap', label:'SNAP'}],
       programs_required_for:{[INCOME]:false, [ASSIST]:true},
       programs_allowed_for:{[INCOME]:false, [ASSIST]:true},
       income_required_default:false,
       income_required_for:{[INCOME]:true, [ASSIST]:false}},
  MD: {source_choice_required:true,
       sources:[{value:INCOME, label:'Qualifying income', is_assistance:false},
                {value:ASSIST, label:'Assistance programs', is_assistance:true}],
       default_sources:[], programs_rule:'none', programs:[],
       programs_required_for:{[INCOME]:false, [ASSIST]:false},
       programs_allowed_for:{[INCOME]:false, [ASSIST]:false},
       income_required_default:false,
       income_required_for:{[INCOME]:true, [ASSIST]:false}},
};

/* A reference response, shaped exactly as the route returns it. `bound` is
   the county the Perch enrollment is already tied to - null for the common
   unrestricted case, which is what BGE 21201 returns. */
function reference(state, opts){
  opts = opts || {};
  const statewide = state === 'NY';
  return {
    state: state,
    sends_status: statewide,
    income_basis: statewide ? 'statewide_table' : 'per_county',
    counties_source: statewide ? 'ny_counties' : 'perch',
    county: opts.bound || null,
    county_locked: !!opts.bound,
    version_label: statewide ? '2026-SMI' : null,
    table_caption: statewide ? 'Statewide income limits' : null,
    thresholds: statewide
      ? [{occupancy:1, income_level_cents:5000000},
         {occupancy:3, income_level_cents:7000000}]
      : [],
    counties: opts.bound ? [opts.bound]
                         : (opts.counties || COUNTIES[state]),
    already_generated: false, already_accepted: false,
    submitted: opts.submitted || null,
    qualification: QUAL[state],
  };
}

function mk(id){
  return {id, innerHTML:'', textContent:'', value:'', disabled:false,
    checked:false, style:{}, dataset:{}, className:'', _listeners:{},
    options:[],
    classList:{_s:new Set(), add(c){this._s.add(c);}, remove(c){this._s.delete(c);},
      contains(c){return this._s.has(c);},
      toggle(c, on){ on ? this._s.add(c) : this._s.delete(c); }},
    setAttribute(){}, getAttribute:()=>null, appendChild(){}, insertBefore(){},
    removeChild(){}, firstChild:null, focus(){}, click(){},
    addEventListener(ev, fn){ (this._listeners[ev] = this._listeners[ev] || []).push(fn); },
    removeEventListener(){}, querySelector:()=>null, querySelectorAll:()=>[],
    scrollIntoView(){}, offsetWidth:0};
}

/* ONE BROWSER SESSION, many enrollments.
 *
 * The DOM nodes persist across enrollments exactly as they do in the real SPA
 * - that is the whole point: the leak lives in nodes that outlive the
 * enrollment that last wrote to them. A fresh env() is a fresh page load. */
function session(){
  const cache = new Map(); const calls = [];
  const known = id => IDS.has(id) || id.startsWith('wf-') || id.startsWith('prog-');
  const saOpts = [
    Object.assign(mk('opt-below'), {getAttribute(){ return 'below'; }}),
    Object.assign(mk('opt-above'), {getAttribute(){ return 'above'; }})];
  let ref = null;
  const doc = {
    getElementById: id => (known(id)
      ? (cache.has(id) || cache.set(id, mk(id)), cache.get(id)) : null),
    createElement: mk,
    querySelectorAll: sel => (sel === '.sa-opt' ? saOpts : []),
    querySelector: () => null, addEventListener(){}, removeEventListener(){},
    body: Object.assign(mk('b'), {style:{}}), activeElement: null};
  const sb = {console, document: doc,
    sessionStorage:{getItem:()=>'t', setItem(){}, removeItem(){}},
    localStorage:{getItem:()=>'t'}, setTimeout:()=>0, clearTimeout(){},
    setInterval:()=>0, clearInterval(){}, alert(){}, scrollTo(){},
    confirm:()=>true, FormData:function(){this.append=()=>{}},
    navigator:{userAgent:'h'}, location:{href:''}, requestAnimationFrame:()=>0,
    pdfjsLib:{GlobalWorkerOptions:{}}, Tesseract:{},
    URL:{createObjectURL:()=>'b'}, open:()=>({}),
    fetch(u, o){
      const s = String(u); let b = null;
      try{ b = o && o.body ? JSON.parse(o.body) : null; }catch(e){}
      calls.push({url:s, method:(o && o.method) || 'GET', body:b});
      if(s.includes('/lmi/self-attestation/reference'))
        return Promise.resolve({ok:true, status:200,
          json: () => Promise.resolve(ref)});
      if(s.includes('county-income-limits'))
        return Promise.resolve({ok:true, status:200, json: () =>
          Promise.resolve({income_limits:
            [{house_occupancy:1, household_income:50000.0},
             {house_occupancy:3, household_income:70000.0}]})});
      if(s.includes('/programs'))
        return Promise.resolve({ok:true, status:200, json: () =>
          Promise.resolve({capacity_checked:true, available_programs:[],
            county_required:false, awaiting_county:false, county_options:[]})});
      return Promise.resolve({ok:true, status:200,
        json: () => Promise.resolve({})});
    }};
  sb.window = sb;
  const ctx = vm.createContext(sb);
  vm.runInContext(src, ctx);

  const tick = () => new Promise(r => setImmediate(r));
  return {
    ctx, cache, calls,
    run: js => vm.runInContext(js, ctx),
    el: id => cache.get(id) || mk(id),
    /* Start a NEW enrollment in the same session, the way the SPA does:
       resetWizardState(), then the Eligibility step loads its reference. */
    async open(state, opts){
      vm.runInContext('resetWizardState();', ctx);
      ref = reference(state, opts);
      vm.runInContext("currentDraft={enrollment_id:" +
                      (1 + calls.length) + ",enrollment_code:'ENR'};", ctx);
      vm.runInContext('prepareSelfAttestation();', ctx);
      for(let i = 0; i < 10; i++) await tick();
    },
    /* Re-render the SAME enrollment without a reset - navigating back and
       forth within one enrollment. */
    rerender(){ vm.runInContext('renderSelfAttestation();', ctx); },
    /* Choose a county the way the rep does: set the control, fire its
       handler, and let the per-county income-limit fetch settle. */
    async pickCounty(name){
      const el = cache.get('sa-county');
      if(el) el.value = name;
      vm.runInContext('onSelfAttestationCounty();', ctx);
      for(let i = 0; i < 10; i++) await tick();
    },
  };
}

const county = s => s.el('sa-county');
// esc() escapes the apostrophe, and Perch publishes counties that have one
// ("Prince George's county", "St. Mary's County"), so option values are
// unescaped the way a browser would when reading them back.
const unesc = v => v.replace(/&#39;/g, "'").replace(/&amp;/g, '&')
                    .replace(/&quot;/g, '"').replace(/&lt;/g, '<')
                    .replace(/&gt;/g, '>');
const optionValues = s => [...county(s).innerHTML.matchAll(/value="([^"]*)"/g)]
                            .map(m => unesc(m[1]));
const helpText = s => (s.el('sa-county-help').style.display === 'none'
                       ? '' : s.el('sa-county-help').textContent || '');

console.log('='.repeat(72));
console.log('THE COUNTY ON THE ELIGIBILITY STEP');
console.log('='.repeat(72));

(async () => {
  let s, vals;

  // ══════════════════════════════════════════════════════════════════════
  console.log('\n--- 1. MD / BGE / 21201: unrestricted capacity, no county yet ---');
  // ══════════════════════════════════════════════════════════════════════
  s = session();
  await s.open('MD');
  check('a county selector is rendered on Eligibility',
        optionValues(s).length === COUNTIES.MD.length + 1);
  check('  ...populated with THIS state\'s counties, from the server',
        COUNTIES.MD.every(c => optionValues(s).indexOf(c) !== -1));
  check('  ...and no other state\'s',
        optionValues(s).indexOf('Essex County') === -1);
  check('  ...with nothing preselected, because none was collected',
        county(s).value === '');
  check('IT IS ENABLED - the rep can actually answer it',
        county(s).disabled === false);
  check('  ...and is told why it is being asked',
        /income limit depends on the county/i.test(helpText(s)));
  check('  ...with no claim that the enrollment was submitted for one',
        !/was submitted for/i.test(helpText(s)));

  s.run('selectQualificationSource("' + ASSIST + '");');
  s.run('selfAttestation.occupancy=3;');
  await s.pickCounty('Baltimore City');
  check('the chosen county is taken into the form state',
        s.run('selfAttestation.county') === 'Baltimore City');
  check('MD assistance route: ready once county and route are set',
        s.el('sa-submit').disabled === false);
  check('  ...and the help line steps back once answered',
        helpText(s) === '');

  // ══════════════════════════════════════════════════════════════════════
  console.log('\n--- 2. THE REPORTED SCREEN: NJ bound, then a fresh MD ---');
  // ══════════════════════════════════════════════════════════════════════
  s = session();
  await s.open('NJ', {bound: 'Essex County'});
  check('the NJ enrollment is bound to its county, and says so',
        county(s).value === 'Essex County' && county(s).disabled === true
        && /submitted for Essex County/.test(helpText(s)));
  check('  ...offering that county and nothing else',
        optionValues(s).join('|') === 'Essex County');

  await s.open('MD');                       // a new enrollment, same session
  check('the next enrollment\'s selector is NOT disabled - THE DEFECT',
        county(s).disabled === false);
  check('  ...and the Essex County help text is GONE',
        !/Essex/.test(helpText(s)));
  check('  ...and no New Jersey county is in the list',
        COUNTIES.NJ.filter(c => COUNTIES.MD.indexOf(c) === -1)
          .every(c => optionValues(s).indexOf(c) === -1));
  check('  ...the list is Maryland\'s',
        COUNTIES.MD.every(c => optionValues(s).indexOf(c) !== -1));
  check('  ...nothing is preselected',
        county(s).value === '');
  check('  ...and no county survives in the form state',
        s.run('selfAttestation.county') === '');

  // The reverse order, too: unbound first, then bound.
  s = session();
  await s.open('MD');
  await s.open('NJ', {bound: 'Mercer County'});
  check('an unbound enrollment followed by a bound one locks correctly',
        county(s).disabled === true && county(s).value === 'Mercer County');
  check('  ...and offers only the bound county',
        optionValues(s).join('|') === 'Mercer County');
  check('  ...with no Maryland county left in the list',
        optionValues(s).indexOf('Baltimore City') === -1);

  // ══════════════════════════════════════════════════════════════════════
  console.log('\n--- 3. CONSECUTIVE enrollments across every market ---');
  // ══════════════════════════════════════════════════════════════════════
  s = session();
  for(const state of ['NY', 'VA', 'MN', 'NJ', 'MD', 'NY', 'MD', 'VA']){
    await s.open(state);
    vals = optionValues(s).filter(v => v !== '');
    check(`${state}: the list is exactly ${state}'s counties`,
          vals.length === COUNTIES[state].length
          && vals.every(v => COUNTIES[state].indexOf(v) !== -1));
    check(`  ${state}: the selector is enabled and empty`,
          county(s).disabled === false && county(s).value === '');
    check(`  ${state}: no help text claims a submitted county`,
          !/was submitted for/i.test(helpText(s)));
  }

  // And a bound enrollment between two unbound ones, in three states.
  s = session();
  await s.open('VA');
  await s.open('MN', {bound: 'Hennepin County'});
  await s.open('NJ');
  vals = optionValues(s).filter(v => v !== '');
  check('a bound enrollment between two unbound ones leaves nothing behind',
        county(s).disabled === false && county(s).value === ''
        && vals.length === COUNTIES.NJ.length);
  check('  ...no Minnesota county remains',
        optionValues(s).indexOf('Hennepin County') === -1);
  check('  ...and no Minnesota help text',
        !/Hennepin/.test(helpText(s)));

  // ══════════════════════════════════════════════════════════════════════
  console.log('\n--- 4. RESUME: a county already submitted is preserved ---');
  // ══════════════════════════════════════════════════════════════════════
  s = session();
  await s.open('MD', {submitted: {occupancy: 4, county: 'Howard County',
                                  status: null,
                                  lmi_source_selection: [ASSIST],
                                  lmi_programs: []}});
  check('the submitted county is restored into the selector',
        county(s).value === 'Howard County');
  check('  ...and into the form state',
        s.run('selfAttestation.county') === 'Howard County');
  check('  ...the selector stays ENABLED, so it can be corrected',
        county(s).disabled === false);
  check('  ...the full list is still offered',
        optionValues(s).filter(v => v !== '').length === COUNTIES.MD.length);
  check('  ...the household size comes back too',
        s.el('sa-occupancy').value === '4');
  check('  ...and the route the rep chose',
        s.run('selectedQualificationSource()') === ASSIST);
  check('  ...and no help line nags for what is already answered',
        helpText(s) === '');

  // Resumed AND bound: bound wins, and is read-only.
  s = session();
  await s.open('NJ', {bound: 'Camden County',
                      submitted: {occupancy: 2, county: 'Camden County',
                                  status: null,
                                  lmi_source_selection: [INCOME],
                                  lmi_programs: []}});
  check('a bound resumed enrollment shows its bound county, read-only',
        county(s).value === 'Camden County' && county(s).disabled === true);

  // A submitted county the market no longer offers must NOT be forced in.
  s = session();
  await s.open('MD', {submitted: {occupancy: 3, county: 'Essex County',
                                  status: null, lmi_source_selection: [],
                                  lmi_programs: []}});
  check('a county this market does not offer is not preselected',
        county(s).value === '');
  check('  ...is dropped from the form state rather than left to be sent',
        s.run('selfAttestation.county') === '');
  check('  ...the selector stays enabled so the rep can set a real one',
        county(s).disabled === false);
  check('  ...and the rep is asked for one',
        /income limit depends on the county/i.test(helpText(s)));

  // ══════════════════════════════════════════════════════════════════════
  console.log('\n--- 5. RE-RENDER within one enrollment is stable ---');
  // ══════════════════════════════════════════════════════════════════════
  s = session();
  await s.open('NJ');
  await s.pickCounty('Union County');
  s.rerender();
  check('a chosen county survives a re-render',
        county(s).value === 'Union County');
  check('  ...the selector stays enabled', county(s).disabled === false);
  s.rerender(); s.rerender();
  check('  ...and repeated re-renders do not duplicate the options',
        optionValues(s).filter(v => v !== '').length === COUNTIES.NJ.length);
  check('  ...nor lose the answer', county(s).value === 'Union County');

  s = session();
  await s.open('MD', {bound: 'Talbot County'});
  s.rerender(); s.rerender();
  check('a bound county survives re-renders without duplicating',
        county(s).value === 'Talbot County'
        && optionValues(s).join('|') === 'Talbot County'
        && county(s).disabled === true);

  // ══════════════════════════════════════════════════════════════════════
  console.log('\n--- 6. THE INVARIANT: never a disabled, empty selector ---');
  // ══════════════════════════════════════════════════════════════════════
  // Swept over every ordering of bound/unbound across every market, because
  // this is the one state the rep can do nothing about.
  s = session();
  let swept = 0, bad = [];
  for(const a of ['NY', 'VA', 'MN', 'NJ', 'MD']){
    for(const b of ['NY', 'VA', 'MN', 'NJ', 'MD']){
      for(const bound of [null, COUNTIES[a][0]]){
        await s.open(a, bound ? {bound} : {});
        await s.open(b);
        swept++;
        const el = county(s);
        if(el.disabled && !el.value) bad.push(`${a}${bound ? '(bound)' : ''}->${b}`);
        if(el.value && COUNTIES[b].indexOf(el.value) === -1)
          bad.push(`${a}->${b} kept ${el.value}`);
      }
    }
  }
  check(`no disabled-and-empty selector in ${swept} orderings`,
        bad.length === 0);
  if(bad.length) console.log('      ' + bad.slice(0, 6).join(', '));

  // A market that returns NO county list at all: still never disabled.
  s = session();
  await s.open('MD', {counties: []});
  check('an unavailable county list leaves the selector enabled',
        county(s).disabled === false);
  check('  ...offers no invented county',
        optionValues(s).filter(v => v !== '').length === 0);
  check('  ...and says the list is unavailable',
        /county list is unavailable/i.test(s.el('sa-error').textContent));
  check('  ...without claiming a submitted county', helpText(s) === '');

  // ══════════════════════════════════════════════════════════════════════
  console.log('\n--- 7. BOTH ROUTES WORK, in both NJ and MD ---');
  // ══════════════════════════════════════════════════════════════════════
  for(const state of ['NJ', 'MD']){
    // Assistance route.
    s = session();
    await s.open(state);
    s.run('selfAttestation.occupancy=3;');
    await s.pickCounty(COUNTIES[state][2]);
    s.run('selectQualificationSource("' + ASSIST + '");');
    if(state === 'NJ'){
      s.run('toggleQualificationProgram("self_attestation_comfort_partners", true);');
    }
    check(`${state} assistance: ready with county + route` +
          (state === 'NJ' ? ' + program' : ''),
          s.el('sa-submit').disabled === false);
    let p = JSON.parse(s.run('JSON.stringify(buildSelfAttestationPayload())'));
    check(`  ${state} assistance: the county is in the payload`,
          p.county === COUNTIES[state][2]);
    check(`  ${state} assistance: and the route`,
          JSON.stringify(p.lmi_source_selection) === JSON.stringify([ASSIST]));
    check(`  ${state} assistance: no income verdict`,
          !('qualifies' in p) && !('status' in p));

    // Income route.
    s = session();
    await s.open(state);
    s.run('selfAttestation.occupancy=3;');
    await s.pickCounty(COUNTIES[state][1]);
    s.run('selectQualificationSource("' + INCOME + '");');
    check(`${state} income: held until the income question is answered`,
          s.el('sa-submit').disabled === true);
    s.run('selectSelfAttestationChoice("below");');
    check(`  ${state} income: ready once answered`,
          s.el('sa-submit').disabled === false);
    p = JSON.parse(s.run('JSON.stringify(buildSelfAttestationPayload())'));
    check(`  ${state} income: county, route and qualifies all sent`,
          p.county === COUNTIES[state][1] && p.qualifies === true
          && JSON.stringify(p.lmi_source_selection) === JSON.stringify([INCOME]));
    check(`  ${state} income: and no programs`, !('lmi_programs' in p));
  }

  // ══════════════════════════════════════════════════════════════════════
  console.log('\n--- 8. NY, VA and MN are unchanged ---');
  // ══════════════════════════════════════════════════════════════════════
  for(const state of ['NY', 'VA', 'MN']){
    s = session();
    await s.open(state);
    s.run('selfAttestation.occupancy=3;');
    check(`${state}: the county selector is enabled and populated`,
          county(s).disabled === false
          && optionValues(s).filter(v => v !== '').length
             === COUNTIES[state].length);
    await s.pickCounty(COUNTIES[state][0]);
    check(`  ${state}: no route chooser`,
          s.el('sa-route-wrap').style.display === 'none');
    check(`  ${state}: the income question is asked`,
          s.run('incomeAnswerNeeded()') === true
          && s.el('sa-choice').style.display === '');
    check(`  ${state}: held until it is answered`,
          s.el('sa-submit').disabled === true);
    s.run('selectSelfAttestationChoice("below");');
    check(`  ${state}: ready once answered`,
          s.el('sa-submit').disabled === false);
    const p = JSON.parse(s.run('JSON.stringify(buildSelfAttestationPayload())'));
    check(`  ${state}: the county is sent`, p.county === COUNTIES[state][0]);
    check(`  ${state}: the income verdict travels as ` +
          (state === 'NY' ? 'status' : 'qualifies'),
          state === 'NY' ? p.status === 'accepted' : p.qualifies === true);
  }

  // A bound NY enrollment is still read-only, as it always was.
  s = session();
  await s.open('NY', {bound: 'Albany'});
  check('NY bound to a county is still read-only',
        county(s).disabled === true && county(s).value === 'Albany'
        && /submitted for Albany/.test(helpText(s)));

  // ══════════════════════════════════════════════════════════════════════
  console.log('\n--- 9. nothing here names a market ---');
  // ══════════════════════════════════════════════════════════════════════
  const fn = src.slice(src.indexOf('function renderSelfAttestationCounty'),
                       src.indexOf('function renderSelfAttestation(){'));
  check('renderSelfAttestationCounty() exists', fn.length > 0);
  const code = fn.replace(/\/\*[\s\S]*?\*\//g, '').replace(/\/\/[^\n]*/g, '');
  check('  ...and names no state',
        !/\b(?:NJ|MD|MN|VA|NY|New Jersey|Maryland|Minnesota|Virginia)\b/.test(code));
  check('  ...no utility and no county',
        !/pse-?g|bge|baltimore|xcel|dominion|Essex|Howard|Albany/i.test(code));
  check('  ...and reads only what the server published',
        /county_locked/.test(code) && /ref\.counties/.test(code)
        && /ref\.county/.test(code));

  console.log('\n--- 10. the markup exists ---');
  for(const id of ['sa-county', 'sa-county-help', 'sa-occupancy', 'sa-submit',
                   'sa-error']){
    check('index.html declares #' + id, IDS.has(id));
  }

  const failed = R.filter(r => !r.ok);
  console.log('\n' + '='.repeat(72));
  console.log(`${R.length - failed.length}/${R.length} checks passed`);
  if(failed.length){
    failed.forEach(f => console.log('  FAIL ' + f.l));
    process.exit(1);
  }
})().catch(e => { console.error(e); process.exit(1); });
