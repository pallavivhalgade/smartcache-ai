import {BENCHMARK} from './benchmark.mjs';
import {COMMERCE_REPORT} from './commerce_report.mjs';
import {createPreview, summarize, summarizeSavings, summarizeUsage, providerUsage, responseLabel, responseStep, comparisonIsVerified, failureDetails, failureLabel, RequestError} from './preview.mjs';
import {workspaceProfile,createCompanyHistory} from './workspaces.mjs';

const $ = selector => document.querySelector(selector);
const state = {source:'preview', key:'', ready:false, mode:null, provider:null, semanticEnabled:null, publicConfig:null, busy:false, epoch:0,
  company:'northstar',histories:createCompanyHistory(),get records(){return this.histories.records(this.company);},selected:null,preview:createPreview()};
const names = {exact_hit:'Exact match', semantic_hit:'Semantic match', miss:'Fresh answer', bypass:'Not cached'};
const classes = {exact_hit:'exact', semantic_hit:'semantic', miss:'fresh', bypass:''};
const views = {
  overview:['Overview','Cache overview','Inspect cache outcomes, request latency and model usage for the selected workspace.'],
  playground:['Request playground','Request playground','Run a sample prompt and inspect the cache decision and provider response.'],
  activity:['Request logs','Request logs','Inspect request outcomes, timing and token usage from this session.'],
  analytics:['Analytics','Session analytics','Measured backend activity and separately labeled offline illustrations.'],
  evaluation:['Evaluation lab','Evaluation lab','Review retail regression outcomes and recorded MiniLM retrieval results.'],
  guide:['Architecture','Cache architecture','Exact lookup, guarded semantic reuse and provider fallback.'],
  isolation:['Tenant isolation','Two companies. Separate answers.','Compare Northstar Gear and Harbor Outfitters, then verify that their data stays separate.'],
};
function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}
function icon(name) {
  const node = document.createElementNS('http://www.w3.org/2000/svg','svg');
  const use = document.createElementNS('http://www.w3.org/2000/svg','use');
  node.setAttribute('aria-hidden','true'); use.setAttribute('href',`#${name}`); node.append(use); return node;
}
let toastTimer;
function toast(message) {
  clearTimeout(toastTimer); $('#toast').textContent = message; $('#toast').hidden = false;
  toastTimer = setTimeout(() => { $('#toast').hidden = true; }, 3500);
}
function setView(view) {
  if (!views[view]) return;
  document.querySelectorAll('.view').forEach(node => { node.hidden = node.id !== `view-${view}`; });
  document.querySelectorAll('.nav-item[data-view]').forEach(button => {
    const selected = button.dataset.view === view;
    button.classList.toggle('active',selected);
    if (selected) button.setAttribute('aria-current','page'); else button.removeAttribute('aria-current');
  });
  const [label,title,description] = views[view];
  $('#breadcrumb').textContent = label; $('#page-title').textContent = title; $('#page-description').textContent = description;
  $('#company-switcher').hidden=['guide','isolation','evaluation'].includes(view);
  $('.metrics').hidden=['guide','isolation','evaluation'].includes(view);
  $('.usage-explanation').hidden=$('.metrics').hidden;
}
function openSettings() { if (state.publicConfig?.enabled) return usePublic(); $('#connect-dialog').showModal(); }
$('#settings').addEventListener('click',openSettings);
$('#connect-top').addEventListener('click',() => {
  if (state.publicConfig?.enabled && state.source !== 'public') usePublic();
  setView('playground'); $('#question').focus();
});
$('#connection-button').addEventListener('click',() => state.publicConfig?.enabled ? setView('guide') : openSettings());
$('#close-dialog').addEventListener('click',() => $('#connect-dialog').close());
document.querySelectorAll('[data-view]').forEach(button => button.addEventListener('click',() => setView(button.dataset.view)));

async function request(path, key, options = {}) {
  let response;
  try {
    response = await fetch(path,{...options, headers:{...(key ? {Authorization:`Bearer ${key}`} : {}),'Content-Type':'application/json'}, cache:'no-store'});
  } catch { throw new RequestError('Could not reach the workspace. Check your connection and try again.',0); }
  let body;
  try { body = await response.json(); }
  catch { throw new RequestError('The workspace returned an unexpected response. Please try again later.',response.status); }
  if (!response.ok) {
    const friendly = {
      401:'The access key was not accepted. Ask your workspace owner for the correct SmartCache key.',
      403:'This request is not allowed for your workspace.',
      422:'Check your question. It must contain between 1 and 2,000 characters.',
      429:'The public allowance or request limit is reached. Cached answers may still be available; try later or use the offline preview.',
      502:'The answer provider could not return a usable answer. Please try again later.',
      503:'The workspace or answer provider is not ready. Contact your workspace owner, or use the offline preview.',
      504:'The request took too long. Please try again later.',
    };
    const details=failureDetails(response.status,response.headers);
    throw new RequestError(details.message || friendly[response.status] || 'The request could not be completed. Please try again later.',response.status,details);
  }
  return body;
}
function resetSession(all=false) {
  state.epoch += 1;
  if (all) state.histories.clearAll(); else state.histories.clear(state.company);
  state.preview.clear(); state.selected = null;
  $('#result').replaceChildren(emptyState()); $('#copy-answer').hidden = true;
  $('#answer-subtitle').textContent = 'Inspect the response and cache decision.';
  updatePath(null); renderStats(); renderActivity(); renderBreakdown();
}

