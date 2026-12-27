import { SecretEncryption } from "../lib/api";
import { WARNING_TONE } from "../lib/tones";
import EncryptionHint from "./EncryptionHint";

const secrets = (n: number) => `${n} stored ${n === 1 ? "secret" : "secrets"}`;

// Nothing when encryption is ready and every stored secret is encrypted and readable.
export default function EncryptionNotice({ encryption }: { encryption: SecretEncryption | undefined }) {
  if (!encryption) return null;
  const { crypto_ready, plaintext_secrets, unreadable_secrets } = encryption;
  if (crypto_ready && plaintext_secrets === 0 && unreadable_secrets === 0) return null;
  return (
    <div className={`space-y-1 rounded-md border p-3 text-sm ${WARNING_TONE}`} role="alert">
      {!crypto_ready && (
        <p>
          Saved API keys, cookie jars and the Culvert address cannot be stored until secret encryption is set up.
        </p>
      )}
      {plaintext_secrets > 0 && (
        <p>
          {secrets(plaintext_secrets)} {plaintext_secrets === 1 ? "is" : "are"} still plain text.
          {crypto_ready && " They are encrypted at the next start."}
        </p>
      )}
      {unreadable_secrets > 0 && (
        <p>
          {secrets(unreadable_secrets)} cannot be read with the current key. Restore the
          previous passphrase or key file, or enter them again.
        </p>
      )}
      {(!crypto_ready || unreadable_secrets > 0) && (
        <p>
          <EncryptionHint />
        </p>
      )}
    </div>
  );
}
