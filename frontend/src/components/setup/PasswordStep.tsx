import { useState } from "react";
import SecuritySection from "../SecuritySection";

export default function PasswordStep({
  passwordSet,
  tokenRequired,
  onChanged,
  onContinueWithout,
}: {
  passwordSet: boolean;
  tokenRequired: boolean;
  onChanged: () => void;
  onContinueWithout: () => void;
}) {
  const [token, setToken] = useState("");
  if (passwordSet) {
    return <p className="text-sm text-mute">The admin password is set. You are signed in.</p>;
  }
  return (
    <div className="space-y-3">
      <p className="text-sm text-mute">Choose the password that protects the admin interface.</p>
      <SecuritySection
        passwordSet={false}
        onChanged={onChanged}
        setupToken={tokenRequired ? token.trim() : undefined}
        hideOpenWarning
      >
        {tokenRequired && (
          <div>
            <label className="label" htmlFor="setup-token">
              Setup token
            </label>
            <input
              id="setup-token"
              className="field"
              type="text"
              autoComplete="off"
              value={token}
              onChange={(e) => setToken(e.target.value)}
            />
            <p className="text-sm text-mute mt-1">
              Find the token in the server log at first start, or in the AUDICLE_SETUP_TOKEN environment variable.
            </p>
          </div>
        )}
      </SecuritySection>
      {!tokenRequired && (
        <div className="space-y-2 pt-2">
          <p className="text-sm text-mute">
            Without a password, anyone who can reach this app can change its settings.
          </p>
          <button type="button" className="btn-ghost" onClick={onContinueWithout}>
            Continue without a password
          </button>
        </div>
      )}
    </div>
  );
}
