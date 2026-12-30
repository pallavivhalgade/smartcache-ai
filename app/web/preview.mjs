// Fictional, deterministic examples. This is not the production cache or an AI model.
const faqs = [
  {question: 'How do I return unworn shoes?', answer: 'Unworn standard shoes can be returned within 30 days of delivery. Open Orders, select the item, and choose Return. Final-sale items are excluded.', aliases: ['What is the process for returning shoes I have not worn?', 'How can I send back shoes that are still unworn?']},
  {question: 'Can I return shoes worn outside?', answer: 'Shoes worn outside are not eligible under this demonstration return policy.', aliases: ['Are shoes worn outdoors eligible for a return?']},
  {question: 'How do I reset my password?', answer: 'Select Forgot password on the sign-in page and follow the email instructions. Never share your password with the support chatbot.', aliases: ['I forgot my password. How do I reset it?']},
];

export function createPreview() {
  const exact = new Set();
  const intents = new Set();
  return {
    answer(input) {
      const question = input.trim();
      const faq = faqs.find(item => item.question === question || item.aliases.includes(question));
      let status = 'bypass';
      if (faq) {
        status = exact.has(question) ? 'exact_hit' : intents.has(faq.question) ? 'semantic_hit' : 'miss';
        if (status === 'miss') { exact.add(question); intents.add(faq.question); }
      }
      return {
        answer: faq?.answer ?? 'I can help with shoe returns and password resets. What would you like help with? Please do not share passwords or personal account details.',
        model: 'offline-preview', cache_status: status,
        cache_reason: faq ? 'Illustrative support example; no server lookup' : 'Unsupported question; not saved in preview',
        semantic_reason: 'Reviewed wording examples; no embeddings generated',
        elapsed_ms: null, usage: null,
      };
    },
    clear() { exact.clear(); intents.clear(); },
  };
}

export function summarize(records) {
  const successful = records.filter(row => row.response && !row.error);
  const hits = successful.filter(row => ['exact_hit', 'semantic_hit'].includes(row.response.cache_status)).length;
  const timings = successful.filter(row => ['connected','public'].includes(row.source) && row.response.response_origin !== 'policy' && Number.isFinite(row.response.elapsed_ms))
    .map(row => row.response.elapsed_ms).sort((a, b) => a - b);
  const middle = Math.floor(timings.length / 2);
  const median = timings.length ? (timings.length % 2 ? timings[middle] : (timings[middle - 1] + timings[middle]) / 2) : null;
  return {requests: successful.length, hits, rate: successful.length ? hits / successful.length : null, median};
}

export function responseLabel(response) {
  if (response?.response_origin === 'sample') return response.cache_status === 'exact_hit' ? 'Exact match' : 'Sample loaded';
  if (response?.response_origin === 'policy') return response.cache_reason === 'grounded_public_policy' ? 'Company policy answer' : response.cache_reason === 'clarification_needed' ? 'Needs clarification' : response.cache_reason === 'policy_unavailable' ? 'Not covered · support referral' : response.cache_reason.includes('fallback') ? 'Policy fallback' : 'Support guidance';
  return {exact_hit:'Exact match',semantic_hit:'Semantic match',miss:'Fresh answer',bypass:'Not cached'}[response?.cache_status] || 'Answered';
}

export function responseStep(response) {
  if (!response || response.response_origin === 'policy') return null;
  return response.cache_status === 'exact_hit' ? 'exact' : response.cache_status === 'semantic_hit' ? 'semantic' : 'generate';
}

export function comparisonIsVerified(data) {
  const checks=['different_tenants','separate_database_logins','different_company_answers','cross_company_reads_blocked','context_switch_bypass_blocked'];
  if (!data || typeof data.question !== 'string' || !data.question.trim() || data.provider_calls !== 0 || data.shared_cache !== false || !checks.every(key => data.checks?.[key] === true)) return false;
  const companies=data.companies;
  if (!Array.isArray(companies) || companies.length !== 2) return false;
  return companies[0].company === 'northstar' && companies[1].company === 'harbor' && companies[0].return_window_days === 30 && companies[1].return_window_days === 14 &&
    companies.every(company => typeof company.answer === 'string' && company.answer.trim() && ['sample_loaded','exact_hit'].includes(company.cache_status) && company.provider_calls === 0) &&
    companies[0].question === data.question && companies[1].question === data.question && companies[0].answer !== companies[1].answer;
}

