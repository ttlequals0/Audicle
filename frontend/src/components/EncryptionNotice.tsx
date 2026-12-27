import { SecretEncryption } from "../lib/api";
import { SECRET_ENCRYPTION_DOCS_URL } from "../lib/culvert";

const secrets = (n: number) => `${n} stored ${n === 1 ? "secret" : "secrets"}`;

// Nothing when encryption is ready and every stored secret is encrypted and readable.
export default function EncryptionNotice({ encryption }: { encryption: SecretEncryption | undefined }) {
  if (!encryption) return null;
  const { crypto_ready, plaintext_secrets, unreadable_secrets } = encryption;
  if (crypto_ready && plaintext_secrets === 0 && unreadable_secrets === 0) return null;
  return (
    <div
      className="mb-4 space-y-1 rounded-md border border-warning/50 bg-warning/10 p-3 text-sm text-warning"
      role="alert"
    >
      {!crypto_ready && (
        <p>
          Saved API keys, cookie jars and the Culvert address cannot be stored until secret encryption is set up. Set{" "}
          <code className="font-mono">AUDICLE_MASTER_PASSPHRASE</code> in the environment and restart Audicle.
        </p>
      )}
      {plaintext_secrets > 0 && (
        <p>
          {secrets(plaintext_secrets)} {plaintext_secrets === 1 ? "is" : "are"} still plain text.{" "}
          {crypto_ready
            ? "They are encrypted at the next start."
            : "They are encrypted at the next start once a key is set."}
        </p>
      )}
      {unreadable_secrets > 0 && (
        <p>
          {secrets(unreadable_secrets)} cannot be read with the current key. Restore the
          previous passphrase or key file, or enter them again.
        </p>
      )}
      <p>
        <a href={SECRET_ENCRYPTION_DOCS_URL} target="_blank" rel="noreferrer" className="underline hover:no-underline">
          How to set it up
        </a>
      </p>
    </div>
  );
}
