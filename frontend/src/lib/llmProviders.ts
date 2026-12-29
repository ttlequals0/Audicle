export const PROVIDER_OPTIONS = ["openai-compatible", "anthropic", "openrouter", "ollama"];

// Which provider-specific keys are relevant per provider. Keys not listed for
// the selected provider are hidden (openrouter's base URL is fixed server-side;
// anthropic has no base URL). Provider-agnostic keys (model, tuning) always show.
export const PROVIDER_FIELDS: Record<string, Set<string>> = {
  "openai-compatible": new Set(["OPENAI_BASE_URL", "OPENAI_API_KEY"]),
  anthropic: new Set(["ANTHROPIC_API_KEY"]),
  openrouter: new Set(["OPENROUTER_API_KEY"]),
  ollama: new Set(["OLLAMA_BASE_URL"]),
};

// A masked text field keeps password managers away from the cookie jar. Where the
// browser can't mask text (no -webkit-text-security), fall back to a password field.
export const SECRET_INPUT_TYPE =
  typeof CSS !== "undefined" && CSS.supports("-webkit-text-security", "disc") ? "text" : "password";
// Attributes 1Password, LastPass, and Bitwarden read to skip a field.
export const PASSWORD_MANAGER_IGNORE = {
  "data-1p-ignore": true,
  "data-lpignore": "true",
  "data-bwignore": true,
  "data-form-type": "other",
};
