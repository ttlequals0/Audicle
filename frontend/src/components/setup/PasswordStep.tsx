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
  if (passwordSet) {
    return <p className="text-sm text-mute">The admin password is set. You are signed in.</p>;
  }
  return (
    <div className="space-y-3">
      <p className="text-sm text-mute">Choose the password that protects the admin interface.</p>
      <SecuritySection passwordSet={false} onChanged={onChanged} tokenRequired={tokenRequired} hideOpenWarning />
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
