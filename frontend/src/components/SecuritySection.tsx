import { useState, type FormEvent } from "react";
import { useMutation } from "@tanstack/react-query";
import { api, ApiError } from "../lib/api";
import { errorMessage, useInvalidateFeedData } from "../lib/feeds";
import StatusMessage, { type Msg } from "./StatusMessage";
import { useConfirm } from "./useConfirm";

export default function SecuritySection({
  passwordSet,
  onChanged,
  tokenRequired = false,
  hideOpenWarning = false,
}: {
  passwordSet: boolean;
  onChanged: () => void;
  tokenRequired?: boolean;
  hideOpenWarning?: boolean;
}) {
  const invalidateFeedData = useInvalidateFeedData();
  const [token, setToken] = useState("");
  const setupToken = !passwordSet && tokenRequired ? token.trim() : "";
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirmPw, setConfirmPw] = useState("");
  const [msg, setMsg] = useState<Msg | null>(null);
  const { ask, dialog } = useConfirm();

  const m = useMutation({
    mutationFn: (clear: boolean) => {
      const body: Record<string, string> = { new_password: clear ? "" : next };
      if (passwordSet) body.current_password = current;
      return api("/api/v1/auth/password", {
        method: "PUT",
        body: JSON.stringify(body),
        headers: setupToken ? { "X-Audicle-Setup-Token": setupToken } : {},
      });
    },
    onSuccess: (_data, clear) => {
      setMsg({ ok: true, text: clear ? "Password removed" : "Password saved" });
      setToken("");
      if (clear || !passwordSet) invalidateFeedData();
      setCurrent("");
      setNext("");
      setConfirmPw("");
      onChanged();
      setTimeout(() => setMsg(null), 2500);
    },
    onError: (e) => {
      const text = e instanceof ApiError && e.status === 401
        ? "Current password is incorrect"
        : errorMessage(e, "Could not save the password.");
      setMsg({ ok: false, text });
    },
  });

  const mismatch = next !== "" && confirmPw !== "" && confirmPw !== next;
  const canSave = !m.isPending && next.length >= 8 && next === confirmPw && (!tokenRequired || passwordSet || !!setupToken);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (canSave) m.mutate(false);
  };

  return (
    <form className="space-y-3" onSubmit={submit} noValidate>
      {!passwordSet && !hideOpenWarning && (
        <p className="text-danger text-sm">
          No password is set. Set one below to restrict admin access.
        </p>
      )}
      {!passwordSet && tokenRequired && (
        <div>
          <label className="label" htmlFor="setup-token">Setup token</label>
          <input
            id="setup-token"
            className="field"
            type="password"
            autoComplete="off"
            value={token}
            onChange={(e) => setToken(e.target.value)}
          />
          <p className="text-sm text-mute mt-1">
            Enter the token from the app log or the AUDICLE_SETUP_TOKEN environment variable.
          </p>
        </div>
      )}
      {passwordSet && (
        <div>
          <label className="label" htmlFor="cur-pw">
            Current password
          </label>
          <input
            id="cur-pw"
            className="field"
            type="password"
            autoComplete="current-password"
            value={current}
            onChange={(e) => setCurrent(e.target.value)}
          />
        </div>
      )}
      <div>
        <label className="label" htmlFor="new-pw">
          {passwordSet ? "New password (minimum 8 characters)" : "Password (minimum 8 characters)"}
        </label>
        <input
          id="new-pw"
          className="field"
          type="password"
          autoComplete="new-password"
          value={next}
          onChange={(e) => setNext(e.target.value)}
        />
      </div>
      <div>
        <label className="label" htmlFor="confirm-pw">
          Confirm password
        </label>
        <input
          id="confirm-pw"
          className="field"
          type="password"
          autoComplete="new-password"
          aria-invalid={mismatch}
          aria-describedby={mismatch ? "confirm-pw-error" : undefined}
          value={confirmPw}
          onChange={(e) => setConfirmPw(e.target.value)}
        />
        {mismatch && (
          <p id="confirm-pw-error" className="text-danger text-sm mt-1">
            Passwords do not match.
          </p>
        )}
      </div>
      <div className="flex items-center gap-3 flex-wrap">
        <button type="submit" className="btn-primary" disabled={!canSave}>
          {passwordSet ? "Change password" : "Set password"}
        </button>
        {passwordSet && (
          <button
            type="button"
            className="btn-ghost btn-danger"
            disabled={m.isPending}
            onClick={(e) =>
              ask(
                {
                  title: "Remove the password and reopen the admin UI to anyone?",
                  confirmLabel: "Remove",
                  busyLabel: "Removing...",
                  onConfirm: () => m.mutateAsync(true),
                },
                e
              )
            }
          >
            Remove password
          </button>
        )}
        <StatusMessage msg={msg} />
      </div>
      {dialog}
    </form>
  );
}
