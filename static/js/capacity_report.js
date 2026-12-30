/* ═══════════════════════════ Capacity Report (admin) ═══════════════════════════
   A simple view of open capacity: pick a state, open a utility, see its
   capacity buckets (customer type, savings, remaining kW, county restriction).

   A separate file, loaded after app.js. It reuses app.js's apiFetch, esc and
   timestamp helpers and the existing components, and app.js calls it through
   three guarded hooks (route, showView, syncAdminNav).

   PRESENTATION ONLY. Data comes from /api/admin/capacity-report (admin only,
   404 when the feature flag is off). Hiding the nav entry is convenience, not
   the security boundary. The backend's estimate and assumption fields are
   deliberately not shown here. */

var capacityReportEnabled = null;       // null unknown, true on, false off
var _crProbe = {userId: null, inFlight: false};
var _cr = {data: null, state: 'NY', open: {}, polling: null};

var CR_STATES = [['NY', 'New York'], ['VA', 'Virginia'], ['MN', 'Minnesota'],
                 ['MD', 'Maryland'], ['NJ', 'New Jersey']];

/* Show the nav entry for admins when the feature answers. One probe per user. */
function capacityReportSyncNav(isAdmin){
  var nav = document.getElementById('nav-capacity-report');
  if(nav) nav.style.display = (isAdmin && capacityReportEnabled === true) ? '' : 'none';
  if(!isAdmin){ return; }
  var uid = (typeof currentUser !== 'undefined' && currentUser) ? currentUser.id : null;
  if(_crProbe.userId === uid || _crProbe.inFlight) return;
  _crProbe.inFlight = true;
  apiFetch('/api/admin/capacity-report/status').then(function(){
    capacityReportEnabled = true;
  }).catch(function(){
    capacityReportEnabled = false;
  }).then(function(){
    _crProbe.inFlight = false;
    _crProbe.userId = uid;
    var n = document.getElementById('nav-capacity-report');
    var admin = !!(typeof currentUser !== 'undefined' && currentUser && currentUser.role === 'admin');
    if(n) n.style.display = (admin && capacityReportEnabled === true) ? '' : 'none';
  });
}

/* ─────────────────────────────── formatting ─────────────────────────────── */
function crKw(v){
  if(v === null || v === undefined || isNaN(v)) return '—';
  return Number(v).toLocaleString(undefined, {maximumFractionDigits: 2}) + ' kW';
}
function crSavings(list){
  var vals = (list || []).filter(function(x){ return typeof x === 'number'; });
  if(!vals.length) return '—';
  return vals.map(function(v){
    return Number(v).toLocaleString(undefined, {maximumFractionDigits: 2}) + '%';
  }).join(', ');
}
function crWhen(ts){
  if(!ts) return '—';
  return (typeof formatTimestamp === 'function') ? formatTimestamp(ts) : String(ts);
}
var CR_STATUS = {
  open:             ['status-complete',       'Capacity available'],
  no_capacity:      ['status-neutral',        'No capacity'],
  stale:            ['status-action-needed',  'Not updated'],
  unconfirmed:      ['status-action-needed',  'Not confirmed'],
  unavailable:      ['status-attention',      'Unavailable'],
  needs_sample_zip: ['status-attention',      'Unavailable'],
};
function crPill(status){
  var s = CR_STATUS[status] || ['status-neutral', status];
  return '<span class="status-pill ' + s[0] + '">' + esc(s[1]) + '</span>';
}

