import { useState } from "react";
import { useCopy } from "../lib/useCopy";
import QrCode from "./QrCode";

// Copy URL and QR for one URL. The QR opens in place under the buttons.
function UrlButtons({ title, url, kind }: { title: string; url: string; kind?: string }) {
  const { copied, failed, copy } = useCopy();
  const [qrOpen, setQrOpen] = useState(false);
  const what = kind ? `${kind} feed URL` : "feed URL";
  return (
    <>
      <div className="flex gap-2">
        <button type="button" className="btn-ghost" onClick={() => copy(url)} aria-label={`Copy ${what} for ${title}`}>
          {copied ? "Copied" : "Copy URL"}
        </button>
        <button
          type="button"
          className="btn-ghost"
          aria-expanded={qrOpen}
          aria-label={`QR code for ${kind ? `${kind} ` : ""}${title}`}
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
          <QrCode value={url} label={`QR code of the ${what} for ${title}`} />
        </div>
      )}
    </>
  );
}

// One URL, or Local and Remote rows when the feed also has a Culvert address.
export default function FeedUrlActions({
  title,
  url,
  remoteUrl,
}: {
  title: string;
  url: string;
  remoteUrl?: string | null;
}) {
  if (!remoteUrl) return <UrlButtons title={title} url={url} />;
  return (
    <div className="w-full space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-xs text-mute w-14">Local</span>
        <UrlButtons title={title} url={url} kind="local" />
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-xs text-mute w-14">Remote</span>
        <UrlButtons title={title} url={remoteUrl} kind="remote" />
      </div>
    </div>
  );
}
