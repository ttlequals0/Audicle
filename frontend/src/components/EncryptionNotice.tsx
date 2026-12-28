import { Link } from "react-router-dom";
import { SecretEncryption } from "../lib/api";
import { SECRET_ENCRYPTION_LOST_KEY_DOCS_URL } from "../lib/docs";
import { settingsSectionLink } from "../lib/settingsSections";
import { WARNING_TONE } from "../lib/tones";
import EncryptionHint from "./EncryptionHint";
import { NOTICE_LINK } from "./noticeLink";

const secrets = (n: number) => `${n} stored ${n === 1 ? "secret" : "secrets"}`;

// Nothing when encryption is ready, every stored secret is encrypted and readable, and the key is confirmed.
export default function EncryptionNotice({
  encryption,
  keyUnconfirmed = false,
}: {
  encryption: SecretEncryption | undefined;
  keyUnconfirmed?: boolean;
}) {
  if (!encryption) return null;
  const { crypto_ready, plaintext_secrets, unreadable_secrets } = encryption;
  if (crypto_ready && plaintext_secrets === 0 && unreadable_secrets === 0 && !keyUnconfirmed) return null;
  return (
    <div className={`space-y-1 rounded-md border p-3 text-sm ${WARNING_TONE}`} role="alert">
      {!crypto_ready && (
        <p>
          Saved API keys, cookie jars, and the Culvert address cannot be stored until secret encryption is set up.
        </p>
      )}
      {plaintext_secrets > 0 && (
        <p>
          {secrets(plaintext_secrets)} {plaintext_secrets === 1 ? "is" : "are"} still plain text.
          {crypto_ready && ` ${plaintext_secrets === 1 ? "It is" : "They are"} encrypted at the next start.`}
        </p>
      )}
      {unreadable_secrets > 0 && (
        <p>
          {secrets(unreadable_secrets)} cannot be read with the current key. Restore the
          previous passphrase or key file, or enter {unreadable_secrets === 1 ? "it" : "them"} again.
          {crypto_ready && (
            <>
              {" "}
              <a href={SECRET_ENCRYPTION_LOST_KEY_DOCS_URL} target="_blank" rel="noreferrer" className={NOTICE_LINK}>
                What losing the key means
              </a>
            </>
          )}
        </p>
      )}
      {!crypto_ready && (
        <p>
          <EncryptionHint />
        </p>
      )}
      {keyUnconfirmed && (
        <p>
          You have not confirmed that you saved the encryption key.{" "}
          <Link to={settingsSectionLink("System", "Admin access")} className={NOTICE_LINK}>
            Open Admin access
          </Link>
        </p>
      )}
    </div>
  );
}