/* ─────────────────────────────── load / refresh ─────────────────────────── */
async function loadCapacityReport(){
  var host = document.getElementById('cr-root');
  var err = document.getElementById('cr-error');
  if(!host) return;
  if(err) err.style.display = 'none';
  if(!_cr.data) host.innerHTML = (typeof ceeLoading === 'function')
    ? ceeLoading('Loading capacity') : '<p class="helper">Loading…</p>';
  try{
    _cr.data = await apiFetch('/api/admin/capacity-report');
  }catch(e){
    if(e && (e.status === 403 || e.status === 404)){
      host.innerHTML = crClosedState(e.status);
      crSetHeadActions(false);
      return;
    }
    host.innerHTML = '';
    if(err){ err.textContent = e.message || 'The capacity report could not be loaded.'; err.style.display = ''; }
    return;
  }
  crSetHeadActions(true);
  renderCapacityReport();
  if(_cr.data.running_refresh) crPoll(_cr.data.running_refresh.id);
}

function crSetHeadActions(show){
  var btn = document.getElementById('cr-refresh');
  if(btn) btn.style.display = show ? '' : 'none';
}

function crClosedState(status){
  var title = status === 404 ? 'Capacity Report is not enabled' : 'Admin only';
  var body = status === 404
    ? 'This report is switched off for this installation.'
    : 'The Capacity Report is available to administrators.';
  return '<div class="state-block"><p class="cr-empty-title">' + esc(title) + '</p>' +
         '<p class="helper">' + esc(body) + '</p>' +
         '<button class="btn btn-secondary btn-sm" onclick="showView(\'dashboard\')">Back to Dashboard</button></div>';
}

async function startCapacityRefresh(){
  var btn = document.getElementById('cr-refresh');
  var err = document.getElementById('cr-error');
  if(err) err.style.display = 'none';
  if(btn){ btn.disabled = true; btn.textContent = 'Starting…'; }
  try{
    var r = await apiFetch('/api/admin/capacity-report/refresh', {method: 'POST'});
    crPoll(r.sweep_id);
  }catch(e){
    if(e && e.status === 409 && e.body && e.body.sweep_id){ crPoll(e.body.sweep_id); return; }
    if(btn){ btn.disabled = false; btn.textContent = 'Refresh Capacity'; }
    if(err){ err.textContent = e.message; err.style.display = ''; }
  }
}

function crPoll(sweepId){
  var btn = document.getElementById('cr-refresh');
  if(btn){ btn.disabled = true; btn.textContent = 'Refreshing…'; }
  if(_cr.polling) clearTimeout(_cr.polling);
  var tick = async function(){
    var st;
    try{
      st = await apiFetch('/api/admin/capacity-report/refresh/' + sweepId);
    }catch(e){
      _cr.polling = setTimeout(tick, 4000);
      return;
    }
    if(st.status === 'running'){
      _cr.polling = setTimeout(tick, 2000);
      return;
    }
    _cr.polling = null;
    if(btn){ btn.disabled = false; btn.textContent = 'Refresh Capacity'; }
    await loadCapacityReport();
  };
  _cr.polling = setTimeout(tick, 1200);
}

/* ─────────────────────────────── render ─────────────────────────────────── */
function renderCapacityReport(){
  var host = document.getElementById('cr-root');
  var d = _cr.data;
  if(!host || !d) return;
  var meta = document.getElementById('cr-meta');
  if(meta){
    var last = d.last_refresh;
    meta.textContent = last ? 'Last updated ' + crWhen(last.finished_at) : 'Not refreshed yet';
  }
  var tabs = CR_STATES.map(function(s){
    var on = _cr.state === s[0];
    return '<button type="button" class="ss-seg-btn' + (on ? ' is-on' : '') + '" role="tab" aria-selected="' + on +
           '" onclick="crSetState(\'' + s[0] + '\')">' + esc(s[1]) + '</button>';
  }).join('');
  var body;
  if(!d.has_data){
    body = '<div class="ss-empty"><p class="ss-empty-title">No capacity data yet</p>' +
           '<p class="ss-empty-body">Click Refresh Capacity to load current capacity from Perch.</p></div>';
  } else {
    var utils = (d.utilities || []).filter(function(u){ return u.state === _cr.state; });
    body = utils.length
      ? '<div class="cr-utils">' + utils.map(crUtility).join('') + '</div>'
      : '<p class="helper">No utilities for this state.</p>';
  }
  host.innerHTML = crRefreshNotice(d) +
    '<div class="ss-seg cr-tabs" role="tablist" aria-label="State">' + tabs + '</div>' + body;
}

