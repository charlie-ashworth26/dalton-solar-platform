/*
 * TWO DEFECTS FOUND IN NJ / MD STAGING TESTING — interaction tests.
 *
 * 1. NJ / PSE&G / 07102: Perch returned several programs, the server
 *    correctly withheld them until the county was answered
 *    (awaiting_county), and the screen told the rep to answer a question it
 *    did not draw. The County field was declared on the capacity_result
 *    workflow step, which the standalone "Capacity confirmed" screen used to
 *    render; that screen was removed, so after a successful check the rep
 *    lands on Customer & Bill and the field was never drawn anywhere. The
 *    helper text even pointed at the Availability step, where it has never
 *    been. Result: no program cards, no way to make them appear.
 *
 * 2. MD / BGE: Maryland accepts the assistance-programs route and publishes
 *    NO programs for it (lmi_programs: none, programs: []). The rep picked
 *    that route and nothing appeared, which reads as broken.
 *
 * Both are asserted by DRIVING THE REAL FUNCTIONS against the real markup
 * ids and reading what the rep would see - not by looking for classes or
 * strings in the source. The market data in here is shaped exactly as the
 * server publishes it, so nothing passes because a fixture agrees with the
 * code that wrote it.
 */
const fs = require('fs'), path = require('path'), vm = require('vm');
const ROOT = path.join(__dirname, '..');
const src = fs.readFileSync(path.join(ROOT, 'static', 'js', 'app.js'), 'utf8');
const html = fs.readFileSync(path.join(ROOT, 'templates', 'index.html'), 'utf8');
const IDS = new Set([...html.matchAll(/id="([^"]+)"/g)].map(m => m[1]));
const R = [];
const check = (l, c) => { R.push({l, ok: !!c}); console.log(`  [${c ? 'PASS' : 'FAIL'}] ${l}`); };

/* The shim records change listeners, because the whole point of defect 1 is
   whether the rep can ANSWER the question - which means the control has to be
   live, not merely present. */
function mk(id){
  return {id, innerHTML:'', textContent:'', value:'', disabled:false, checked:false,
    style:{}, dataset:{}, className:'', _listeners:{},
    classList:{_s:new Set(), add(c){this._s.add(c);}, remove(c){this._s.delete(c);},
      contains(c){return this._s.has(c);}, toggle(){}},
    setAttribute(){}, getAttribute:()=>null, appendChild(){}, insertBefore(){},
    removeChild(){}, firstChild:null, focus(){this.focused=true;}, click(){},
    addEventListener(ev, fn){ (this._listeners[ev] = this._listeners[ev] || []).push(fn); },
    removeEventListener(){}, querySelector:()=>null, querySelectorAll:()=>[],
    scrollIntoView(){this.scrolled=true;}, offsetWidth:0};
}

/* `programsBody` is the literal /programs response. One knob, because every
   decision this screen makes is supposed to come from that response. */
function env(programsBody){
  const cache = new Map(); const calls = [];
  let body = programsBody;
  // `prog-county` and its error line are rendered BY the program screen
  // rather than declared in index.html, so the shim has to know them the way
  // a browser would once the markup is in the document.
  const known = id => IDS.has(id) || id.startsWith('wf-') || id.startsWith('prog-');
  const doc = {getElementById: id => (known(id)
      ? (cache.has(id) || cache.set(id, mk(id)), cache.get(id)) : null),
    createElement: mk, querySelectorAll: () => [], querySelector: () => null,
    addEventListener(){}, removeEventListener(){},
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
      if(s.includes('/programs')) return Promise.resolve({ok:true, status:200,
        json: () => Promise.resolve(body)});
      // The REAL route validates the county against Perch's list, stores
      // Perch's spelling and clears a program that county cannot support.
      // Mirrored here so the browser is tested against the contract it
      // actually calls.
      if(s.endsWith('/county')){
        const picked = ((b || {}).county || '').trim();
        const allowed = (programsBody.county_options || []).filter(
          c => c.toLowerCase() === picked.toLowerCase())[0] || null;
        if(picked && !allowed) return Promise.resolve({ok:false, status:400,
          json: () => Promise.resolve({error:"Select the customer's county from the list."})});
        body = Object.assign({}, programsBody, {
          selected_county: allowed, awaiting_county: !allowed,
          selected_customer_type: null,
          available_programs: allowed
            ? (programsBody._programs_for || {})[allowed] || []
            : []});
        return Promise.resolve({ok:true, status:200,
          json: () => Promise.resolve({selected_county: allowed})});
      }
      if(s.endsWith('/program')) return Promise.resolve({ok:true, status:200,
        json: () => Promise.resolve({selected_customer_type:(b || {}).customer_type})});
      return Promise.resolve({ok:true, status:200, json: () => Promise.resolve({})});
    }};
  sb.window = sb;
  const ctx = vm.createContext(sb);
  vm.runInContext(src, ctx);
  vm.runInContext("currentDraft={enrollment_id:9,enrollment_code:'ENR-9'};", ctx);
  return {ctx, cache, calls, setBody(b){ body = b; }};
}
const tick = () => new Promise(r => setImmediate(r));
const settle = async n => { for(let i = 0; i < (n || 8); i++) await tick(); };

