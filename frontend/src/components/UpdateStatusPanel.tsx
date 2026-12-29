import { useId, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  UPDATE_SETTINGS_KEY,
  UPDATE_STATUS_KEY,
  errorText,
  fetchUpdateSettings,
  fetchUpdateStatus,
  saveUpdateSettings,
  targetRelease,
  type UpdateChannel,
  type UpdateCheckSettings,
} from "../lib/updates";
import ExpandChevron from "./ExpandChevron";
import Toggle from "./Toggle";

const CHANGELOG_URL = "https://github.com/ttlequals0/Audicle/releases";

// Version, channel and update settings. Renders nothing until both queries have loaded.
export default function UpdateStatusPanel() {
  const qc = useQueryClient();
  const bodyId = useId();
  const [open, setOpen] = useState(false);
  const [checking, setChecking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const status = useQuery({ queryKey: UPDATE_STATUS_KEY, queryFn: () => fetchUpdateStatus(), staleTime: 5 * 60_000 });
  const settings = useQuery({ queryKey: UPDATE_SETTINGS_KEY, queryFn: fetchUpdateSettings });
  const save = useMutation({
    mutationFn: (patch: Partial<UpdateCheckSettings>) => saveUpdateSettings(patch),
    onSuccess: (data) => {
      setError(null);
      qc.setQueryData(UPDATE_SETTINGS_KEY, data);
      void qc.invalidateQueries({ queryKey: UPDATE_STATUS_KEY });
    },
    onError: (e) => setError(errorText(e, "Could not save update settings.")),
  });

  const checkNow = async () => {
    setChecking(true);
    try {
      await qc.cancelQueries({ queryKey: UPDATE_STATUS_KEY });
      qc.setQueryData(UPDATE_STATUS_KEY, await fetchUpdateStatus(true));
      setError(null);
    } catch (e) {
      setError(errorText(e, "Could not check for updates."));
    } finally {
      setChecking(false);
    }
  };

  if (!status.data || !settings.data) return null;
  const target = targetRelease(status.data);
  const line =
    status.data.update_available && target
      ? `${target.version} is available on the ${status.data.channel} channel.`
      : !settings.data.enabled
        ? "Update checks are off."
        : "Up to date on the selected channel.";

  return (
    <div className="rounded-lg border border-line mt-4 px-3 py-3 space-y-1">
      <p className="text-sm text-fg">
        Running {status.data.current.version} ({status.data.channel})
        {status.data.current.release_date && (
          <span className="text-dim"> released {status.data.current.release_date}</span>
        )}
      </p>
      <p className="text-sm text-fg">{line}</p>
      <button
        type="button"
        aria-expanded={open}
        aria-controls={open ? bodyId : undefined}
        onClick={() => setOpen((v) => !v)}
        className="flex items-center gap-2 min-h-11 text-sm text-accent focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-accent focus-visible:outline-offset-2"
      >
        Update settings
        <ExpandChevron expanded={open} />
      </button>
      {open && (
        <div id={bodyId} className="flex flex-wrap items-center gap-x-4 gap-y-2">
          <div className="flex items-center gap-2">
            <label className="label mb-0" htmlFor="update-channel">
              Channel
            </label>
            <select
              id="update-channel"
              className="field field-select-sm"
              value={settings.data.channel}
              disabled={save.isPending}
              onChange={(e) => save.mutate({ channel: e.target.value as UpdateChannel })}
            >
              <option value="stable">Stable</option>
              <option value="edge">Edge</option>
            </select>
          </div>
          <div className="flex items-center gap-2">
            <label className="label mb-0" htmlFor="update-enabled">
              Check for updates daily
            </label>
            <Toggle
              id="update-enabled"
              label="Check for updates daily"
              checked={settings.data.enabled}
              disabled={save.isPending}
              onChange={(enabled) => save.mutate({ enabled })}
            />
          </div>
          <button type="button" className="btn-ghost" disabled={checking} onClick={() => void checkNow()}>
            {checking ? "Checking..." : "Check for updates"}
          </button>
          <a
            href={CHANGELOG_URL}
            target="_blank"
            rel="noopener noreferrer"
            className="text-sm text-accent underline inline-flex min-h-11 items-center"
          >
            Changelog
          </a>
        </div>
      )}
      {error && (
        <p role="alert" className="text-xs text-danger">
          {error}
        </p>
      )}
    </div>
  );
}