/* One line, only when the last refresh did not fully succeed. */
function crRefreshNotice(d){
  var last = d.last_refresh;
  if(!last || last.status === 'complete') return '';
  return '<div class="alert alert-warn">The last refresh did not complete. ' +
         'Utilities marked “Not updated” show their most recent figures.</div>';
}

function crOpenBuckets(u){
  return (u.buckets || []).filter(function(b){ return b.open; }).sort(function(x, y){
    if(x.area !== y.area) return x.area === 'utility_wide' ? -1 : 1;
    return (y.available_kw || 0) - (x.available_kw || 0);
  });
}

function crUtility(u){
  var open = !!_cr.open[u.utility_slug];
  var buckets = crOpenBuckets(u);
  var summary = !u.answer_sweep_id ? 'No reading yet'
    : (buckets.length ? buckets.length + (buckets.length === 1 ? ' capacity bucket' : ' capacity buckets')
                      : 'No open capacity');
  return '<article class="cr-util' + (open ? ' is-open' : '') + '">' +
    '<button type="button" class="cr-util-head" aria-expanded="' + open + '" onclick="crToggle(\'' + esc(u.utility_slug) + '\')">' +
      '<span class="cr-util-name">' + esc(u.utility_name) + '</span>' +
      '<span class="cr-util-right"><span class="cr-util-count">' + esc(summary) + '</span>' + crPill(u.status) +
        '<svg class="cr-chev" viewBox="0 0 24 24" aria-hidden="true"><polyline points="6 9 12 15 18 9" fill="none" stroke="currentColor" stroke-width="2"/></svg></span>' +
    '</button>' +
    (open ? crBuckets(u, buckets) : '') +
  '</article>';
}

function crBuckets(u, buckets){
  var note = '';
  if((u.status === 'stale' || u.status === 'unconfirmed') && u.answer_as_of){
    note = '<p class="cr-note">Latest refresh could not be confirmed. Showing figures from ' + esc(crWhen(u.answer_as_of)) + '.</p>';
  } else if(!u.answer_sweep_id){
    note = '<p class="cr-note">Perch has not returned a confirmed reading for this utility yet.</p>';
  }
  if(!buckets.length){
    return '<div class="cr-util-body">' + note +
      (u.answer_sweep_id ? '<p class="helper">No open capacity reported.</p>' : '') + '</div>';
  }
  var rows = buckets.map(function(b){
    var counties = b.area === 'counties'
      ? esc(b.counties.join(', '))
      : '<span class="cr-muted">None</span>';
    return '<tr>' +
      '<td data-label="Customer type"><strong>' + esc(b.type_label) + '</strong></td>' +
      '<td class="cr-num" data-label="Savings">' + esc(crSavings(b.savings_percents)) + '</td>' +
      '<td class="cr-num" data-label="Remaining">' + esc(crKw(b.available_kw)) + '</td>' +
      '<td class="cell-wrap" data-label="County restriction">' + counties + '</td></tr>';
  }).join('');
  return '<div class="cr-util-body">' + note +
    '<div class="table-wrap"><table class="data-table cr-table"><thead><tr>' +
    '<th>Customer type</th><th class="cr-num">Savings</th><th class="cr-num">Remaining</th><th>County restriction</th>' +
    '</tr></thead><tbody>' + rows + '</tbody></table></div></div>';
}

/* ─────────────────────────────── interactions ───────────────────────────── */
function crSetState(state){ _cr.state = state; renderCapacityReport(); }
function crToggle(slug){ _cr.open[slug] = !_cr.open[slug]; renderCapacityReport(); }