function renderCompany() {
  const profile=workspaceProfile(state.company);
  $('#workspace-name').textContent=profile.name; $('#workspace-avatar').textContent=profile.initial;
  $('#company-support-description').textContent=workspaceProfile(state.company).name + ' · Fictional retail policies and grounded support';
  $('#company-topic').textContent='Returns, exchanges, shipping, refunds and order support';
  $('#generation-step-label').textContent='Fresh answer';
  $('#question').placeholder=profile.question;
  $('#company-switcher > div > p:last-child').textContent=`Showing ${profile.name}'s answers, history and metrics only. Both are public demo companies.`;
  document.querySelectorAll('.company-tabs button[data-company]').forEach(button => {
    button.setAttribute('aria-pressed',String(button.dataset.company === state.company));
    button.disabled=state.busy || (button.dataset.company === 'harbor' && !state.publicConfig?.company_samples_enabled);
  });
  const suggestions=$('#question-suggestions');
  if (suggestions.dataset.company !== state.company) {
    suggestions.dataset.company=state.company;
    suggestions.replaceChildren(element('p','SAMPLE REQUESTS'));
    profile.questions.forEach((question,index) => {
      const button=element('button'); button.type='button'; button.dataset.question=question;
      button.append(document.createTextNode(question),icon('arrow'));
      suggestions.append(button);
    });
  }
}

function switchCompany(company) {
  workspaceProfile(company);
  if (state.busy) { toast('Wait for the current question to finish.'); return; }
  if (company === 'harbor') {
    if (!state.publicConfig?.company_samples_enabled) { toast('Harbor public samples are not available on this server.'); return; }
    if (state.source !== 'public') usePublic();
  }
  state.company=company; state.epoch+=1; state.selected=null;
  $('#result').replaceChildren(emptyState()); $('#copy-answer').hidden=true; updatePath(null);
  if (state.records.length) renderAnswer(state.records[0]);
  else $('#answer-subtitle').textContent=`Answers for ${workspaceProfile(company).name}.`;
  $('#question').value=workspaceProfile(company).question; updateCharacters();
  refreshSession(); updateMode(); setView('playground');
}
document.querySelectorAll('.company-tabs button[data-company]').forEach(button => button.addEventListener('click',() => switchCompany(button.dataset.company)));

$('#check-isolation').addEventListener('click',async () => {
  const button = $('#check-isolation');
  const result = $('#isolation-result');
  button.disabled = true; result.setAttribute('aria-busy','true');
  result.replaceChildren(element('p','Checking the restricted database login and company boundary…'));
  try {
    const data = await request('/demo/isolation','');
    const labels = {restricted_database_login:'Restricted database account',forced_row_security:'Forced row security on all four protected tables',server_owned_tenant:'Company fixed and bound on the server',wrong_context_access_blocked:'Existing company row hidden under a different company context'};
    if (!data.checks || !Object.keys(labels).every(key => data.checks[key] === true)) throw new Error('The workspace protection checks did not pass.');
    result.replaceChildren(element('strong',data.workspace_name),element('p',data.verification));
    const list = element('ul',undefined,'isolation-checks');
    for (const label of Object.values(labels)) list.append(element('li',`Passed · ${label}`));
    result.append(list,element('p',data.scope,'muted'));
  } catch (error) {
    result.replaceChildren(element('strong','Protection could not be verified'),element('p',error.message));
  } finally {
    button.disabled = false; result.setAttribute('aria-busy','false');
  }
});