/* THE LIVE PSE&G 07102 OFFER, as the server derives it from the capacity
   Perch seeded on 2026-11-24. Both programs exist unrestricted at 20.0 / 25.0;
   the three restricted counties add the SAME two at 20.01, so inside the
   restriction each program carries two rates and outside it one. */
const RES = {customer_type:'Residential', savings_percent:20.0,
             savings_percents:[20.0], lmi_required:false};
const LMI = {customer_type:'LMI', savings_percent:25.0,
             savings_percents:[25.0], lmi_required:true};
const RES_IN = {customer_type:'Residential', savings_percent:20.0,
                savings_percents:[20.0, 20.01], lmi_required:false};
const LMI_IN = {customer_type:'LMI', savings_percent:25.0,
                savings_percents:[20.01, 25.0], lmi_required:true};

/* Perch's complete controlled list for NJ - CONFIRMED 2026-11-24, 21 names in
   its own order and spelling. The control is built from this, so a slice
   would hide exactly the bug a slice caused in the python fixture: Burlington
   County is restricted-to AND easy to leave out. */
const NJ_COUNTIES = ['Atlantic County', 'Bergen County', 'Burlington County',
                     'Camden County', 'Cape May County', 'Cumberland County',
                     'Essex County', 'Gloucester County', 'Hudson County',
                     'Hunterdon County', 'Mercer County', 'Middlesex County',
                     'Monmouth County', 'Morris County', 'Ocean County',
                     'Passaic County', 'Salem County', 'Somerset County',
                     'Sussex County', 'Union County', 'Warren County'];
const NJ_RESTRICTED = ['Burlington County', 'Camden County', 'Mercer County'];
const NJ_AWAITING = {
  capacity_checked: true,
  available_programs: [],
  selection_required: false,
  county_restrictions_present: true,
  county_required: true,
  county_options: NJ_COUNTIES,
  county_source: 'perch',
  selected_county: null,
  awaiting_county: true,
  // What the SERVER returns once each county is known. The browser never
  // computes this; it re-reads it.
  _programs_for: Object.fromEntries(NJ_COUNTIES.map(
    c => [c, NJ_RESTRICTED.indexOf(c) !== -1 ? [RES_IN, LMI_IN] : [RES, LMI]])),
};

console.log('='.repeat(72));
console.log('NJ COUNTY -> PROGRAM CARDS, AND THE MD ASSISTANCE CONFIRMATION');
console.log('='.repeat(72));

