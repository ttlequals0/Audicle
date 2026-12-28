import { useState, type FormEvent, type ReactNode } from "react";
import { useMutation } from "@tanstack/react-query";
import { api, ApiError } from "../lib/api";
import StatusMessage, { type Msg } from "./StatusMessage";

export default function SecuritySection({
  passwordSet,
  onChanged,
  setupToken,
  children,
  hideOpenWarning = false,
}: {
  passwordSet: boolean;
  onChanged: () => void;
  setupToken?: string;
  // Fields shown above the password, inside the form so Enter in them submits it too.
  children?: ReactNode;
  hideOpenWarning?: boolean;
}) {
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [msg, setMsg] = useState<Msg | string | null>(null);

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
      setMsg(clear ? "Password removed" : "Password saved");
      setCurrent("");
      setNext("");
      onChanged();
      setTimeout(() => setMsg(null), 2500);
    },
    onError: (e) => {
      if (e instanceof ApiError) {
        if (e.status === 401) setMsg("Current password is incorrect");
        else if (e.status === 403 || e.status === 423) setMsg({ ok: false, text: e.reason ?? `error ${e.status}` });
        else if (e.status === 400)
          setMsg(
            typeof e.detail === "object" && e.detail && "detail" in e.detail
              ? String((e.detail as { detail: unknown }).detail)
              : "Invalid request"
          );
        else setMsg(`error ${e.status}`);
      } else {
        setMsg((e as Error).message);
      }
    },
  });

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (!m.isPending && next.length >= 8) m.mutate(false);
  };

  return (
    <form className="space-y-3" onSubmit={submit} noValidate>
      {children}
      {!passwordSet && !hideOpenWarning && (
        <p className="text-danger text-sm">
          No password is set. Set one below to restrict admin access.
        </p>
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
      <div className="flex items-center gap-3 flex-wrap">
        <button type="submit" className="btn-primary" disabled={m.isPending || next.length < 8}>
          {passwordSet ? "Change password" : "Set password"}
        </button>
        {passwordSet && (
          <button
            type="button"
            className="btn-ghost btn-danger"
            disabled={m.isPending}
            onClick={() => {
              if (confirm("Remove the password and reopen the admin UI to anyone?"))
                m.mutate(true);
            }}
          >
            Remove password
          </button>
        )}
      <StatusMessage msg={msg} />
      </div>
    </form>
  );
}
