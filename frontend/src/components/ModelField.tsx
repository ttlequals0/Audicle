import { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { api, LlmConnectionTestResponse, LlmModelsResponse } from "../lib/api";

export default function ModelField({
  value,
  provider,
  draft,
  onChange,
}: {
  value: string;
  provider: string;
  draft: Record<string, string>;
  onChange: (v: string) => void;
}) {
  const qc = useQueryClient();
  // The backend lists models for the SAVED provider/base URL (it resolves them
  // from runtime settings, not the request), so the key is provider-only.
  // Saving settings invalidates this query; "refresh" flushes the server cache.
  const modelsQ = useQuery({
    queryKey: ["llm-models", provider],
    queryFn: () =>
      api<LlmModelsResponse>(
        `/api/v1/llm/models?provider=${encodeURIComponent(provider)}`
      ),
    enabled: provider !== "",
    staleTime: 60_000,
  });
  const refreshM = useMutation({
    mutationFn: () =>
      api<LlmModelsResponse>(
        `/api/v1/llm/models/refresh?provider=${encodeURIComponent(provider)}`,
        { method: "POST" }
      ),
    onSuccess: (data) => qc.setQueryData(["llm-models", provider], data),
  });

  const models = modelsQ.data?.models ?? [];
  const ids = models.map((m) => m.id);
  // Stored value not in the live list: keep it selectable (orphan option) so a
  // saved model that the endpoint no longer reports isn't silently dropped.
  const isOrphan = value !== "" && !ids.includes(value);
  const [freeText, setFreeText] = useState(false);
  const testConfigKey = JSON.stringify({
    provider,
    openaiBaseUrl: draft.OPENAI_BASE_URL,
    ollamaBaseUrl: draft.OLLAMA_BASE_URL,
    openaiKey: draft.OPENAI_API_KEY,
    anthropicKey: draft.ANTHROPIC_API_KEY,
    openrouterKey: draft.OPENROUTER_API_KEY,
  });
  const testM = useMutation({
    mutationFn: (_configKey: string) => {
      const baseUrl =
        provider === "ollama" ? draft.OLLAMA_BASE_URL : draft.OPENAI_BASE_URL;
      const keyName =
        provider === "anthropic"
          ? "ANTHROPIC_API_KEY"
          : provider === "openrouter"
            ? "OPENROUTER_API_KEY"
            : "OPENAI_API_KEY";
      const draftKey = draft[keyName];
      return api<LlmConnectionTestResponse>("/api/v1/llm/test", {
        method: "POST",
        body: JSON.stringify({
          provider,
          base_url: baseUrl || null,
          api_key: draftKey ?? "",
        }),
      });
    },
  });

  const testControl = (
    <>
      <button
        type="button"
        className="btn-ghost"
        disabled={testM.isPending || provider === ""}
        onClick={() => testM.mutate(testConfigKey)}
      >
        {testM.isPending ? "Testing..." : "Test provider"}
      </button>
      {testM.data && testM.variables === testConfigKey && (
        <span className={`text-sm ${testM.data.ok ? "text-accent" : "text-danger"}`} role={testM.data.ok ? "status" : "alert"}>
          {testM.data.detail}
        </span>
      )}
      {testM.isError && testM.variables === testConfigKey && (
        <span className="text-sm text-danger" role="alert">Provider test failed.</span>
      )}
    </>
  );

  if (freeText) {
    return (
      <div className="flex flex-wrap items-center gap-2">
        <input
          id="LLM_MODEL"
          className="field flex-1 min-w-[12rem]"
          value={value}
          placeholder="Model ID"
          onChange={(e) => onChange(e.target.value)}
        />
        <button type="button" className="btn-ghost" onClick={() => setFreeText(false)}>
          Choose from list
        </button>
        {testControl}
      </div>
    );
  }

  return (
    <div className="flex flex-wrap items-center gap-2">
      <select
        id="LLM_MODEL"
        className="field flex-1 min-w-[12rem]"
        value={value}
        onChange={(e) => onChange(e.target.value)}
      >
        <option value="">(none)</option>
        {isOrphan && <option value={value}>{value} (saved)</option>}
        {models.map((m) => (
          <option key={m.id} value={m.id}>
            {m.name}
          </option>
        ))}
      </select>
      <button
        type="button"
        className="btn-ghost"
        disabled={refreshM.isPending || provider === ""}
        onClick={() => refreshM.mutate()}
        title="Refresh model list from provider"
      >
        {refreshM.isPending ? "..." : "Refresh"}
      </button>
      <button type="button" className="btn-ghost" onClick={() => setFreeText(true)}>
        Custom model
      </button>
      {testControl}
    </div>
  );
}