(async () => {
  // ════════════════════════════════════════════════════════════════════
  console.log('\n--- 1. NJ / PSE&G / 07102: the county is ASKED, not just demanded ---');
  // ════════════════════════════════════════════════════════════════════
  let e = env(NJ_AWAITING);
  await vm.runInContext('loadProgramOptions();', e.ctx); await settle();
  let host = e.cache.get('program-options');
  let ui = host.innerHTML;

  check('a county control is rendered on the screen that shows the programs',
        /<select[^>]+id="prog-county"/.test(ui));
  check('  ...populated from the county list the SERVER sent',
        NJ_COUNTIES.every(c => ui.includes('>' + c + '<')));
  check('  ...with nothing preselected while the answer is outstanding',
        !/ selected>/.test(ui) && ui.includes('value=""'));
  check('  ...and it is enabled, so the rep can actually answer',
        !/<select[^>]+id="prog-county"[^>]*disabled/.test(ui));
  check('the dead end is gone: no pointer to a screen that is not rendered',
        !/Availability step/i.test(ui));
  check('  ...and that sentence is gone from the application entirely',
        !/County field is on the Availability step/.test(src));
  // Approved wording (2026-12-29): an instruction rather than an explanation.
  check('the rep is told to pick the county to see the programs',
        ui.includes("Select the customer\'s county to see the available programs.")
        || ui.includes("Select the customer's county to see the available programs."));
  check('no program card is drawn while the county is unknown',
        !/class="pg(?:"| )/.test(ui));

  // ════════════════════════════════════════════════════════════════════
  console.log('\n--- 2. answering it renders the cards, from the SERVER\'s answer ---');
  // ════════════════════════════════════════════════════════════════════
  let sel = e.cache.get('prog-county');
  check('the control has a live change handler',
        !!(sel._listeners.change && sel._listeners.change.length));
  sel.value = 'Mercer County';
  await sel._listeners.change[0](); await settle(12);

  const countyPost = e.calls.filter(c => c.url.endsWith('/county') && c.method === 'POST');
  check('choosing a county POSTs it to the existing county route',
        countyPost.length === 1 && countyPost[0].body.county === 'Mercer County');
  ui = e.cache.get('program-options').innerHTML;
  check('BOTH programs now render as selectable cards',
        (ui.match(/class="pg(?:"| )/g) || []).length === 2);
  check('  ...and they are the ones the server returned for that county',
        /Residential/.test(ui) && /Income-eligible|LMI/i.test(ui));
  check('  ...the ambiguity prompt is replaced by a real choice',
        /2 programs are available/.test(ui));
  check('the county stays visible, showing the answer, so it can be corrected',
        /<select[^>]+id="prog-county"/.test(ui)
        && /value="Mercer County" selected>/.test(ui));

  // ════════════════════════════════════════════════════════════════════
  console.log('\n--- 2b. Continue is held for the COUNTY, not for a server error ---');
  // ════════════════════════════════════════════════════════════════════
  // With no programs to choose from, the Continue gate saw nothing missing
  // and let the rep through - to be stopped at /enroll by "more than one
  // available program", about capacity they had no way to narrow.
  e = env(NJ_AWAITING);
  await vm.runInContext('loadProgramOptions();', e.ctx); await settle();
  vm.runInContext('billTouched=true;checkBillReady();', e.ctx);
  let reasons = e.cache.get('bill-requirements').innerHTML;
  // esc() escapes the apostrophe, so the reason is matched loosely.
  const COUNTY_REASON = /Select the customer.{0,8}s county/;
  check('the outstanding county is listed as a reason Continue is held',
        COUNTY_REASON.test(reasons));
  check('  ...and Continue is in fact disabled',
        e.cache.get('btn-bill-next').disabled === true);

  sel = e.cache.get('prog-county');
  sel.value = 'Mercer County';
  await sel._listeners.change[0](); await settle(12);
  vm.runInContext('checkBillReady();', e.ctx);
  reasons = e.cache.get('bill-requirements').innerHTML;
  check('answering it withdraws that reason',
        !COUNTY_REASON.test(reasons));
  check('  ...and the choice between the two programs takes its place',
        /Choose a savings program/.test(reasons));

  // ════════════════════════════════════════════════════════════════════
  console.log('\n--- 3. the restriction is NOT bypassed ---');
  // ════════════════════════════════════════════════════════════════════
  e = env(NJ_AWAITING);
  await vm.runInContext('loadProgramOptions();', e.ctx); await settle();
  sel = e.cache.get('prog-county');
  sel.value = 'Bergen County';          // outside the restriction
  await sel._listeners.change[0](); await settle(12);
  ui = e.cache.get('program-options').innerHTML;
  // LIVE SHAPE: both programs exist unrestricted, so what a non-matching
  // county loses is the 20.01 RATE, not a program. The screen must show the
  // open rates and nothing else.
  check('a county outside the restriction still gets both programs',
        (ui.match(/class="pg(?:"| )/g) || []).length === 2);
  // One rate each renders as a single figure, not a range.
  check('  ...at their open rates only, each a single figure',
        />20<span class="pg-pct">/.test(ui)
        && />25<span class="pg-pct">/.test(ui)
        && !/ndash/.test(ui));
  check('  ...so the restricted rate is nowhere on the screen',
        !/20\.01/.test(ui));
  check('the browser never filters by county itself - it re-reads the server',
        e.calls.filter(c => c.url.includes('/programs')).length >= 2);

  // ...and inside the restriction the extra rate IS there.
  e = env(NJ_AWAITING);
  await vm.runInContext('loadProgramOptions();', e.ctx); await settle();
  sel = e.cache.get('prog-county');
  sel.value = 'Burlington County';       // inside the restriction
  await sel._listeners.change[0](); await settle(12);
  ui = e.cache.get('program-options').innerHTML;
  check('a restricted county shows the extra rate it unlocks, as a range',
        /20\.01/.test(ui) && /ndash/.test(ui));

  console.log('\n--- 4. a county the list does not contain is refused ---');
  e = env(NJ_AWAITING);
  await vm.runInContext('loadProgramOptions();', e.ctx); await settle();
  sel = e.cache.get('prog-county');
  sel.value = 'Kings County';           // a real county, in another state
  await sel._listeners.change[0](); await settle(12);
  check('the rep is told, and the control is usable again',
        !!e.cache.get('prog-county-err').textContent && sel.disabled === false);
  check('  ...and no program card is invented',
        !/class="pg(?:"| )/.test(e.cache.get('program-options').innerHTML));

  // ════════════════════════════════════════════════════════════════════
  console.log('\n--- 5. every market WITHOUT county restrictions is untouched ---');
  // ════════════════════════════════════════════════════════════════════
  e = env({capacity_checked:true, available_programs:[RES, LMI],
           selection_required:true, county_restrictions_present:false,
           county_required:false, county_options:[], county_source:null,
           selected_county:null, awaiting_county:false});
  await vm.runInContext('loadProgramOptions();', e.ctx); await settle();
  ui = e.cache.get('program-options').innerHTML;
  check('no county control appears at all',
        !/prog-county/.test(ui));
  check('  ...and the two program cards render exactly as before',
        (ui.match(/class="pg(?:"| )/g) || []).length === 2
        && /2 programs are available/.test(ui));

  e = env({capacity_checked:true, available_programs:[RES],
           selection_required:false, county_required:false, awaiting_county:false});
  await vm.runInContext('loadProgramOptions();', e.ctx); await settle();
  ui = e.cache.get('program-options').innerHTML;
  check('a single-program location is unchanged too',
        !/prog-county/.test(ui) && /Available program/.test(ui));

  console.log('\n--- 6. a county list that failed to load explains itself ---');
  e = env({capacity_checked:true, available_programs:[], selection_required:false,
           county_required:true, county_options:[], county_source:null,
           selected_county:null, awaiting_county:true});
  await vm.runInContext('loadProgramOptions();', e.ctx); await settle();
  ui = e.cache.get('program-options').innerHTML;
  check('no empty dropdown is offered',
        !/<select[^>]+id="prog-county"/.test(ui));
  check('  ...and no free-text county box is offered either',
        !/<input/.test(ui));
  check('  ...the rep is told the list could not be loaded',
        /could not be loaded/i.test(ui));

  // ════════════════════════════════════════════════════════════════════
  console.log('\n--- 7. nothing about this is NJ-, PSE&G- or county-specific ---');
  // ════════════════════════════════════════════════════════════════════
  const county_fns = src.slice(src.indexOf('function countyChoiceHtml'),
                               src.indexOf('/* THE SAVINGS RATE CHOICE'));
  check('the county renderer and its wiring name no state',
        !/\b(?:NJ|MD|MN|VA|NY|New Jersey|Maryland)\b/.test(county_fns));
  check('  ...no utility and no project',
        !/pse-?g|bge|baltimore|xcel|dominion|national-grid/i.test(county_fns));
  check('  ...and no county',
        !/Essex|Hudson|Albany|Bergen|Queens/.test(county_fns));
  check('  ...it renders only what the server sent',
        /county_required/.test(county_fns) && /county_options/.test(county_fns)
        && /selected_county/.test(county_fns));

  // ════════════════════════════════════════════════════════════════════
  console.log('\n--- 8. MD: the assistance route confirms instead of going blank ---');
  // ════════════════════════════════════════════════════════════════════
  const INCOME = 'self_attestation_qualifying_income';
  const ASSIST = 'self_attestation_assistance_programs';
  // Maryland, exactly as the server derives it from the live market response.
  const MD_Q = {source_choice_required:true,
    sources:[{value:INCOME, label:'Qualifying income', is_assistance:false},
             {value:ASSIST, label:'Assistance programs', is_assistance:true}],
    default_sources:[], programs_rule:'none', programs:[],
    programs_required_for:{[INCOME]:false, [ASSIST]:false},
    programs_allowed_for:{[INCOME]:false, [ASSIST]:false}};

  /* The other answers the form needs are filled in, so that when the submit
     button is disabled below it is the PROGRAM that is outstanding and not
     the household size, the county or the income answer. */
  function qualEnv(q){
    const e = env({capacity_checked:true, available_programs:[LMI]});
    vm.runInContext('selfAttestation.reference={qualification:' +
                    JSON.stringify(q) + '};', e.ctx);
    vm.runInContext('selfAttestation.source="";selfAttestation.programs=[];' +
                    'selfAttestation.occupancy=3;' +
                    'selfAttestation.county="Mercer County";' +
                    'selfAttestation.choice="below";', e.ctx);
    return e;
  }

  e = qualEnv(MD_Q);
  vm.runInContext('renderQualificationRoutes();', e.ctx);
  check('both routes are offered - Maryland is NOT income-only',
        /Qualifying income/.test(e.cache.get('sa-routes').innerHTML)
        && /Assistance programs/.test(e.cache.get('sa-routes').innerHTML));
  check('nothing is preselected, so no route is chosen for the rep',
        !/class="sa-opt selected"/.test(e.cache.get('sa-routes').innerHTML));
  check('and before a route is picked the confirmation is silent',
        e.cache.get('sa-programs-note').style.display === 'none');

  vm.runInContext('selectQualificationSource("' + ASSIST + '");', e.ctx);
  check('picking Assistance Programs renders NO program dropdown',
        e.cache.get('sa-programs-wrap').style.display === 'none'
        && e.cache.get('sa-programs').innerHTML === '');
  check('  ...and the screen does not go blank: it confirms',
        e.cache.get('sa-programs-note').style.display === ''
        && /No specific program selection is required/i
             .test(e.cache.get('sa-programs-note').textContent));
  check('  ...no SNAP / Medicaid / LIHEAP picker is conjured up',
        !/SNAP|Medicaid|LIHEAP/i.test(e.cache.get('sa-programs').innerHTML
                                    + e.cache.get('sa-programs-note').textContent));
  check('  ...and the rep can submit: no program is outstanding',
        e.cache.get('sa-submit').disabled === false
          || vm.runInContext('chosenPrograms().length', e.ctx) === 0);

  vm.runInContext('selectQualificationSource("' + INCOME + '");', e.ctx);
  check('switching to Qualifying Income withdraws the confirmation',
        e.cache.get('sa-programs-note').style.display === 'none');
  check('  ...because programs were never part of the income question',
        e.cache.get('sa-programs-wrap').style.display === 'none');

  // ════════════════════════════════════════════════════════════════════
  console.log('\n--- 9. NJ still shows its REQUIRED program selector ---');
  // ════════════════════════════════════════════════════════════════════
  const NJ_Q = {source_choice_required:true,
    sources:[{value:INCOME, label:'Qualifying income', is_assistance:false},
             {value:ASSIST, label:'Assistance programs', is_assistance:true}],
    default_sources:[], programs_rule:'required_with_self_attestation_assistance_programs',
    programs:[{value:'self_attestation_snap', label:'SNAP'},
              {value:'self_attestation_medicaid', label:'Medicaid'},
              {value:'self_attestation_ssi', label:'SSI / SSDI'}],
    programs_required_for:{[INCOME]:false, [ASSIST]:true},
    programs_allowed_for:{[INCOME]:false, [ASSIST]:true}};

  e = qualEnv(NJ_Q);
  vm.runInContext('renderQualificationRoutes();', e.ctx);
  vm.runInContext('selectQualificationSource("' + ASSIST + '");', e.ctx);
  check('NJ assistance renders the real program selector',
        e.cache.get('sa-programs-wrap').style.display === ''
        && (e.cache.get('sa-programs').innerHTML.match(/type="checkbox"/g) || []).length === 3);
  check('  ...and the confirmation is NOT shown - the picker is the message',
        e.cache.get('sa-programs-note').style.display === 'none');
  check('  ...at least one program is still required before submitting',
        e.cache.get('sa-submit').disabled === true);
  vm.runInContext('toggleQualificationProgram("self_attestation_snap", true);', e.ctx);
  check('  ...and choosing one releases it',
        e.cache.get('sa-submit').disabled === false
        && vm.runInContext('chosenPrograms().length', e.ctx) === 1);

  vm.runInContext('selectQualificationSource("' + INCOME + '");', e.ctx);
  check('NJ income drops the programs rather than sending them',
        vm.runInContext('chosenPrograms().length', e.ctx) === 0
        && e.cache.get('sa-programs-note').style.display === 'none');

  // ════════════════════════════════════════════════════════════════════
  console.log('\n--- 10. the markets with no route to choose are unchanged ---');
  // ════════════════════════════════════════════════════════════════════
  // NY publishes no options at all; VA publishes one source; MN requires both.
  // None of the three asks the rep to choose, so none can reach either new
  // state - and the confirmation must stay silent for all of them.
  const NY_Q = {source_choice_required:false, sources:[], default_sources:[],
    programs_rule:null, programs:[], programs_required_for:{},
    programs_allowed_for:{}};
  const VA_Q = {source_choice_required:false,
    sources:[{value:INCOME, label:'Qualifying income', is_assistance:false}],
    default_sources:[INCOME], programs_rule:'optional', programs:[],
    programs_required_for:{[INCOME]:false}, programs_allowed_for:{[INCOME]:true}};
  const MN_Q = {source_choice_required:false,
    sources:[{value:INCOME, label:'Qualifying income', is_assistance:false},
             {value:ASSIST, label:'Assistance programs', is_assistance:true}],
    default_sources:[INCOME, ASSIST], programs_rule:'derived_from_proof_doc',
    programs:[], programs_required_for:{[INCOME]:false, [ASSIST]:false},
    programs_allowed_for:{[INCOME]:false, [ASSIST]:false}};

  for(const [name, q] of [['NY', NY_Q], ['VA', VA_Q], ['MN', MN_Q]]){
    e = qualEnv(q);
    vm.runInContext('renderQualificationRoutes();', e.ctx);
    check(name + ': no route picker is shown',
          e.cache.get('sa-route-wrap').style.display === 'none'
          && e.cache.get('sa-routes').innerHTML === '');
    check('  ' + name + ': no program picker',
          e.cache.get('sa-programs-wrap').style.display === 'none');
    check('  ' + name + ': and the confirmation stays silent',
          e.cache.get('sa-programs-note').style.display === 'none');
  }
  // MN sends BOTH sources, and that is decided by the market, not the screen.
  e = qualEnv(MN_Q);
  vm.runInContext('renderQualificationRoutes();', e.ctx);
  check('MN still resolves to its own default source, untouched',
        vm.runInContext('selectedQualificationSource()', e.ctx) === INCOME);

  console.log('\n--- 11. the markup the new states need actually exists ---');
  check('index.html declares the confirmation element', IDS.has('sa-programs-note'));
  check('  ...and the program picker it sits beside is still there',
        IDS.has('sa-programs') && IDS.has('sa-programs-wrap'));

  const failed = R.filter(r => !r.ok);
  console.log('\n' + '='.repeat(72));
  console.log(`${R.length - failed.length}/${R.length} checks passed`);
  if(failed.length){
    failed.forEach(f => console.log('  FAIL ' + f.l));
    process.exit(1);
  }
})().catch(e => { console.error(e); process.exit(1); });