export function providerUsage(record) {
  const response=record.response;
  if (!['public','connected'].includes(record.source) || response?.response_origin === 'demo' || ['offline-demo','offline-preview'].includes(response?.model)) {
    return {kind:'offline',calls:null,tokens:null};
  }
  if (record.error || !response) return record.providerNotStarted === true ? {kind:'blocked',calls:0,tokens:0} : {kind:'failed',calls:null,tokens:null};
  const nonnegative = value => Number.isInteger(value) && value >= 0;
  const reported=nonnegative(response.usage?.total_tokens) ? response.usage.total_tokens : null;
  const noGeneration=['exact_hit','semantic_hit'].includes(response.cache_status) || response.response_origin === 'policy';
  const calls=nonnegative(response.llm_calls) ? response.llm_calls : noGeneration ? 0 : response.response_origin === 'llm' || reported !== null ? 1 : null;
  return {kind:'live',calls,tokens:reported !== null ? reported : calls === 0 ? 0 : null};
}

export function summarizeUsage(records) {
  const measured=records.map(providerUsage);
  const rows=measured.filter(row => row.kind === 'live' || row.kind === 'blocked');
  const failedRequests=measured.filter(row => row.kind === 'failed').length;
  const unknownCalls=rows.filter(row => row.calls === null).length;
  const unreportedReplies=rows.filter(row => row.tokens === null).length;
  const calls=rows.reduce((sum,row) => sum + (row.calls ?? 0),0);
  const tokens=rows.reduce((sum,row) => sum + (row.tokens ?? 0),0);
  return {
    callsMade:!rows.length || (!calls && (unknownCalls || failedRequests)) ? null : calls,
    reportedTokens:!rows.length || (!tokens && (unreportedReplies || failedRequests)) ? null : tokens,
    unknownCalls,unreportedReplies,failedRequests,
  };
}

export class RequestError extends Error {
  constructor(message,status,details={}) {
    super(message); this.name='RequestError'; this.status=status;
    this.code=details.code ?? null; this.retryAfter=details.retryAfter ?? null;
    this.providerNotStarted=details.providerNotStarted === true;
  }
}

export function failureDetails(status,headers) {
  const knownCodes=['generation_minute_limit','generation_daily_limit','public_request_limit'];
  const rawCode=headers.get('X-SmartCache-Error-Code');
  const code=knownCodes.includes(rawCode) ? rawCode : null;
  const providerNotStarted=headers.get('X-SmartCache-Usage-Status') === 'not_started' && headers.get('X-SmartCache-LLM-Calls') === '0';
  const rawRetry=headers.get('Retry-After');
  const retryAfter=rawRetry && /^\d+$/.test(rawRetry) && Number(rawRetry)>0 && Number(rawRetry)<=86400 ? Number(rawRetry) : null;
  const wait=retryAfter === null ? 'until the allowance resets' : retryAfter<60 ? `about ${retryAfter} seconds` : retryAfter<3600 ? `about ${Math.ceil(retryAfter/60)} minutes` : `about ${Math.ceil(retryAfter/3600)} hours`;
  let message=null;
  if (status===429 && code) {
    const kind=code==='generation_daily_limit' ? 'daily AI allowance' : code==='generation_minute_limit' ? 'per-minute AI limit' : 'public request limit';
    message=`The shared ${kind} is reached. Wait ${wait} before trying again.${code !== 'public_request_limit' ? ' Valid cached answers may still be available.' : ''}${providerNotStarted ? ' No AI call was made for this request.' : ''}`;
  }
  return {code,retryAfter,providerNotStarted,message};
}

export function failureLabel(record) {
  if (record.errorStatus===429) return record.errorCode === 'public_request_limit' ? 'Request limit reached' : ['generation_minute_limit','generation_daily_limit'].includes(record.errorCode) ? 'AI limit reached' : 'Limit reached';
  return record.providerNotStarted === true ? 'Blocked before AI' : 'Unavailable';
}

export function summarizeSavings(records) {
  const rows = records.filter(row => providerUsage(row).kind === 'live');
  if (!rows.length) return {callsSaved:null, tokensSaved:null, reportedTokens:null, unestimatedHits:0};
  let callsSaved=0, tokensSaved=0, unestimatedHits=0;
  for (const {response} of rows) {
    const hit = ['exact_hit','semantic_hit'].includes(response.cache_status);
    callsSaved += Number.isInteger(response.llm_calls_saved) ? response.llm_calls_saved : Number(hit);
    if (hit && !Number.isInteger(response.estimated_tokens_saved)) unestimatedHits += 1;
    if (Number.isInteger(response.estimated_tokens_saved)) tokensSaved += response.estimated_tokens_saved;
  }
  return {callsSaved, tokensSaved:unestimatedHits && !tokensSaved ? null : tokensSaved, reportedTokens:summarizeUsage(records).reportedTokens, unestimatedHits};
}
