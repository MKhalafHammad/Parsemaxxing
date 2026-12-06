// Engine endpoint rule (appsec H1): a new LLM base URL needs the API key again, a new sandbox
// host or port needs both tokens again, in the same save. The engine enforces it; the form
// asks for them up front.
export const LLM_NEEDS = { base_url: ["api_key"] };
export const SPLUNK_NEEDS = { host: ["search_token", "deploy_token"], port: ["search_token", "deploy_token"] };
export const SANDBOX = "lab"; // the v1 sandbox (kept as its id in Phase 17); its node is virtual, tested on Settings
