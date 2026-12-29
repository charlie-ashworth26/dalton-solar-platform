/*
 * REVIEW & FINISH SUMMARY — resolveProgramView() picks the SELECTED PRODUCT.
 *
 * THE BUG THIS COVERS: resolveProgramView() fed Review & Finish and the
 * completion summary. When the backend sent no figure it fell back to the
 * FIRST offered program whose type was 'LMI' or 'RESIDENTIAL' - so LMI_IRA read
 * the LMI program's rate and Mass Market the Residential one - it never read
 * the rep's chosen rate, and its label was hardcoded to "Residential LMI" /
 * "Residential" whatever the program.
 *
 * The real functions are lifted out of app.js and run in a vm context with the
 * module state they read (currentEnrollmentDetail, selectedProgram,
 * availablePrograms, selectedSavingsPercent) set per case.
 */
const fs=require('fs'),path=require('path'),vm=require('vm');
const ROOT=path.join(__dirname,'..');
const src=fs.readFileSync(path.join(ROOT,'static','js','app.js'),'utf8');
const R=[]; const check=(l,c)=>{R.push({l,ok:!!c});console.log(`  [${c?'PASS':'FAIL'}] ${l}`);};

function lift(re, name){
  const m=src.match(re);
  if(!m){ console.log(`  [FAIL] could not find ${name} in app.js`); process.exit(1); }
  return m[0];
}
const code=[
  lift(/const LMI_CUSTOMER_TYPES = [^\n]*\n/,'LMI_CUSTOMER_TYPES'),
  lift(/function isLmiCustomerType\([\s\S]*?\n\}/,'isLmiCustomerType'),
  lift(/function programLabel\([\s\S]*?\n\}/,'programLabel'),
  lift(/const PROGRAM_LABEL_FALLBACK = \{[\s\S]*?\n\};/,'PROGRAM_LABEL_FALLBACK'),
  lift(/function resolveProgramView\(\)\{[\s\S]*?\n\}/,'resolveProgramView'),
  lift(/function formatSavings\([\s\S]*?\n\}/,'formatSavings'),
].join('\n');

function view(st){
  const ctx=vm.createContext({});
  vm.runInContext(
    'var currentEnrollmentDetail=null, selectedProgram=null, availablePrograms=[], selectedSavingsPercent=null;\n'
    + code + '\nthis.__rv = resolveProgramView; this.__fmt = formatSavings; this.__set = function(s){'
    + 'currentEnrollmentDetail=s.detail||null; selectedProgram=s.selected||null;'
    + 'availablePrograms=s.programs||[]; selectedSavingsPercent=(s.rate===undefined?null:s.rate);};', ctx);
  ctx.__set(st); const v=ctx.__rv(); v.fmt=ctx.__fmt; return v;
}

// Programs exactly as /programs returns them (adapter.available_programs).
const P=(ct,label,rates)=>({customer_type:ct,label:label,savings_percents:rates,
  savings_percent: rates.length===1?rates[0]:null});
const NG = [P('Residential','Residential',[10]), P('MassMarket','Residential (Mass Market)',[7]),
            P('LMI','Residential LMI',[10]), P('LMI_IRA','Residential LMI (IRA)',[20,25])];
const JCPL = [P('Residential','Residential',[10]), P('MassMarket','Residential (Mass Market)',[21,31.11]),
              P('LMI','Residential LMI',[20])];
const pick=(list,ct)=>list.filter(p=>p.customer_type===ct)[0];

console.log('\n== LIVE, before the detail refresh lands (backend figure absent) ==');
let v=view({programs:NG, selected:pick(NG,'LMI_IRA'), rate:25});
check(`NY LMI_IRA @25 -> 25 (got ${v.percent})`, v.percent===25);
check('  ...NOT the LMI program\'s 10 (the reported bug)', v.percent!==10);
check(`  ...label is the program's own: "${v.label}"`, v.label==='Residential LMI (IRA)');
v=view({programs:NG, selected:pick(NG,'LMI_IRA'), rate:20});
check(`NY LMI_IRA @20, same program -> 20 (got ${v.percent})`, v.percent===20);
v=view({programs:NG, selected:pick(NG,'LMI_IRA'), rate:null});
check('NY LMI_IRA, rate not chosen yet -> NO figure (not 10, not 20)', v.percent===null);
v=view({programs:NG, selected:pick(NG,'LMI')});
check(`NY LMI single rate -> 10 (got ${v.percent})`, v.percent===10);
v=view({programs:NG, selected:pick(NG,'MassMarket')});
check(`NY Mass Market -> 7, not Residential's 10 (got ${v.percent})`, v.percent===7);
check(`  ...label "${v.label}"`, v.label==='Residential (Mass Market)');
v=view({programs:JCPL, selected:pick(JCPL,'MassMarket'), rate:31.11});
check(`NJ JCP&L Mass Market @31.11 -> 31.11 (got ${v.percent})`, v.percent===31.11);
v=view({programs:JCPL, selected:pick(JCPL,'MassMarket'), rate:21});
check(`NJ JCP&L Mass Market @21 -> 21 (got ${v.percent})`, v.percent===21);
v=view({programs:JCPL, selected:pick(JCPL,'MassMarket'), rate:99});
check('a rate the program does not offer is never shown', v.percent===null);

