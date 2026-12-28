import { useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, SettingsPayload } from "../../lib/api";
import { PASSWORD_MANAGER_IGNORE, PROVIDER_FIELDS, PROVIDER_OPTIONS, SECRET_INPUT_TYPE } from "../../lib/llmProviders";
import { SETUP_STATE_KEY, useSetupState } from "../../lib/setup";
import ModelField from "../ModelField";
import StatusMessage, { useStatusMessage } from "../StatusMessage";

const fieldEnding = (provider: string, suffix: string) =>
  [...(PROVIDER_FIELDS[provider] ?? [])].find((k) => k.endsWith(suffix));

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
  const setupQ = useSetupState();

  const value = (key: string) => edits[key] ?? saved?.[key] ?? "";
  const provider = value("LLM_PROVIDER") || PROVIDER_OPTIONS[0];
  const keyField = fieldEnding(provider, "_API_KEY");
  const baseField = fieldEnding(provider, "_BASE_URL");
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

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (!saveM.isPending) saveM.mutate();
  };

  // The server decides when the step is done, so the hint waits for the refetch after the save.
  const unfinished = !!status.msg?.ok && !setupQ.isFetching && setupQ.data?.steps.ai_provider === false;

  return (
    <form className="space-y-3" onSubmit={submit} noValidate>
      <p className="text-sm text-mute">
        Audicle uses a language model to clean article text. Processing fails until a provider is set.
      </p>
      <div>
        <label className="label" htmlFor="setup-provider">
          Provider
        </label>
        <select
          id="setup-provider"
          className="field field-select-sm"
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
        <button type="submit" className="btn-primary" disabled={saveM.isPending}>
          {saveM.isPending ? "Saving..." : "Save provider"}
        </button>
        <StatusMessage msg={status.msg} />
      </div>
      {unfinished && (
        <p className="text-sm text-mute">
          {value("LLM_MODEL") ? `Add the ${baseField ? "base URL" : "API key"} to finish this step.` : "Choose a model to finish this step."}
        </p>
      )}
    </form>
  );
}
