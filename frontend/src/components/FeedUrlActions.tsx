import { useState } from "react";
import { useCopy } from "../lib/useCopy";
import QrCode from "./QrCode";

// Copy URL and QR for one feed. The QR opens in place under the buttons.
export default function FeedUrlActions({ title, url }: { title: string; url: string }) {
  const { copied, failed, copy } = useCopy();
  const [qrOpen, setQrOpen] = useState(false);
  return (
    <>
      <div className="flex gap-2">
        <button type="button" className="btn-ghost" onClick={() => copy(url)} aria-label={`Copy feed URL for ${title}`}>
          {copied ? "Copied" : "Copy URL"}
        </button>
        <button
          type="button"
          className="btn-ghost"
          aria-expanded={qrOpen}
          aria-label={`QR code for ${title}`}
          onClick={() => setQrOpen(!qrOpen)}
        >
          QR
        </button>
      </div>
      {failed && (
        <p className="text-danger text-sm w-full" role="alert">
          Could not copy the feed URL.
        </p>
      )}
      {qrOpen && (
        <div className="w-full pt-2">
          <QrCode value={url} label={`QR code of the feed URL for ${title}`} />
        </div>
      )}
    </>
  );
}
