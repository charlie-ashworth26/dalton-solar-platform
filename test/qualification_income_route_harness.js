/*
 * THE INCOME QUESTION BELONGS TO THE INCOME ROUTE - interaction tests.
 *
 * REPORTED (NJ / PSE&G staging): on the Eligibility screen, after choosing
 * Assistance Programs and ticking a program, the screen still showed the
 * household income threshold and the at-or-below / above controls, and
 * "Prepare self-attestation" stayed disabled with household size, county and
 * a program all supplied.
 *
 * CAUSE: the income threshold, the at-or-below answer, the readiness gate and
 * the payload's income verdict were all written when every market's
 * self-attestation WAS an income attestation, and none of them was ever
 * scoped to the qualification source. NJ and MD then published a route that
 * does not ask about income. On it the rep was shown a threshold they could
 * not satisfy, the gate waited forever for an answer nobody had been asked
 * for, and the payload would have carried `qualifies: false` - a household
 * declared NOT to qualify on the strength of an unasked question.
 *
 * Everything below DRIVES THE REAL FUNCTIONS against the real markup ids and
 * reads what the rep would see. The market data is shaped exactly as
 * _qualification_payload() derives it from Perch's self_attestation_options,
 * so nothing passes because a fixture agrees with the code that wrote it.
 */
