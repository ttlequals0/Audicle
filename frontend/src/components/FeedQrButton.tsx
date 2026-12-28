import { type ReactNode, useId, useMemo, useState } from "react";
import { addPageLink, isManualFollow, subscribeLink, useCulvert, type PhonePlatform } from "../lib/culvert";
import { useCopy } from "../lib/useCopy";
import { Modal, captureDialogTrigger } from "./Modal";
import { AndroidMark, AppleMark } from "./PlatformMarks";
import QrCode from "./QrCode";

const PLATFORMS: { id: PhonePlatform; label: string; Mark: typeof AppleMark }[] = [
  { id: "ios", label: "iPhone or iPad", Mark: AppleMark },
  { id: "android", label: "Android", Mark: AndroidMark },
];

const KEY_WARNING = "The code and link contain the feed key. Share them only with people who may listen.";

function QrImage({ value, label }: { value: string; label: string }) {
  return (
    <div className="mx-auto w-full max-w-64 rounded-lg bg-white">
      <QrCode value={value} label={label} className="block h-auto w-full" />
    </div>
  );
}

function CopyLinkButton({ text }: { text: string }) {
  const { copied, failed, copy } = useCopy(4000);
  return (
    <>
      <button type="button" className="btn-primary" onClick={() => void copy(text)}>
        {failed ? "Copy failed" : copied ? "Copied" : "Copy link"}
      </button>
      <span role="status" className="sr-only">
        {failed ? "Copy failed" : copied ? "Copied" : ""}
      </span>
    </>
  );
}

// The feed key is in the link, so the code is drawn in the browser and the link goes nowhere else.
export function FeedQrDialog({
  feedTitle,
  url,
  remoteUrl,
  onClose,
}: {
  feedTitle: string;
  url: string;
  remoteUrl?: string | null;
  onClose: () => void;
}) {
  const titleId = useId();
  const culvert = useCulvert({ enabled: !!remoteUrl });
  const [platform, setPlatform] = useState<PhonePlatform | null>(null);
  const current = PLATFORMS.find((p) => p.id === platform);
  const other = PLATFORMS[current === PLATFORMS[0] ? 1 : 0];
  const link = useMemo(() => (current && remoteUrl ? subscribeLink(current.id, remoteUrl) : ""), [current, remoteUrl]);
  const addLink = remoteUrl && culvert.data?.status?.addPage === true ? addPageLink(remoteUrl) : null;
  // Wait for the relay status, so the phone choice does not flash before the add-page code.
  const loading = !!remoteUrl && culvert.isPending;

  let footer: ReactNode;
  let body: ReactNode;
  if (loading) {
    body = (
      <p className="text-sm text-mute" role="status">
        Loading the QR code...
      </p>
    );
  } else if (!remoteUrl) {
    footer = <CopyLinkButton text={url} />;
    body = (
      <>
        <QrImage value={url} label={`QR code of the feed URL for ${feedTitle}`} />
        <p className="text-sm text-mute">Scan with your phone's camera, then open the link in your podcast app.</p>
        {url.includes("key=") && <p className="text-xs text-mute">{KEY_WARNING}</p>}
      </>
    );
  } else if (addLink) {
    footer = <CopyLinkButton text={remoteUrl} />;
    body = (
      <>
        <QrImage value={addLink} label={`QR code to add ${feedTitle} on your phone`} />
        <p className="text-sm text-mute">Scan with your phone's camera, then pick your podcast app.</p>
        <p className="text-xs text-mute">{KEY_WARNING}</p>
      </>
    );
  } else if (!current) {
    body = (
      <>
        <p className="text-sm text-mute">Which phone are you adding this feed to?</p>
        <div className="grid gap-3">
          {PLATFORMS.map(({ id, label, Mark }) => (
            <button
              key={id}
              type="button"
              className="btn-ghost min-h-16 w-full justify-start gap-3 px-4 text-base font-medium"
              onClick={() => setPlatform(id)}
            >
              <Mark className="h-7 w-7 shrink-0" />
              <span>{label}</span>
            </button>
          ))}
        </div>
      </>
    );
  } else {
    footer = (
      <div className="flex w-full flex-col gap-2 sm:flex-row sm:justify-end">
        <button type="button" className="btn-ghost sm:flex-1" onClick={() => setPlatform(other.id)}>
          Switch to {other.label}
        </button>
        <div className="flex flex-col sm:flex-1 [&>button]:w-full">
          <CopyLinkButton text={remoteUrl} />
        </div>
      </div>
    );
    body = (
      <>
        <p className="flex items-center gap-2 text-sm font-medium">
          <current.Mark className="h-5 w-5 shrink-0" />
          {current.label}
        </p>
        <QrImage value={link} label={`QR code to add ${feedTitle} on ${current.label}`} />
        <p className="text-sm text-mute">
          {isManualFollow(current.id, remoteUrl)
            ? "Scan with your phone's camera and copy the address from the browser, or tap Copy link. In Apple Podcasts, open Library, tap the menu (three dots), choose Follow a Show by URL and paste it."
            : "Scan with your phone's camera, then open the link in your podcast app."}
        </p>
        <p className="text-xs text-mute">{KEY_WARNING}</p>
      </>
    );
  }

  return (
    <Modal
      onClose={onClose}
      closeOnBackdrop
      ariaLabelledBy={titleId}
      panelClassName="max-w-sm"
      header={
        <div className="min-w-0">
          <h2 id={titleId} className="text-lg font-bold">
            Add to your phone
          </h2>
          <p className="truncate text-sm text-mute" title={feedTitle}>
            {feedTitle}
          </p>
        </div>
      }
      footer={footer}
    >
      <div className="space-y-4 p-4">{body}</div>
    </Modal>
  );
}

const QR_GLYPH = (
  <svg
    viewBox="0 0 24 24"
    className="h-5 w-5"
    fill="none"
    stroke="currentColor"
    strokeWidth="2"
    strokeLinecap="round"
    strokeLinejoin="round"
    aria-hidden="true"
    focusable="false"
  >
    <rect width="5" height="5" x="3" y="3" rx="1" />
    <rect width="5" height="5" x="16" y="3" rx="1" />
    <rect width="5" height="5" x="3" y="16" rx="1" />
    <path d="M21 16h-3a2 2 0 0 0-2 2v3M21 21v.01M12 7v3a2 2 0 0 1-2 2H7M3 12h.01M12 3h.01M12 16v.01M16 12h1M21 12v.01M12 21v-1" />
  </svg>
);

// Opens the QR popup; without a remote address it shows the plain code of the local URL.
export default function FeedQrButton({
  title,
  url,
  remoteUrl,
}: {
  title: string;
  url: string;
  remoteUrl?: string | null;
}) {
  const [open, setOpen] = useState(false);
  const label = remoteUrl ? "Show QR code for the remote feed" : "Show QR code for the feed";
  return (
    <>
      <button
        type="button"
        className="btn-ghost w-11 shrink-0 px-0"
        aria-label={label}
        title={label}
        aria-haspopup="dialog"
        aria-expanded={open}
        onClick={(e) => {
          captureDialogTrigger(e);
          setOpen(true);
        }}
      >
        {QR_GLYPH}
      </button>
      {open && <FeedQrDialog feedTitle={title} url={url} remoteUrl={remoteUrl} onClose={() => setOpen(false)} />}
    </>
  );
}