console.log('\n== RESUMED / REOPENED (backend figure present, live lists empty) ==');
v=view({detail:{selected_customer_type:'LMI_IRA',
                program_savings:{percent:25, basis:'lmi', customer_type:'LMI_IRA'}}});
check(`persisted LMI_IRA 25 -> 25 (got ${v.percent})`, v.percent===25);
check(`  ...label without the live list "${v.label}"`, v.label==='Residential LMI (IRA)');
v=view({detail:{selected_customer_type:'MassMarket',
                program_savings:{percent:31.11, basis:'residential_commercial', customer_type:'MassMarket'}}});
check(`persisted Mass Market 31.11 -> 31.11 (got ${v.percent})`, v.percent===31.11);
check(`  ...label "${v.label}"`, v.label==='Residential (Mass Market)');
v=view({detail:{selected_customer_type:'LMI', program_savings:null}});
check('persisted LMI, backend could not determine -> NO figure', v.percent===null);
check(`  ...label "${v.label}"`, v.label==='Residential LMI');
v=view({detail:{selected_customer_type:'Residential', program_savings:{percent:10, basis:'residential_commercial', customer_type:'Residential'}}});
check(`persisted Residential 10 -> 10, label "${v.label}"`, v.percent===10 && v.label==='Residential');

console.log('\n== backend figure for ANOTHER program is refused ==');
v=view({detail:{selected_customer_type:'LMI_IRA',
                program_savings:{percent:10, basis:'lmi', customer_type:'LMI'}}});
check('figure tagged LMI is not shown on an LMI_IRA enrollment', v.percent===null);
v=view({detail:{selected_customer_type:'LMI_IRA',
                program_savings:{percent:10, basis:'lmi', customer_type:'LMI'}},
        programs:NG, rate:25});
check('  ...the selected product\'s chosen rate is used instead (25)', v.percent===25);
v=view({detail:{selected_customer_type:'LMI',
                program_savings:{percent:20, basis:'lmi'}}});
check('pre-fix payload without customer_type still accepted by family', v.percent===20);

console.log('\n== persisted selection beats a stale live one ==');
v=view({detail:{selected_customer_type:'LMI_IRA', program_savings:null},
        selected:pick(NG,'LMI'), programs:NG, rate:20});
check(`type is the persisted LMI_IRA, rate 20 from ITS rates (got ${v.type}, ${v.percent})`,
      v.type==='LMI_IRA' && v.percent===20);

console.log('\n== nothing selected ==');
v=view({programs:NG});
check('no program -> no label, no figure', v.label===null && v.percent===null);

console.log('\n== ONE payload, every surface says the same number ==');
// Review: '<strong>' + String(view.percent) + '%'; completion: view.percent +
// '% savings'; agreement card / reopened dashboard card / portal:
// formatSavings(program_savings). All from the same detail object.
for (const pct of [25, 31.11, 20.01, 7.5, 10]){
  const detail={selected_customer_type:'MassMarket',
                program_savings:{percent:pct, basis:'residential_commercial', customer_type:'MassMarket'}};
  const v=view({detail});
  const review=String(v.percent)+'%', complete=v.percent+'% savings', card=v.fmt(detail.program_savings);
  check(`${pct}: review "${review}", completion "${complete}", card "${card}"`,
        card===complete && review+' savings'===card);
}
check('absent figure -> every surface omits it',
      view({detail:{selected_customer_type:'LMI', program_savings:null}}).percent===null
      && view({}).fmt(null)===null);

console.log('\n== no carry-over between customers ==');
// Enrollment A chose 25 for LMI_IRA. resetWizardState() (asserted below to
// clear the rate) runs before B opens; B has the same products, no choice yet.
const A=view({programs:NG, selected:pick(NG,'LMI_IRA'), rate:25});
const B=view({programs:NG, selected:pick(NG,'LMI_IRA'), rate:null});
check(`A shows 25; B after the reset shows nothing (got ${A.percent} / ${B.percent})`,
      A.percent===25 && B.percent===null);
const reset=src.match(/function resetWizardState\(\)\{[\s\S]*?\n\}/)[0];
check('resetWizardState clears the chosen rate AND the selection-required flag',
      /selectedSavingsPercent = null;/.test(reset) && /savingsSelectionRequired = false;/.test(reset));
const load=src.match(/async function loadProgramOptions\(\)\{[\s\S]*?\n\}/)[0];
check('resuming re-hydrates the rate from THIS enrollment\'s server record',
      /selectedSavingsPercent = \(typeof body\.selected_savings_percent === 'number'\)/.test(load));

console.log('\n== SOURCE ==');
const body=src.match(/function resolveProgramView\(\)\{[\s\S]*?\n\}/)[0];
check("the generic 'LMI' / 'RESIDENTIAL' family match is gone",
      !/\(isLmi \? 'LMI' : 'RESIDENTIAL'\)/.test(body));
check('no literal percentage in the resolver', !/percent\s*=\s*\d/.test(body));
check('resetWizardState clears the chosen rate',
      /function resetWizardState\(\)\{[\s\S]*?selectedSavingsPercent = null;/.test(src));

const bad=R.filter(r=>!r.ok);
console.log(`\n${R.length-bad.length}/${R.length} passed`);
process.exit(bad.length?1:0);