$('#compare-companies').addEventListener('click',async () => {
  const button=$('#compare-companies');
  const result=$('#comparison-result');
  button.disabled=true; result.setAttribute('aria-busy','true');
  result.replaceChildren(element('p',"Loading each company's own sample and checking database separation…"));
  for (const company of ['northstar','harbor']) {
    $(`#${company}-policy`).textContent="Checking this company's data…";
    $(`#${company}-cache`).textContent='Checking';
  }
  try {
    const data=await request('/demo/isolation/compare','',{method:'POST',body:JSON.stringify({})});
    if (!comparisonIsVerified(data)) throw new Error('The two-company separation checks did not pass.');
    for (const company of data.companies) {
      $(`#${company.company}-policy`).textContent=company.answer;
      $(`#${company.company}-cache`).textContent=company.cache_status === 'exact_hit' ? 'Own-company exact cache hit' : 'Approved sample loaded into own cache';
    }
    result.replaceChildren(element('strong','Verified: two companies, separate data. No mixed answers.'),
      element('p','Northstar received its 30-day policy. Harbor received its 14-day policy. Cross-company reads and company-context bypass attempts were blocked in both directions.'),
      element('p','Real PostgreSQL records · Separate restricted logins · No AI calls · Public fictional samples','muted'));
    button.textContent='Repeat to check separate caches';
  } catch (error) {
    for (const company of ['northstar','harbor']) {
      $(`#${company}-policy`).textContent='Company data could not be verified. Please try later.';
      $(`#${company}-cache`).textContent='Not verified';
    }
    result.replaceChildren(element('strong','Company separation could not be verified'),element('p',error.message));
  } finally {
    button.disabled=false; result.setAttribute('aria-busy','false');
  }
});
function updateMode() {
  renderCompany();
  const preview = state.source === 'preview';
  const publicDemo = state.source === 'public';
  const sample = publicDemo && state.company === 'harbor';
  const provider = state.provider === 'groq' ? 'Groq' : state.provider === 'openai' ? 'OpenAI' : state.mode === 'demo' ? 'Demo provider' : 'Configured provider';
  const label = preview ? 'Offline preview' : !state.ready ? 'Demo unavailable' : publicDemo ? `${state.company === 'harbor' ? 'Harbor' : 'Northstar'} · ${provider}` : state.mode === 'demo' ? 'Connected · Demo provider' : `Connected · ${provider}`;
  $('#mode-pill').replaceChildren(element('i'),document.createTextNode(label));
  $('#mode-pill').className = `mode-pill ${preview ? '' : state.ready ? 'live' : 'unavailable'}`;
  $('#profile-status').textContent = label;
  $('#connect-top').replaceChildren(document.createTextNode(publicDemo ? 'Run request' : state.publicConfig?.enabled ? 'Use live demo' : preview ? 'Try offline preview' : 'Run request'),icon('arrow'));
  $('#submit-label').textContent = preview ? 'Run example' : state.ready ? 'Send request' : 'Demo unavailable';
  $('#submit').disabled = state.busy || (!preview && !state.ready);
  $('#settings').hidden = Boolean(state.publicConfig?.enabled);
  $('.profile strong').textContent = state.publicConfig?.enabled ? 'Public access · No key needed' : 'Workspace access';
  document.body.dataset.publicDemo = String(publicDemo);
  $('[data-step="semantic"]').hidden = publicDemo && !state.semanticEnabled;
  document.querySelectorAll('.request-path b')[1].hidden = publicDemo && !state.semanticEnabled;
  $('#notice').classList.toggle('warning',!preview && !state.ready);
  $('#notice-text').replaceChildren();
  const strong = element('strong',preview ? "You're exploring the offline preview. " : !state.ready ? 'The public demo needs setup. ' : publicDemo ? 'Welcome to the public portfolio demo. ' : state.mode === 'demo' ? 'Connected to an offline demo provider. ' : 'Your workspace is connected. ');
  const detail = preview ? 'Try sample support questions. No AI or database requests are made.' : !state.ready ? 'Please use the offline preview while the owner finishes setup.' : publicDemo && state.mode === 'demo' ? 'No key required. Requests use the real backend and database with deterministic sample answers. No AI generation, provider tokens or AI savings are claimed.' : publicDemo ? `No key or signup needed. Ask about returns, exchanges, wrong deliveries, refunds, shipping and accounts. Stable policy answers use no AI. Fresh AI answers are limited to ${state.publicConfig.generation_limit_per_minute ?? 2} per minute and ${state.publicConfig.generation_limit_per_day} per day, shared across visitors. Valid cached answers do not use the fresh-AI allowance.` : state.mode === 'demo' ? 'Requests use the real backend and database with deterministic demo answers. No AI quality or savings claims.' : `${provider} answers your questions. ${state.semanticEnabled ? 'Exact and semantic caching are enabled.' : 'Exact caching is enabled; semantic lookup is off.'} Usage follows your provider account plan and limits.`;
  const hosting = publicDemo && state.publicConfig.hosting === 'cloud' ? 'Cloud hosted. No local server needs to stay running. ' : '';
  if (sample) strong.textContent='Harbor Outfitters public sample workspace. ';
  $('#notice-text').append(strong,document.createTextNode(hosting + (publicDemo && state.semanticEnabled ? 'Meaning reuse is limited to reviewed paraphrases and equivalent support intents. ' : '') + detail));
  $('#notice-action').textContent = preview ? state.publicConfig?.enabled ? 'Use live demo ↗' : 'About this demo ↗' : 'Use offline preview ↗';
  $('#request-route').textContent=preview ? 'Offline example' : sample ? 'POST /demo/company/ask' : publicDemo ? 'POST /demo/ask' : 'POST /ask';
  $('#overview-semantic').textContent=preview ? 'Illustrative preview only' : state.semanticEnabled ? (publicDemo ? 'Equivalent intent · reviewed MiniLM' : 'Enabled · reviewed gate') : 'Disabled in this environment';
  $('#overview-provider').textContent=preview ? 'Offline example · no API' : state.mode === 'demo' ? 'Demo provider · no API' : provider;
  $('#metric-hits-note').textContent = preview ? 'Illustrative exact + semantic examples' : publicDemo ? 'Answers returned from PostgreSQL cache' : state.semanticEnabled ? 'Exact + semantic responses' : 'Exact-match responses';
  $('#metric-latency-note').textContent = 'Cache / AI requests only';
  $('[data-step="generate"] i').textContent = publicDemo && !state.semanticEnabled ? '2' : '3';
}
function usePreview() {
  if (state.busy) { toast('Wait for the current question to finish.'); return; }
  state.source = 'preview'; state.key = ''; state.ready = false; state.mode = null; state.provider = null; state.semanticEnabled = null;
  state.company='northstar';
  $('#key').value = ''; $('#connection').textContent = 'Not connected'; $('#connection').classList.remove('error');
  resetSession(true); updateMode(); $('#connect-dialog').close(); toast('Offline preview is ready. This starts a fresh session.');
}
function usePublic(openPlayground=true) {
  if (state.busy || !state.publicConfig?.enabled) return;
  const config = state.publicConfig;
  state.source='public'; state.key=''; state.ready=config.configured;
  state.company='northstar';
  state.mode=config.mode; state.provider=config.provider; state.semanticEnabled=Boolean(config.semantic_enabled);
  $('#key').value=''; resetSession(true); updateMode(); if (openPlayground) setView('playground');
}
async function initializePublicDemo() {
  try {
    const config = await request('/demo/config','');
    if (config.enabled && config.configured) { state.publicConfig=config; usePublic(false); }
  } catch { /* Offline preview stays available when the service cannot be reached. */ }
}
$('#use-preview').addEventListener('click',usePreview);
$('#notice-action').addEventListener('click',() => state.source === 'preview' ? state.publicConfig?.enabled ? usePublic() : setView('guide') : usePreview());
$('#connect-form').addEventListener('submit',async event => {
  event.preventDefault();
  if (state.busy) { toast('Wait for the current question to finish.'); return; }
  const key = $('#key').value.trim();
  if (!key) { $('#connection').textContent = 'Enter the SmartCache access key provided by your workspace owner.'; $('#key').focus(); return; }
  $('#connect').disabled = true; $('#connection').classList.remove('error'); $('#connection').textContent = 'Checking workspace access…';
  try {
    const status = await request('/status',key);
    let ready = false;
    try { await request('/ready',key); ready = true; }
    catch (error) { if (![503,504].includes(error.status)) throw error; }
    state.key = key; state.source = 'connected'; state.ready = ready; state.mode = status.mode;
    state.company='northstar';
    state.provider = status.provider; state.semanticEnabled = status.semantic_enabled;
    $('#key').value = ''; resetSession(true); updateMode();
    $('#connection').textContent = ready ? 'Workspace connected. A new session is ready.' : 'Access confirmed, but the workspace is not ready. Ask your owner to complete the provider/database setup, or use the offline preview.';
    if (ready) { $('#connect-dialog').close(); toast('Workspace connected.'); }
  } catch (error) {
    $('#connection').textContent = error.message; $('#connection').classList.add('error');
  } finally { $('#connect').disabled = false; }
});

