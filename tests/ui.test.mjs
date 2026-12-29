import test from 'node:test';
import assert from 'node:assert/strict';
import {createPreview, summarize, summarizeSavings, summarizeUsage, providerUsage, responseLabel, responseStep, comparisonIsVerified, failureDetails, failureLabel, RequestError} from '../app/web/preview.mjs';
import {workspaceProfile,createCompanyHistory} from '../app/web/workspaces.mjs';

test('preview demonstrates fresh, exact and reviewed wording without changing conditions', () => {
  const preview = createPreview();
  const first = preview.answer('How do I return unworn shoes?');
  assert.equal(first.cache_status, 'miss');
  assert.equal(preview.answer('  How do I return unworn shoes?  ').cache_status, 'exact_hit');
  const alias = preview.answer('What is the process for returning shoes I have not worn?');
  assert.equal(alias.cache_status, 'semantic_hit');
  assert.equal(alias.answer, first.answer);
  const different = preview.answer('Can I return shoes worn outside?');
  assert.equal(different.cache_status, 'miss');
  assert.notEqual(different.answer, first.answer);
  assert.equal(first.elapsed_ms, null);
  assert.equal(first.usage, null);
});

test('unknown or sensitive appended wording never becomes a preview cache hit', () => {
  const preview = createPreview();
  preview.answer('How do I return unworn shoes?');
  const sensitive = 'How do I return unworn shoes? My fictional account is 12345';
  assert.equal(preview.answer(sensitive).cache_status, 'bypass');
  assert.equal(preview.answer(sensitive).cache_status, 'bypass');
  preview.clear();
  assert.equal(preview.answer('How do I return unworn shoes?').cache_status, 'miss');
});

test('analytics excludes failed calls and never fabricates offline response latency', () => {
  const preview = {source: 'preview', response: {cache_status: 'exact_hit', elapsed_ms: null}};
  assert.deepEqual(summarize([]), {requests: 0, hits: 0, rate: null, median: null});
  assert.equal(summarize([preview]).median, null);
  const rows = [preview, {source: 'connected', response: {cache_status: 'miss', elapsed_ms: 100}},
    {source: 'connected', response: {cache_status: 'exact_hit', elapsed_ms: 20}}, {error: 'Unavailable'}];
  assert.deepEqual(summarize(rows), {requests: 3, hits: 2, rate: 2 / 3, median: 60});
});

test('preview instances do not share histories', () => {
  const first = createPreview();
  first.answer('How do I reset my password?');
  assert.equal(createPreview().answer('How do I reset my password?').cache_status, 'miss');
});

test('public savings exclude preview and separate estimated avoided tokens from actual usage', () => {
  const rows=[{source:'preview',response:{cache_status:'exact_hit',estimated_tokens_saved:999}},
    {source:'public',response:{cache_status:'miss',llm_calls_saved:0,estimated_tokens_saved:0,usage:{total_tokens:120}}},
    {source:'public',response:{cache_status:'exact_hit',llm_calls_saved:1,estimated_tokens_saved:120,usage:null}}];
  assert.deepEqual(summarizeSavings(rows),{callsSaved:1,tokensSaved:120,reportedTokens:120,unestimatedHits:0});
  assert.equal(summarizeSavings([rows[0]]).tokensSaved,null);
});

test('unknown savings are not displayed as measured zero', () => {
  assert.deepEqual(summarizeSavings([{source:'connected',response:{cache_status:'exact_hit'}}]),
    {callsSaved:1,tokensSaved:null,reportedTokens:0,unestimatedHits:1});
});

test('policy replies show clarification or guidance without a generation path or savings', () => {
  const clarification={response_origin:'policy',cache_status:'bypass',cache_reason:'clarification_needed',llm_calls_saved:0,estimated_tokens_saved:0};
  assert.equal(responseLabel(clarification),'Needs clarification');
  assert.equal(responseStep(clarification),null);
  assert.equal(responseLabel({...clarification,cache_reason:'public_faq_only'}),'Support guidance');
  assert.equal(responseLabel({...clarification,cache_reason:'grounded_public_policy'}),'Company policy answer');
  assert.equal(summarizeSavings([{source:'public',response:clarification}]).callsSaved,0);
  assert.equal(responseStep({cache_status:'exact_hit',response_origin:'cache'}),'exact');
  assert.equal(responseStep({cache_status:'miss',response_origin:'llm'}),'generate');
});

test('local guidance time does not distort cache and AI latency', () => {
  const rows=[{source:'public',response:{cache_status:'bypass',response_origin:'policy',elapsed_ms:0}},
    {source:'public',response:{cache_status:'miss',response_origin:'llm',elapsed_ms:1961}}];
  assert.equal(summarize(rows).median,1961);
  assert.equal(summarize(rows).requests,2);
});

test('preview fallback sounds like support without announcing its source', () => {
  const reply=createPreview().answer('Can you explain this unfamiliar request?');
  assert.equal(reply.cache_status,'bypass');
  assert.equal(reply.answer.toLowerCase().includes('faq'),false);
  assert.ok(reply.answer.includes('What would you like help with?'));
});