const fs = require('fs'), path = require('path'), vm = require('vm');
const ROOT = path.join(__dirname, '..');
const src = fs.readFileSync(path.join(ROOT, 'static', 'js', 'app.js'), 'utf8');
const html = fs.readFileSync(path.join(ROOT, 'templates', 'index.html'), 'utf8');
const IDS = new Set([...html.matchAll(/id="([^"]+)"/g)].map(m => m[1]));
const R = [];
const check = (l, c) => { R.push({l, ok: !!c}); console.log(`  [${c ? 'PASS' : 'FAIL'}] ${l}`); };

function mk(id){
  return {id, innerHTML:'', textContent:'', value:'', disabled:false, checked:false,
    style:{}, dataset:{}, className:'', _listeners:{}, options:[],
    classList:{_s:new Set(), add(c){this._s.add(c);}, remove(c){this._s.delete(c);},
      contains(c){return this._s.has(c);}, toggle(c, on){ on ? this._s.add(c) : this._s.delete(c); }},
    setAttribute(){}, getAttribute:()=>null, appendChild(){}, insertBefore(){},
    removeChild(){}, firstChild:null, focus(){}, click(){},
    addEventListener(ev, fn){ (this._listeners[ev] = this._listeners[ev] || []).push(fn); },
    removeEventListener(){}, querySelector:()=>null, querySelectorAll:()=>[],
    scrollIntoView(){}, offsetWidth:0};
}

const INCOME = 'self_attestation_qualifying_income';
const ASSIST = 'self_attestation_assistance_programs';

/* The five markets' qualification payloads, exactly as the server derives
   them. income_required_default / income_required_for come from
   sa_rules.requires_income_answer(). */
const Q = {
  // New York publishes no source rules at all, so the default is TRUE: the
  // step has always been an income attestation there.
  NY: {source_choice_required:false, sources:[], default_sources:[],
       programs_rule:null, programs:[], programs_required_for:{},
       programs_allowed_for:{}, income_required_default:true,
       income_required_for:{}},
  VA: {source_choice_required:false,
       sources:[{value:INCOME, label:'Qualifying income', is_assistance:false}],
       default_sources:[INCOME], programs_rule:'optional', programs:[],
       programs_required_for:{[INCOME]:false}, programs_allowed_for:{[INCOME]:true},
       income_required_default:true, income_required_for:{[INCOME]:true}},
  // Minnesota requires BOTH sources. Income is one of them, so the income
  // question stays - the assistance half rides along, it does not displace it.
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
                 {value:'self_attestation_snap', label:'SNAP'},
                 {value:'self_attestation_ssi', label:'SSI / SSDI'}],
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

/* A reference response per market. sends_status is TRUE only for New York -
   the only market publishing a status array - which is what decides whether
   the income verdict travels as `status` or as `qualifies`. */
function reference(state){
  const statewide = state === 'NY';
  return {
    state: state,
    sends_status: statewide,
    income_basis: statewide ? 'statewide_table' : 'per_county',
    counties: ['Essex County', 'Mercer County'],
    county: null, county_locked: false,
    table_caption: statewide ? 'Statewide income limits' : null,
    thresholds: statewide
      ? [{occupancy:1, income_level_cents:5000000},
         {occupancy:3, income_level_cents:7000000}]
      : [],
    already_generated: false, already_accepted: false, submitted: null,
    qualification: Q[state],
  };
}

function env(state, opts){
  opts = opts || {};
  const cache = new Map(); const calls = [];
  const known = id => IDS.has(id) || id.startsWith('wf-') || id.startsWith('prog-');
  const nodes = [];                       // every .sa-opt the page would hold
  const doc = {
    getElementById: id => (known(id)
      ? (cache.has(id) || cache.set(id, mk(id)), cache.get(id)) : null),
    createElement: mk,
    querySelectorAll: sel => (sel === '.sa-opt' ? nodes : []),
    querySelector: () => null, addEventListener(){}, removeEventListener(){},
    body: Object.assign(mk('b'), {style:{}}), activeElement: null};
  const sb = {console, document: doc,
    sessionStorage:{getItem:()=>'t', setItem(){}, removeItem(){}},
    localStorage:{getItem:()=>'t'}, setTimeout:(f)=>0, clearTimeout(){},
    setInterval:()=>0, clearInterval(){}, alert(){}, scrollTo(){},
    confirm:()=>true, FormData:function(){this.append=()=>{}},
    navigator:{userAgent:'h'}, location:{href:''}, requestAnimationFrame:()=>0,
    pdfjsLib:{GlobalWorkerOptions:{}}, Tesseract:{},
    URL:{createObjectURL:()=>'b'}, open:()=>({}),
    fetch(u, o){
      const s = String(u); let b = null;
      try{ b = o && o.body ? JSON.parse(o.body) : null; }catch(e){}
      calls.push({url:s, method:(o && o.method) || 'GET', body:b});
      if(s.includes('county-income-limits')) return Promise.resolve({ok:true,
        status:200, json: () => Promise.resolve({income_limits:
          [{house_occupancy:1, household_income:50000.0},
           {house_occupancy:3, household_income:70000.0}]})});
      return Promise.resolve({ok:true, status:200, json: () => Promise.resolve({})});
    }};
  sb.window = sb;
  const ctx = vm.createContext(sb);
  vm.runInContext(src, ctx);
  // Two .sa-opt buttons, as the markup holds them.
  nodes.push(Object.assign(mk('opt-below'), {_choice:'below',
    getAttribute(){ return 'below'; }}));
  nodes.push(Object.assign(mk('opt-above'), {_choice:'above',
    getAttribute(){ return 'above'; }}));
  vm.runInContext("currentDraft={enrollment_id:9,enrollment_code:'ENR-9'};", ctx);
  vm.runInContext('selfAttestation.reference=' +
                  JSON.stringify(reference(state)) + ';', ctx);
  // The household answers every route needs, so a disabled button below is
  // about the ROUTE and not about a missing household size or county.
  vm.runInContext('selfAttestation.occupancy=3;' +
                  'selfAttestation.county="Mercer County";' +
                  'selfAttestation.source="";selfAttestation.programs=[];' +
                  'selfAttestation.choice=' +
                  (opts.choice ? JSON.stringify(opts.choice) : 'null') + ';' +
                  'selfAttestation.countyIncomeLimits=' +
                  '[{house_occupancy:1,household_income:50000},' +
                  ' {house_occupancy:3,household_income:70000}];', ctx);
  return {ctx, cache, calls, nodes,
          run: js => vm.runInContext(js, ctx),
          el: id => cache.get(id) || {style:{}, innerHTML:'', textContent:''}};
}

const shown = e => e.el('sa-threshold-wrap').style.display !== 'none'
               && e.el('sa-threshold-wrap').style.display !== undefined
               ? e.el('sa-threshold-wrap').style.display === ''
               : false;
const thresholdShown = e => e.el('sa-threshold-wrap').style.display === '';
const choiceShown = e => e.el('sa-choice').style.display === '';
const ready = e => e.el('sa-submit').disabled === false;

console.log('='.repeat(72));
console.log('THE INCOME QUESTION BELONGS TO THE INCOME ROUTE');
console.log('='.repeat(72));

let e;

// ══════════════════════════════════════════════════════════════════════
console.log('\n--- 1. NJ assistance: the reported screen ---');
// ══════════════════════════════════════════════════════════════════════
e = env('NJ');
e.run('renderQualificationRoutes(); renderIncomeAnswer();');
check('before a route is chosen, nothing about income is shown',
      !thresholdShown(e) && !choiceShown(e));
check('  ...and the button is not ready - no route yet', !ready(e));

e.run('selectQualificationSource("' + ASSIST + '");');
check('choosing Assistance Programs hides the income threshold',
      e.el('sa-threshold-wrap').style.display === 'none');
check('  ...and the at-or-below / above controls',
      e.el('sa-choice').style.display === 'none');
check('  ...while the program picker IS shown',
      e.el('sa-programs-wrap').style.display === ''
      && /type="checkbox"/.test(e.el('sa-programs').innerHTML));
check('  ...and Comfort Partners is among the programs offered',
      /Comfort Partners/.test(e.el('sa-programs').innerHTML));
check('the button is still held, because no program is ticked yet',
      !ready(e));

e.run('toggleQualificationProgram("self_attestation_comfort_partners", true);');
check('TICKING Comfort Partners makes it ready - THE REPORTED DEFECT',
      ready(e));
check('  ...with no income answer stored at all',
      e.run('selfAttestation.choice') === null);

let payload = e.run('JSON.stringify(buildSelfAttestationPayload())');
payload = JSON.parse(payload);
check('the payload carries the chosen route',
      JSON.stringify(payload.lmi_source_selection) === JSON.stringify([ASSIST]));
check('  ...and the chosen programs',
      JSON.stringify(payload.lmi_programs)
      === JSON.stringify(['self_attestation_comfort_partners']));
check('  ...and household size and county',
      payload.occupancy === 3 && payload.county === 'Mercer County');
check('  ...and NO qualifies key - the question was never asked',
      !('qualifies' in payload));
check('  ...and NO status key - NJ publishes no status field',
      !('status' in payload));

// ══════════════════════════════════════════════════════════════════════
console.log('\n--- 2. NJ income: the income question is back, in full ---');
// ══════════════════════════════════════════════════════════════════════
e = env('NJ');
e.run('renderQualificationRoutes(); renderIncomeAnswer();');
e.run('selectQualificationSource("' + INCOME + '");');
check('the at-or-below / above controls are shown', choiceShown(e));
check('  ...and the threshold figure for this household size',
      thresholdShown(e) && /70,000/.test(e.el('sa-threshold').textContent));
check('  ...and no program picker', e.el('sa-programs-wrap').style.display === 'none');
check('  ...and no assistance confirmation either',
      e.el('sa-programs-note').style.display === 'none');
check('the button is held until the income question is answered', !ready(e));

e.run('selectSelfAttestationChoice("below");');
check('answering it releases the button', ready(e));
payload = JSON.parse(e.run('JSON.stringify(buildSelfAttestationPayload())'));
check('the payload carries qualifies TRUE - NJ publishes no status field',
      payload.qualifies === true && !('status' in payload));
check('  ...the income route', JSON.stringify(payload.lmi_source_selection)
      === JSON.stringify([INCOME]));
check('  ...and NO lmi_programs on an income attestation',
      !('lmi_programs' in payload));

e.run('selectSelfAttestationChoice("above");');
payload = JSON.parse(e.run('JSON.stringify(buildSelfAttestationPayload())'));
check('an ABOVE answer travels as qualifies false, still answerable',
      payload.qualifies === false && ready(e));

// ══════════════════════════════════════════════════════════════════════
console.log('\n--- 3. SWITCHING ROUTE drops the stale income answer ---');
// ══════════════════════════════════════════════════════════════════════
e = env('NJ');
e.run('renderQualificationRoutes(); renderIncomeAnswer();');
e.run('selectQualificationSource("' + INCOME + '");');
e.run('selectSelfAttestationChoice("below");');
check('on the income route the answer is stored',
      e.run('selfAttestation.choice') === 'below');
e.run('selectQualificationSource("' + ASSIST + '");');
check('switching to Assistance Programs CLEARS it',
      e.run('selfAttestation.choice') === null);
check('  ...and un-highlights both buttons',
      e.nodes.every(n => !n.classList.contains('selected')));
e.run('toggleQualificationProgram("self_attestation_snap", true);');
payload = JSON.parse(e.run('JSON.stringify(buildSelfAttestationPayload())'));
check('  ...so no income verdict survives into the payload',
      !('qualifies' in payload) && !('status' in payload));

// ...and the reverse: programs must not survive into an income attestation.
e.run('selectQualificationSource("' + INCOME + '");');
check('switching back to income clears the programs',
      e.run('chosenPrograms().length') === 0);
e.run('selectSelfAttestationChoice("below");');
payload = JSON.parse(e.run('JSON.stringify(buildSelfAttestationPayload())'));
check('  ...so no programs survive into an income attestation',
      !('lmi_programs' in payload) && payload.qualifies === true);

// ══════════════════════════════════════════════════════════════════════
console.log('\n--- 4. MD assistance: no picker, no income, still ready ---');
// ══════════════════════════════════════════════════════════════════════
e = env('MD');
e.run('renderQualificationRoutes(); renderIncomeAnswer();');
e.run('selectQualificationSource("' + ASSIST + '");');
check('no income threshold', e.el('sa-threshold-wrap').style.display === 'none');
check('  ...no at-or-below controls', e.el('sa-choice').style.display === 'none');
check('  ...no program picker', e.el('sa-programs-wrap').style.display === 'none');
check('  ...but the confirmation text we added IS shown',
      e.el('sa-programs-note').style.display === ''
      && /No specific program selection is required/i
           .test(e.el('sa-programs-note').textContent));
check('the button is READY on household size, county and route alone',
      ready(e));
payload = JSON.parse(e.run('JSON.stringify(buildSelfAttestationPayload())'));
check('NEVER lmi_programs for Maryland', !('lmi_programs' in payload));
check('  ...and NEVER status', !('status' in payload));
check('  ...and no qualifies either', !('qualifies' in payload));
check('  ...the route is sent', JSON.stringify(payload.lmi_source_selection)
      === JSON.stringify([ASSIST]));

console.log('\n--- 4b. MD income: the income question applies there ---');
e = env('MD');
e.run('renderQualificationRoutes(); renderIncomeAnswer();');
e.run('selectQualificationSource("' + INCOME + '");');
check('the income controls are shown', choiceShown(e) && thresholdShown(e));
check('  ...and the confirmation is withdrawn',
      e.el('sa-programs-note').style.display === 'none');
check('  ...and the button waits for the answer', !ready(e));
e.run('selectSelfAttestationChoice("below");');
check('  ...then releases', ready(e));
payload = JSON.parse(e.run('JSON.stringify(buildSelfAttestationPayload())'));
check('  ...carrying qualifies, and still no status or programs',
      payload.qualifies === true && !('status' in payload)
      && !('lmi_programs' in payload));

// ══════════════════════════════════════════════════════════════════════
console.log('\n--- 5. NY: UNCHANGED. status, and the income question ---');
// ══════════════════════════════════════════════════════════════════════
e = env('NY');
e.run('renderSelfAttestation();');
check('no route chooser - NY publishes no source rules',
      e.el('sa-route-wrap').style.display === 'none');
check('the income controls are shown', choiceShown(e));
check('  ...with the statewide threshold for this household size',
      thresholdShown(e) && /70,000/.test(e.el('sa-threshold').textContent));
check('the button waits for the income answer', !ready(e));
e.run('selectSelfAttestationChoice("below");');
check('  ...and releases once answered', ready(e));
payload = JSON.parse(e.run('JSON.stringify(buildSelfAttestationPayload())'));
check('NY still sends STATUS accepted, exactly as before',
      payload.status === 'accepted' && !('qualifies' in payload));
e.run('selectSelfAttestationChoice("above");');
payload = JSON.parse(e.run('JSON.stringify(buildSelfAttestationPayload())'));
check('  ...and rejected for an above answer', payload.status === 'rejected');
check('  ...with no route and no programs ever attached',
      !('lmi_source_selection' in payload) && !('lmi_programs' in payload));

// ══════════════════════════════════════════════════════════════════════
console.log('\n--- 6. VA: UNCHANGED. one source, qualifies, no choice ---');
// ══════════════════════════════════════════════════════════════════════
e = env('VA');
e.run('renderSelfAttestation();');
check('no route chooser - one source means nothing to choose',
      e.el('sa-route-wrap').style.display === 'none');
check('the income controls are shown', choiceShown(e) && thresholdShown(e));
check('  ...from the per-county limits, not a statewide table',
      /70,000/.test(e.el('sa-threshold').textContent));
check('the button waits for the income answer', !ready(e));
e.run('selectSelfAttestationChoice("below");');
check('  ...and releases once answered', ready(e));
payload = JSON.parse(e.run('JSON.stringify(buildSelfAttestationPayload())'));
check('VA still sends qualifies and NO status',
      payload.qualifies === true && !('status' in payload));
check('  ...and no route key, because the market decided it',
      !('lmi_source_selection' in payload));

// ══════════════════════════════════════════════════════════════════════
console.log('\n--- 7. MN: UNCHANGED. BOTH sources, and income STILL asked ---');
// ══════════════════════════════════════════════════════════════════════
// This is the regression that matters most: Minnesota requires both source
// types, so the assistance source is in force there too - and must NOT be
// read as "an assistance route, so no income question".
e = env('MN');
e.run('renderSelfAttestation();');
check('no route chooser - MN requires both, so there is no choice',
      e.el('sa-route-wrap').style.display === 'none');
check('the income question IS asked, despite assistance being in force',
      choiceShown(e) && thresholdShown(e));
check('  ...and incomeAnswerNeeded() agrees',
      e.run('incomeAnswerNeeded()') === true);
check('the button waits for the income answer', !ready(e));
e.run('selectSelfAttestationChoice("below");');
check('  ...and releases once answered', ready(e));
payload = JSON.parse(e.run('JSON.stringify(buildSelfAttestationPayload())'));
check('MN sends qualifies, no status', payload.qualifies === true
      && !('status' in payload));
check('  ...no route key - the market requires both, the rep chose neither',
      !('lmi_source_selection' in payload));
check('  ...and no programs: MN derives them from the proof document',
      !('lmi_programs' in payload));
check('  ...and no program picker is rendered',
      e.el('sa-programs-wrap').style.display === 'none');
check('  ...nor the assistance confirmation',
      e.el('sa-programs-note').style.display === 'none');

// ══════════════════════════════════════════════════════════════════════
console.log('\n--- 8. the rule is the market\'s, not a state name\'s ---');
// ══════════════════════════════════════════════════════════════════════
const fn = src.slice(src.indexOf('function incomeAnswerNeeded'),
                     src.indexOf('function renderQualificationRoutes'));
check('incomeAnswerNeeded() exists', fn.length > 0);
check('  ...and names no state or market',
      !/\b(?:NJ|MD|MN|VA|NY|New Jersey|Maryland|Minnesota|Virginia)\b/
        .test(fn.replace(/\/\*[\s\S]*?\*\//g, '')));
check('  ...reading only what the server published',
      /income_required_default/.test(fn) && /income_required_for/.test(fn));
check('  ...and the source-type constants appear nowhere in it',
      !/self_attestation_(qualifying_income|assistance_programs)/.test(fn));

// A market whose payload omits the new keys entirely (an older server, or a
// response that failed to carry them) must FAIL CLOSED - keep asking.
e = env('NY');
e.run('selfAttestation.reference.qualification={source_choice_required:false,' +
      'sources:[],default_sources:[],programs:[],programs_required_for:{},' +
      'programs_allowed_for:{}};');
check('with the new keys absent the income question is still asked',
      e.run('incomeAnswerNeeded()') === true);

console.log('\n--- 9. the markup these states need exists ---');
for(const id of ['sa-threshold-wrap', 'sa-choice', 'sa-programs-wrap',
                 'sa-programs-note', 'sa-submit', 'sa-occupancy', 'sa-county']){
  check('index.html declares #' + id, IDS.has(id));
}

const failed = R.filter(r => !r.ok);
console.log('\n' + '='.repeat(72));
console.log(`${R.length - failed.length}/${R.length} checks passed`);
if(failed.length){
  failed.forEach(f => console.log('  FAIL ' + f.l));
  process.exit(1);
}
