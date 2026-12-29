import { useCopy } from "../lib/useCopy";
import ActionMenu from "./ActionMenu";

// One "Copy URL" control: a button, or a local/remote menu when the feed has a Culvert address.
export default function CopyFeedButton({
  title,
  url,
  remoteUrl,
}: {
  title: string;
  url: string;
  remoteUrl?: string | null;
}) {
  const { copied, failed, copy } = useCopy(4000);
  const label = failed ? "Copy failed" : copied ? "Copied" : "Copy URL";
  const name = label === "Copy URL" ? `Copy URL for ${title}` : label;
  return (
    <>
      {remoteUrl ? (
        <ActionMenu
          label={label}
          ariaLabel={name}
          actions={[
            { label: "Copy local feed", hint: "For apps on your network", run: () => void copy(url) },
            { label: "Copy remote feed", hint: "Works anywhere through Culvert", run: () => void copy(remoteUrl) },
          ]}
        />
      ) : (
        <button type="button" className="btn-ghost" aria-label={name} onClick={() => void copy(url)}>
          {label}
        </button>
      )}
      <span role="status" className="sr-only">
        {failed ? "Copy failed" : copied ? "Copied" : ""}
      </span>
    </>
  );
}
