import { useState, type ReactNode } from "react";
import { addPageLink, isManualFollow, subscribeLink, useCulvert, type PhonePlatform } from "../lib/culvert";
import { useCopy } from "../lib/useCopy";
import QrCode from "./QrCode";

const PLATFORMS: { id: PhonePlatform; label: string }[] = [
  { id: "ios", label: "iPhone or iPad" },
  { id: "android", label: "Android" },
];

const KEY_WARNING = "The code and link contain the feed key. Share them only with people who may listen.";

// Copy URL and QR for one URL. The QR opens in place under the buttons.
function UrlButtons({
  title,
  url,
  kind,
  qr,
}: {
  title: string;
  url: string;
  kind?: string;
  qr?: ReactNode;
}) {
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
          {qr ?? <QrCode value={url} label={`QR code of the ${what} for ${title}`} />}
        </div>
      )}
    </>
  );
}

// The remote code: the relay's add page when it has one, else a phone choice first.
// Unmounts on close, so the next open starts at the choice again.
function RemoteQr({ title, remoteUrl }: { title: string; remoteUrl: string }) {
  const culvert = useCulvert();
  const addPage = culvert.data?.status?.addPage === true;
  const [platform, setPlatform] = useState<PhonePlatform | null>(null);
  const addLink = addPage ? addPageLink(remoteUrl) : null;
  const current = PLATFORMS.find((p) => p.id === platform);
  const other = PLATFORMS.find((p) => p.id !== platform);

  // Wait for the relay status, so the phone choice does not flash before the add-page code.
  if (culvert.isPending) return null;

  if (addLink) {
    return (
      <div className="space-y-2">
        <QrCode value={addLink} label={`QR code to add ${title} on your phone`} />
        <p className="text-sm text-mute">Scan with your phone's camera, then pick your podcast app.</p>
        <p className="text-xs text-mute">{KEY_WARNING}</p>
      </div>
    );
  }
  if (!current) {
    return (
      <div className="space-y-2">
        <p className="text-sm text-mute">Which phone are you adding this feed to?</p>
        <div className="flex flex-wrap gap-2">
          {PLATFORMS.map(({ id, label }) => (
            <button key={id} type="button" className="btn-ghost" onClick={() => setPlatform(id)}>
              {label}
            </button>
          ))}
        </div>
      </div>
    );
  }
  return (
    <div className="space-y-2">
      <QrCode value={subscribeLink(current.id, remoteUrl)} label={`QR code to add ${title} on ${current.label}`} />
      <p className="text-sm text-mute">
        {isManualFollow(current.id, remoteUrl)
          ? "Scan with your phone's camera and copy the address from the browser, or tap Copy URL. In Apple Podcasts, open Library, tap the menu (three dots), choose Follow a Show by URL and paste it."
          : "Scan with your phone's camera, then open the link in your podcast app."}
      </p>
      <p className="text-xs text-mute">{KEY_WARNING}</p>
      <button type="button" className="btn-ghost" onClick={() => setPlatform(other!.id)}>
        Switch to {other!.label}
      </button>
    </div>
  );
}

// The Culvert query mounts only while a remote QR is open.
function RemoteUrlButtons({ title, remoteUrl }: { title: string; remoteUrl: string }) {
  return <UrlButtons title={title} url={remoteUrl} kind="remote" qr={<RemoteQr title={title} remoteUrl={remoteUrl} />} />;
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
        <RemoteUrlButtons title={title} remoteUrl={remoteUrl} />
      </div>
    </div>
  );
}
