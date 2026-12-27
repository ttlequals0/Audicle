import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, SettingsPayload } from "../../lib/api";
import { PASSWORD_MANAGER_IGNORE, PROVIDER_OPTIONS, SECRET_INPUT_TYPE } from "../../lib/llmProviders";
import { SETUP_STATE_KEY } from "../../lib/setup";
import ModelField from "../ModelField";
import StatusMessage, { useStatusMessage } from "../StatusMessage";

const KEY_FIELD: Record<string, string | undefined> = {
  "openai-compatible": "OPENAI_API_KEY",
  anthropic: "ANTHROPIC_API_KEY",
  openrouter: "OPENROUTER_API_KEY",
};
const BASE_URL_FIELD: Record<string, string | undefined> = {
  "openai-compatible": "OPENAI_BASE_URL",
  ollama: "OLLAMA_BASE_URL",
};

export default function AiProviderStep() {
  const qc = useQueryClient();
  const settingsQ = useQuery({
    queryKey: ["settings"],
    queryFn: () => api<SettingsPayload>("/api/v1/settings"),
    staleTime: 60_000,
  });
  const saved = settingsQ.data?.values as Record<string, string> | undefined;
  const [edits, setEdits] = useState<Record<string, string>>({});
  const status = useStatusMessage();

  const value = (key: string) => edits[key] ?? saved?.[key] ?? "";
  const provider = value("LLM_PROVIDER") || PROVIDER_OPTIONS[0];
  const keyField = KEY_FIELD[provider];
  const baseField = BASE_URL_FIELD[provider];
  const set = (key: string, v: string) => {
    setEdits((e) => ({ ...e, [key]: v }));
    status.clear();
  };

  const draft: Record<string, string> = {
    OPENAI_BASE_URL: value("OPENAI_BASE_URL"),
    OLLAMA_BASE_URL: value("OLLAMA_BASE_URL"),
    OPENAI_API_KEY: edits.OPENAI_API_KEY ?? "",
    ANTHROPIC_API_KEY: edits.ANTHROPIC_API_KEY ?? "",
    OPENROUTER_API_KEY: edits.OPENROUTER_API_KEY ?? "",
  };

  const saveM = useMutation({
    mutationFn: () => {
      const payload: Record<string, string> = { LLM_PROVIDER: provider, LLM_MODEL: value("LLM_MODEL") };
      if (baseField) payload[baseField] = value(baseField);
      if (keyField && edits[keyField]) payload[keyField] = edits[keyField];
      return api("/api/v1/settings", { method: "PUT", body: JSON.stringify(payload) });
    },
    onSuccess: () => {
      status.succeed("Saved");
      qc.invalidateQueries({ queryKey: ["settings"] });
      qc.invalidateQueries({ queryKey: ["llm-models"] });
      qc.invalidateQueries({ queryKey: SETUP_STATE_KEY });
    },
    onError: status.fail("Save failed"),
  });

  return (
    <div className="space-y-3">
      <p className="text-sm text-mute">
        Audicle uses a language model to clean article text. Processing fails until a provider is set.
      </p>
      <div>
        <label className="label" htmlFor="setup-provider">
          Provider
        </label>
        <select
          id="setup-provider"
          className="field"
          value={provider}
          onChange={(e) => set("LLM_PROVIDER", e.target.value)}
        >
          {PROVIDER_OPTIONS.map((p) => (
            <option key={p} value={p}>
              {p}
            </option>
          ))}
        </select>
      </div>
      {baseField && (
        <div>
          <label className="label" htmlFor="setup-base-url">
            Base URL
          </label>
          <input
            id="setup-base-url"
            className="field"
            value={value(baseField)}
            onChange={(e) => set(baseField, e.target.value)}
          />
        </div>
      )}
      {keyField && (
        <div>
          <label className="label" htmlFor="setup-api-key">
            API key
          </label>
          <input
            id="setup-api-key"
            className="field field-secret"
            type={SECRET_INPUT_TYPE}
            autoComplete="off"
            {...PASSWORD_MANAGER_IGNORE}
            value={edits[keyField] ?? ""}
            placeholder={saved?.[keyField] ? "Saved key kept unless you type a new one" : ""}
            onChange={(e) => set(keyField, e.target.value)}
          />
        </div>
      )}
      <div>
        <label className="label" htmlFor="LLM_MODEL">
          Model
        </label>
        <ModelField value={value("LLM_MODEL")} provider={provider} draft={draft} onChange={(v) => set("LLM_MODEL", v)} />
      </div>
      <div className="flex items-center gap-3 flex-wrap">
        <button type="button" className="btn-primary" disabled={saveM.isPending} onClick={() => saveM.mutate()}>
          {saveM.isPending ? "Saving..." : "Save provider"}
        </button>
        <StatusMessage msg={status.msg} />
      </div>
    </div>
  );
}
