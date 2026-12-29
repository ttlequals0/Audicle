import CopyFeedButton from "./CopyFeedButton";
import FeedQrButton from "./FeedQrButton";

// The copy control and QR button for one feed, in a single inline group.
export default function FeedUrlActions({
  title,
  url,
  remoteUrl,
  className = "",
}: {
  title: string;
  url: string;
  remoteUrl?: string | null;
  className?: string;
}) {
  return (
    <div className={`flex items-center gap-2 shrink-0 ${className}`}>
      <CopyFeedButton title={title} url={url} remoteUrl={remoteUrl} />
      <FeedQrButton title={title} url={url} remoteUrl={remoteUrl} />
    </div>
  );
}