function emptyState() {
  const wrapper = element('div',undefined,'empty-state');
  const illustration = element('div',undefined,'empty-illustration');
  illustration.append(element('span',undefined,'orbit orbit-one'),element('span',undefined,'orbit orbit-two'));
  const center = element('span',undefined,'center-bolt'); center.append(icon('bolt')); illustration.append(center);
  illustration.append(element('span','✓','satellite satellite-one'),element('span','↗','satellite satellite-two'));
  const tags = element('div',undefined,'empty-tags'); ['Exact match','Semantic match','Fresh answer'].forEach(text => tags.append(element('span',text)));
  wrapper.append(illustration,element('h3','No request selected'),element('p',"Run a sample request to inspect the result, source and cache decision."),tags); return wrapper;
}
function updatePath(response) {
  const selected = responseStep(response);
  $('.request-path').hidden = response?.response_origin === 'policy';
  document.querySelectorAll('[data-step]').forEach(node => node.classList.toggle('selected',node.dataset.step === selected));
}

function usageLabels(record) {
  const usage=providerUsage(record);
  if (usage.kind === 'offline') {
    const label=record.source === 'preview' ? 'Preview' : 'Demo';
    return {calls:label,tokens:label};
  }
  return {calls:usage.calls === null ? 'Unknown' : String(usage.calls),
    tokens:usage.tokens === null ? usage.kind === 'failed' ? 'Unknown' : 'Not reported' : usage.tokens.toLocaleString()};
}
function renderAnswer(record) {
  if (record.company !== state.company) return;
  state.selected = record;
  const result = $('#result'); result.replaceChildren();
  $('#answer-subtitle').textContent = record.question;
  $('#copy-answer').hidden = Boolean(record.error);
  if (record.error) {
    updatePath(null);
    const card = element('div',undefined,'error-card');
    card.append(element('h3',failureLabel(record)),element('p',record.error));
    const settings = element('button',state.publicConfig?.enabled ? 'Use offline preview' : 'Workspace settings','text-button'); settings.type = 'button'; settings.addEventListener('click',state.publicConfig?.enabled ? usePreview : openSettings); card.append(settings);
    result.append(card); return;
  }
  const data = record.response;
  const badges = element('div');
  badges.append(element('span',responseLabel(data),`result-tag ${classes[data.cache_status] || ''}`));
  if (record.source === 'preview') badges.append(element('span','Preview example','preview-label'));
  else if (data.response_origin === 'policy') badges.append(element('span',data.llm_calls === 1 ? 'Policy fallback · AI attempted' : data.cache_reason === 'grounded_public_policy' ? 'Approved company policy · No AI call' : 'Support guidance · No AI call','preview-label'));
  else if (data.response_origin === 'cache') badges.append(element('span','From PostgreSQL cache','preview-label'));
  else if (data.response_origin === 'llm') badges.append(element('span','From Groq AI','preview-label'));
  else if (data.response_origin === 'sample') badges.append(element('span',`${workspaceProfile(record.company).name} public sample · No AI call`,'preview-label'));
  else if (data.model === 'offline-demo') badges.append(element('span','Connected demo provider','preview-label'));
  result.append(badges,element('p',data.answer,'answer-text'));
  const explanations = {
    exact_hit:'A reusable answer was found for the same question and compatible workspace settings.',
    semantic_hit:'A compatible answer was reused for equivalent support intent or reviewed paraphrase. Company, policy and conditions must match.',
    miss:'A new answer was prepared because no safe reusable answer was found.',
    bypass:'This question was kept out of the shared answer cache.',
  };
  result.append(element('p',data.response_origin === 'sample' ? 'This approved public sample uses only the selected company\'s database login and cache records. No AI call or AI-token savings are claimed.' : data.response_origin === 'policy' ? (data.llm_calls === 1 ? 'The AI response could not be validated; approved policy guidance was returned instead. No cache savings claimed.' : 'Grounded guidance from the selected company. No new AI call; no cache savings claimed.') : (record.source === 'preview' ? 'Illustrative example only. ' : '') + (explanations[data.cache_status] || '') + (record.source === 'preview' ? ' No server cache, embeddings or AI calls were used.' : ''),'answer-explainer'));
  const details = element('details',undefined,'answer-details'); details.append(element('summary','View request details'));
  const list = element('dl',undefined,'detail-grid');
  const pairs = [
    ['Source',record.source === 'preview' ? 'Offline browser example' : record.source === 'public' ? 'Public backend' : 'Connected backend'],
    ['Model',data.response_origin === 'policy' ? 'Local support guidance' : data.model],
    ['Response time',record.source === 'preview' ? 'Not measured for preview' : Number.isFinite(data.elapsed_ms) ? `${data.elapsed_ms.toFixed(1)} ms (server reported)` : 'Unavailable'],
    ['Tokens',data.usage ? `${data.usage.input_tokens} input · ${data.usage.output_tokens} output · ${data.usage.total_tokens} total` : 'No provider usage reported'],
    ['AI calls made',usageLabels(record).calls],
    ['Request ID',data.request_id || 'Preview only'],['Cache detail',({public_faq_only:'Support topics only',clarification_needed:'More detail needed'})[data.cache_reason] || data.cache_reason],['Meaning check',data.semantic_reason],
    ['AI calls saved by cache',Number.isInteger(data.llm_calls_saved) ? String(data.llm_calls_saved) : 'Unavailable'],
    ['Estimated tokens saved',Number.isInteger(data.estimated_tokens_saved) ? String(data.estimated_tokens_saved) : 'Unavailable'],
    ['Estimate basis',data.savings_basis === 'prior_provider_usage' ? 'Previous provider usage; counterfactual savings estimate' : data.savings_basis === 'character_estimate' ? 'Characters ÷ 4; rough estimate, not measured API usage' : 'No estimate needed'],
  ];
  pairs.forEach(([label,value]) => { list.append(element('dt',label),element('dd',value || 'Unavailable')); });
  details.append(list); result.append(details); updatePath(data);
}
function renderStats() {
  const summary = summarize(state.records);
  $('#metric-requests').textContent = summary.requests;
  $('#metric-hits').textContent = summary.hits;
  $('#metric-rate').textContent = summary.rate === null ? '—' : `${Math.round(summary.rate * 100)}%`;
  $('#metric-latency').textContent = summary.median === null ? '—' : `${Math.round(summary.median)} ms`;
  $('#nav-count').textContent = state.records.length;
  const savings = summarizeSavings(state.records);
  const usage = summarizeUsage(state.records);
  const callsPartial=usage.unknownCalls > 0 || usage.failedRequests > 0;
  const tokensPartial=usage.unreportedReplies > 0 || usage.failedRequests > 0;
  $('#metric-calls-made').textContent=usage.callsMade === null ? '—' : `${callsPartial ? '≥' : ''}${usage.callsMade}`;
  $('#metric-tokens-used').textContent=usage.reportedTokens === null ? '—' : `${tokensPartial ? '≥' : ''}${usage.reportedTokens.toLocaleString()}`;
  $('#metric-calls-made-note').textContent=usage.callsMade === null ? 'No confirmed live call count yet' : callsPartial ? 'Confirmed calls; some request usage is unknown' : 'Actual generation calls in successful replies';
  $('#metric-tokens-used-note').textContent=usage.reportedTokens === null ? usage.unreportedReplies ? 'Provider did not report token usage' : 'No reported live usage yet' : tokensPartial ? 'Reported subtotal; some usage is unavailable' : 'Provider-reported usage; cache/local replies use 0';
  $('#metric-calls-saved').textContent = savings.callsSaved === null ? '—' : savings.callsSaved;
  $('#metric-tokens-saved').textContent = savings.tokensSaved === null ? '—' : `~${savings.tokensSaved.toLocaleString()}`;
  $('#metric-tokens-saved-note').textContent=savings.unestimatedHits ? `${savings.unestimatedHits} cache hit(s) have no token estimate; total may be partial` : 'Estimated usage avoided by cache; separate from usage above';
  $('#reported-tokens').textContent = usage.reportedTokens === null ? 'Provider usage is unavailable; it is not recorded as zero.' : `${usage.reportedTokens.toLocaleString()} tokens reported for successful replies.${tokensPartial ? ' Some usage is unavailable; this is a subtotal.' : ''}${usage.failedRequests ? ' Usage for failures after a possible provider call is unknown.' : ''} Requests confirmed blocked before AI use zero provider tokens.`;
}
function activityTable(records) {
  if (!records.length) return element('div','No requests yet. Run a sample in the request playground.','activity-empty');
  const wrap = element('div',undefined,'table-wrap'); const table = element('table',undefined,'activity-table');
  const head = element('thead'); const header = element('tr'); ['PROMPT','RESULT','AI CALLS','TOKENS USED','LATENCY','TIME'].forEach(label => header.append(element('th',label))); head.append(header);
  const body = element('tbody');
  records.forEach(record => {
    const row = element('tr'); const questionCell = element('td'); const button = element('button',record.question,'activity-question');
    button.type = 'button'; button.addEventListener('click',() => { setView('playground'); renderAnswer(record); $('#result').scrollIntoView({block:'center',behavior:'auto'}); }); questionCell.append(button);
    const outcome = element('td'); outcome.append(element('span',record.error ? failureLabel(record) : responseLabel(record.response),`result-tag ${record.error ? '' : classes[record.response.cache_status] || ''}`));
    if (record.source === 'preview') outcome.append(element('span','Preview','preview-label'));
    const timing = record.response?.elapsed_ms;
    const usage=usageLabels(record);
    row.append(questionCell,outcome,element('td',usage.calls,'activity-time'),element('td',usage.tokens,'activity-time'),element('td',record.source === 'preview' ? 'Example' : Number.isFinite(timing) ? `${Math.round(timing)} ms` : '—','activity-time'),element('td',record.created.toLocaleTimeString([],{hour:'2-digit',minute:'2-digit'}),'activity-time'));
    body.append(row);
  });
  table.append(head,body); wrap.append(table); return wrap;
}
function renderActivity() {
  $('#recent-activity').replaceChildren(activityTable(state.records.slice(0,4)));
  $('#all-activity').replaceChildren(activityTable(state.records));
  $('#overview-activity').replaceChildren(activityTable(state.records.slice(0,5)));
  renderOverview();
}
function renderBreakdown() {
  const root = $('#breakdown'); root.replaceChildren();
  for (const source of ['preview','connected']) {
    const rows = state.records.filter(row => (source === 'preview' ? row.source === 'preview' : row.source !== 'preview') && row.response);
    const section = element('div',undefined,'breakdown-group'); section.append(element('h3',source === 'preview' ? 'Offline preview examples' : 'Backend responses'));
    if (!rows.length) section.append(element('p','No answers in this category yet.','muted'));
    else for (const [status,name] of Object.entries(state.company === 'harbor' ? {...names,miss:'Sample loaded'} : names)) {
      const count = rows.filter(row => row.response.cache_status === status).length;
      const row = element('div',undefined,'bar-row'); const label = element('div',undefined,'bar-label'); label.append(element('span',name),element('span',`${count} / ${rows.length}`));
      const bar = element('progress'); bar.max = rows.length; bar.value = count; bar.setAttribute('aria-label',`${name}: ${count} of ${rows.length}`);
      row.append(label,bar); section.append(row);
    }
    root.append(section);
  }
}
function chartRow(label,value,maximum,kind='') {
  const row=element('div',undefined,'chart-row '+kind);
  const legend=element('div',undefined,'chart-row-label');
  legend.append(element('span',label),element('strong',value.toLocaleString()));
  const bar=element('progress'); bar.max=Math.max(maximum,1); bar.value=value;
  bar.setAttribute('aria-label',label+': '+value);
  row.append(legend,bar); return row;
}
function renderOverview() {
  const rows=state.records.filter(r=>r.source!=='preview' && r.response);
  const outcomes=$('#overview-outcomes'); outcomes.replaceChildren();
  $('#overview-total').textContent=rows.length+' requests';
  if (!rows.length) outcomes.append(element('p','No measured backend responses yet. Run a live sample request to populate this chart.','chart-empty'));
  else for (const [key,label] of Object.entries(state.company === 'harbor' ? {...names,miss:'Sample loaded'} : names)) {
    outcomes.append(chartRow(label,rows.filter(r=>r.response.cache_status===key).length,rows.length,key==='exact_hit'?'positive':''));
  }
  const timing=rows.filter(r=>r.response.response_origin!=='policy' && Number.isFinite(r.response.elapsed_ms)).slice(0,12).reverse();
  const latency=$('#overview-latencies'); latency.replaceChildren();
  if(!timing.length) latency.append(element('p','No measured latency yet. Offline examples do not have server timing.','chart-empty'));
  else {
    const max=Math.max(...timing.map(r=>r.response.elapsed_ms),1);
    timing.forEach((r,i)=>latency.append(chartRow((i+1)+' · '+responseLabel(r.response)+' (ms)',Math.round(r.response.elapsed_ms),Math.ceil(max),r.response.cache_status==='exact_hit'?'positive':'')));
  }
}
function renderEvaluation() {
  const threshold=$('#eval-threshold').value;
  const root=$('#eval-chart'); root.replaceChildren();
  const data=BENCHMARK[threshold];
  for(const [mode,title] of [['reviewed_policy','Reviewed-policy gate'],['similarity_only','Similarity only']]) {
    const row=data[mode], group=element('div',undefined,'evaluation-group');
    group.append(element('h3',title),chartRow('Correct cache hits',row.correct_hits,row.cases,'positive'),chartRow('Incorrect cache hits',row.incorrect_hits,row.cases,'negative'),element('p',row.cases+' non-exact query cases','muted'));
    root.append(group);
  }
}
function renderCommerceEvaluation() {
  const {primary,followup,baseline,load}=COMMERCE_REPORT;
  $('#overview-qa-cases').textContent=primary.total+followup.total;
  $('#overview-qa-passed').textContent=primary.passed+followup.passed;
  $('#overview-qa-false-hits').textContent=primary.semantic.false_positive+followup.semantic.false_positive;
  if(load) $('#commerce-load-note').textContent='Warm-cache handler burst: '+load.passed+'/'+load.requests+' checks passed with concurrency '+load.concurrency+'; p95 '+load.latency_ms.p95.toFixed(2)+' ms. In-memory adapter, zero real provider calls; not a hosted capacity result.';
  const summary=$('#commerce-eval-summary');
  const stats=[
    [primary.passed+' / '+primary.total,'Primary cases passed'],
    [followup.passed+' / '+followup.total,'Follow-up cases passed'],
    [String(primary.semantic.false_positive+followup.semantic.false_positive),'Observed false semantic hits'],
  ];
  for(const [value,label] of stats) {const cell=element('div');cell.append(element('strong',value),element('span',label));summary.append(cell);}
  const root=$('#commerce-eval-chart');
  for(const [key,label] of Object.entries({semantic:'Semantic equivalence',fresh:'Fresh workflows',contrast:'Different meanings',policy:'Stable policies',ambiguous:'Ambiguous cases',exact:'Exact match',security:'Security probes',unsupported:'Unknown queries',isolation:'Tenant separation'})) {
    const row=primary.categories[key];
    root.append(chartRow(label,row.passed,row.cases,'positive'));
  }
  $('#commerce-eval-note').textContent = 'Initial primary suite: '+baseline.passed+'/'+baseline.total+' passed, '+baseline.semantic.false_positive+' false semantic hits. After fixes: '+primary.passed+'/'+primary.total+' passed; semantic precision '+(100*primary.semantic.precision).toFixed(1)+'%, recall '+(100*primary.semantic.recall).toFixed(1)+'% on this development suite only. Offline handler p50 / p95 / p99: '+[primary.offline_latency_ms.p50,primary.offline_latency_ms.p95,primary.offline_latency_ms.p99].map(v=>v.toFixed(2)+' ms').join(' / ')+'. These times exclude real database and network work.';
}
renderCommerceEvaluation();
$('#eval-threshold').addEventListener('change',renderEvaluation);
renderEvaluation();
function refreshSession() { renderStats(); renderActivity(); renderBreakdown(); }
$('#clear-history').addEventListener('click',() => {
  if (state.busy) { toast('Wait for the current question to finish.'); return; }
  resetSession(); toast('Session cleared. Server cache entries were not deleted.');
});
$('#copy-answer').addEventListener('click',async () => {
  if (!state.selected?.response) return;
  try { await navigator.clipboard.writeText(state.selected.response.answer); toast('Answer copied.'); }
  catch { toast('Copy is unavailable in this browser. Select the answer text to copy it.'); }
});
function updateCharacters() { $('#char-count').textContent = `${$('#question').value.length.toLocaleString()} / 2,000`; }
$('#question').addEventListener('input',updateCharacters);
$('#question').addEventListener('keydown',event => {
  if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) { event.preventDefault(); if (!$('#submit').disabled) $('#ask-form').requestSubmit(); }
});
$('#question-suggestions').addEventListener('click',event => {
  const button=event.target.closest('button[data-question]');
  if (!button || state.busy) return;
  $('#question').value=button.dataset.question; updateCharacters(); $('#question').focus();
});
$('#ask-form').addEventListener('submit',async event => {
  event.preventDefault();
  if (state.busy) return;
  const question = $('#question').value.trim();
  if (!question || question.length > 2000) { toast('Enter a question between 1 and 2,000 characters.'); return; }
  if (state.source === 'connected' && (!state.key || !state.ready)) { openSettings(); return; }
  state.busy = true; updateMode(); $('#result').setAttribute('aria-busy','true'); $('#copy-answer').hidden = true;
  const loading = element('div',undefined,'loading'); loading.append(element('span',undefined,'spinner'),element('span',state.source === 'preview' ? 'Preparing the offline example…' : 'Checking the cache and preparing your answer…')); $('#result').replaceChildren(loading);
  const company=state.company;
  const record = {question,company,source:state.source,created:new Date()};
  const epoch = state.epoch;
  try {
    if (state.source === 'preview') record.response = state.preview.answer(question);
    else record.response = await request(company === 'harbor' ? '/demo/company/ask' : state.source === 'public' ? '/demo/ask' : '/ask',state.source === 'public' ? '' : state.key,{method:'POST',body:JSON.stringify(company === 'harbor' ? {company,question} : {question})});
    if (typeof record.response.answer !== 'string' || !record.response.answer.trim()) throw new Error('The workspace returned no usable answer. Please try again later.');
  } catch (error) {
    record.error = error.message; delete record.response;
    record.errorStatus=error.status; record.errorCode=error.code; record.retryAfter=error.retryAfter;
    record.providerNotStarted=error.providerNotStarted === true;
    if (error.status === 401) { state.key = ''; state.ready = false; }
  } finally {
    if (epoch === state.epoch && company === state.company) {
      state.histories.add(company,record);
      renderAnswer(record); refreshSession();
    }
    state.busy = false; updateMode(); $('#result').setAttribute('aria-busy','false');
  }
});
window.addEventListener('pagehide',() => {
  state.key = ''; state.source = 'preview'; state.ready = false; state.mode = null; state.provider = null; state.semanticEnabled = null;
  state.company='northstar'; $('#key').value = ''; resetSession(true); updateMode();
});
refreshSession(); updateMode(); updateCharacters();
initializePublicDemo();