test('company comparison accepts only two distinct verified company results', () => {
  const data={question:'What is your return policy?',provider_calls:0,shared_cache:false,
    checks:{different_tenants:true,separate_database_logins:true,different_company_answers:true,cross_company_reads_blocked:true,context_switch_bypass_blocked:true},
    companies:[{company:'northstar',return_window_days:30,question:'What is your return policy?',answer:'Unworn: 30 days.',cache_status:'sample_loaded',provider_calls:0},
      {company:'harbor',return_window_days:14,question:'What is your return policy?',answer:'Unworn: 14 days.',cache_status:'exact_hit',provider_calls:0}]};
  assert.equal(comparisonIsVerified(data),true);
  assert.equal(comparisonIsVerified({...data,checks:{...data.checks,cross_company_reads_blocked:false}}),false);
  assert.equal(comparisonIsVerified({...data,companies:[data.companies[0],data.companies[0]]}),false);
  assert.equal(comparisonIsVerified({...data,companies:[data.companies[0],{...data.companies[1],answer:data.companies[0].answer}]}),false);
  assert.equal(comparisonIsVerified({...data,provider_calls:1}),false);
  assert.equal(comparisonIsVerified({...data,shared_cache:true}),false);
  assert.equal(comparisonIsVerified(null),false);
});

function liveFresh(tokens) {
  return {source:'public',mode:'live',response:{cache_status:'miss',response_origin:'llm',
    llm_calls:1,llm_calls_saved:0,estimated_tokens_saved:0,usage:tokens === null ? null : {total_tokens:tokens}}};
}

test('four fresh answers show four calls and actual reported usage even when savings are zero', () => {
  // Fictional test usage, not an estimate of the user's screenshot or account bill.
  const rows=[120,130,140,150].map(liveFresh);
  assert.deepEqual(summarizeUsage(rows),{callsMade:4,reportedTokens:540,unknownCalls:0,unreportedReplies:0,failedRequests:0});
  assert.equal(summarizeSavings(rows).callsSaved,0);
  assert.equal(summarizeSavings(rows).tokensSaved,0);
});

test('a cache hit saves a call while using no new provider tokens', () => {
  const hit={source:'public',mode:'live',response:{cache_status:'exact_hit',response_origin:'cache',
    llm_calls:0,llm_calls_saved:1,estimated_tokens_saved:120,usage:null}};
  assert.deepEqual(providerUsage(hit),{kind:'live',calls:0,tokens:0});
  assert.equal(summarizeUsage([liveFresh(120),hit]).reportedTokens,120);
  assert.equal(summarizeUsage([liveFresh(120),hit]).callsMade,1);
  assert.equal(summarizeSavings([liveFresh(120),hit]).tokensSaved,120);
});

test('missing provider usage is unknown rather than a fabricated zero', () => {
  assert.deepEqual(summarizeUsage([liveFresh(null)]),{callsMade:1,reportedTokens:null,unknownCalls:0,unreportedReplies:1,failedRequests:0});
  assert.equal(summarizeSavings([liveFresh(null)]).reportedTokens,null);
  assert.deepEqual(providerUsage({source:'connected',response:{cache_status:'miss',usage:null}}),{kind:'live',calls:null,tokens:null});
});

test('partial reports and failed requests retain their unknown-usage counts', () => {
  const rows=[liveFresh(120),liveFresh(null),{source:'public',mode:'live',error:'Provider request failed'}];
  assert.deepEqual(summarizeUsage(rows),{callsMade:2,reportedTokens:120,unknownCalls:0,unreportedReplies:1,failedRequests:1});
  assert.equal(summarizeUsage([rows[2]]).callsMade,null);
  assert.equal(summarizeUsage([rows[2]]).reportedTokens,null);
});

test('preview, offline server and company comparison samples never become live usage or savings', () => {
  const rows=[{source:'preview',response:{cache_status:'exact_hit',usage:{total_tokens:999}}},
    {source:'connected',response:{model:'offline-demo',cache_status:'exact_hit',usage:{total_tokens:999}}},
    {source:'public',mode:'demo',response:{cache_status:'exact_hit',response_origin:'demo',llm_calls_saved:1}},
    {source:'comparison',response:{cache_status:'exact_hit',usage:{total_tokens:999}}}];
  assert.equal(summarizeUsage(rows).reportedTokens,null);
  assert.equal(summarizeUsage(rows).callsMade,null);
  assert.equal(summarizeSavings(rows).callsSaved,null);
});

test('local policy guidance correctly records zero provider calls and zero usage', () => {
  const row={source:'public',response:{cache_status:'bypass',response_origin:'policy',llm_calls:0,llm_calls_saved:0}};
  assert.deepEqual(providerUsage(row),{kind:'live',calls:0,tokens:0});
  assert.equal(summarizeUsage([row]).reportedTokens,0);
  assert.equal(summarizeUsage([row]).callsMade,0);
});

test('backend live usage remains counted even if the browser has stale demo settings', () => {
  const row={...liveFresh(120),mode:'demo'};
  assert.equal(summarizeUsage([row]).callsMade,1);
  assert.equal(summarizeUsage([row]).reportedTokens,120);
});

