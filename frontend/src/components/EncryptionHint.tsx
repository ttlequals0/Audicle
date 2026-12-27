import { SECRET_ENCRYPTION_DOCS_URL } from "../lib/docs";

// How to turn secret encryption on: the setting to make and the guide.
export default function EncryptionHint() {
  return (
    <>
      Set <code className="font-mono">AUDICLE_MASTER_PASSPHRASE</code> in the environment and restart Audicle.{" "}
      <a href={SECRET_ENCRYPTION_DOCS_URL} target="_blank" rel="noreferrer" className="underline hover:no-underline">
        How to set it up
      </a>
    </>
  );
}