test('company histories and usage remain separate when switching between the two demos', () => {
  const history=createCompanyHistory();
  const northstar={...liveFresh(518),company:'northstar'};
  const harbor={company:'harbor',source:'public',response:{response_origin:'sample',cache_status:'exact_hit',llm_calls:0,llm_calls_saved:0,estimated_tokens_saved:0,usage:null}};
  history.add('northstar',northstar); history.add('harbor',harbor);
  assert.deepEqual(history.records('northstar'),[northstar]);
  assert.deepEqual(history.records('harbor'),[harbor]);
  assert.equal(summarizeUsage(history.records('northstar')).reportedTokens,518);
  assert.equal(summarizeUsage(history.records('harbor')).reportedTokens,0);
  assert.equal(summarizeSavings(history.records('harbor')).callsSaved,0);
  history.clear('harbor');
  assert.equal(history.records('northstar').length,1);
  assert.equal(history.records('harbor').length,0);
  history.clearAll(); assert.equal(history.records('northstar').length,0);
});

test('history refuses mismatched companies and unknown private identifiers', () => {
  const history=createCompanyHistory();
  assert.throws(() => history.add('harbor',{company:'northstar'}));
  assert.throws(() => history.records('private-customer'));
  assert.throws(() => workspaceProfile('__proto__'));
  assert.equal(workspaceProfile('harbor').name,'Harbor Outfitters');
});

test('each company has its own bounded recent history', () => {
  const history=createCompanyHistory();
  for(let index=0;index<205;index++) history.add('northstar',{company:'northstar',index});
  history.add('harbor',{company:'harbor',index:1});
  assert.equal(history.records('northstar').length,200);
  assert.equal(history.records('northstar')[0].index,204);
  assert.equal(history.records('harbor').length,1);
});

test('quota failures with server proof count zero usage without adding unknown lower bounds', () => {
  const details=failureDetails(429,new Headers({'X-SmartCache-Usage-Status':'not_started','X-SmartCache-LLM-Calls':'0','X-SmartCache-Error-Code':'generation_minute_limit','Retry-After':'42'}));
  assert.equal(details.providerNotStarted,true);
  assert.equal(details.retryAfter,42);
  assert.ok(details.message.includes('42 seconds') && details.message.includes('No AI call was made'));
  const blocked={source:'public',error:details.message,errorStatus:429,errorCode:details.code,providerNotStarted:details.providerNotStarted};
  const hit={source:'public',response:{cache_status:'exact_hit',response_origin:'cache',llm_calls:0,llm_calls_saved:1,estimated_tokens_saved:492,usage:null}};
  const rows=[liveFresh(492),liveFresh(519),blocked,blocked,hit];
  assert.deepEqual(summarizeUsage(rows),{callsMade:2,reportedTokens:1011,unknownCalls:0,unreportedReplies:0,failedRequests:0});
  assert.deepEqual(providerUsage(blocked),{kind:'blocked',calls:0,tokens:0});
  assert.equal(summarizeSavings(rows).callsSaved,1);
  assert.equal(failureLabel(blocked),'AI limit reached');
});

test('unknown provider failures and unproven proxy errors never become claimed zero usage', () => {
  const details=failureDetails(503,new Headers());
  assert.equal(details.providerNotStarted,false);
  const row={source:'public',error:'Provider failure',providerNotStarted:details.providerNotStarted};
  assert.deepEqual(providerUsage(row),{kind:'failed',calls:null,tokens:null});
  assert.equal(summarizeUsage([row]).failedRequests,1);
  assert.equal(failureDetails(429,new Headers({'X-SmartCache-LLM-Calls':'0'})).providerNotStarted,false);
  assert.equal(failureLabel({errorStatus:429}),'Limit reached');
});

test('daily and request quota errors retain their distinct scope and valid retry windows', () => {
  const daily=failureDetails(429,new Headers({'X-SmartCache-Error-Code':'generation_daily_limit','Retry-After':'7200'}));
  assert.ok(daily.message.includes('daily AI allowance') && daily.message.includes('2 hours'));
  const request=failureDetails(429,new Headers({'X-SmartCache-Error-Code':'public_request_limit','Retry-After':'20'}));
  assert.ok(request.message.includes('public request limit'));
  assert.equal(failureLabel({errorStatus:429,errorCode:request.code}),'Request limit reached');
  assert.equal(failureDetails(429,new Headers({'Retry-After':'not-a-number'})).retryAfter,null);
  assert.equal(failureDetails(429,new Headers({'Retry-After':'999999999'})).retryAfter,null);
});

test('failure metadata cannot erase the safe error message for provider and network errors', () => {
  const details=failureDetails(503,new Headers());
  assert.equal(details.message,null);
  const error=new RequestError('The answer provider is unavailable.',503,details);
  assert.equal(error.message,'The answer provider is unavailable.');
  assert.equal(error.status,503);
  assert.equal(error.providerNotStarted,false);
  assert.equal(new RequestError('Could not connect.',0).message,'Could not connect.');
});
