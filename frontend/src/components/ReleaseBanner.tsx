import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  UPDATE_SETTINGS_KEY,
  UPDATE_STALE_MS,
  UPDATE_STATUS_KEY,
  fetchUpdateSettings,
  fetchUpdateStatus,
  targetRelease,
} from "../lib/updates";
import { WARNING_TONE } from "../lib/tones";
import Banner from "./Banner";
import { NOTICE_LINK } from "./noticeLink";

export const DISMISSED_KEY = "audicle.releaseBannerDismissed";

function readDismissed(): string | null {
  try {
    return localStorage.getItem(DISMISSED_KEY);
  } catch {
    return null;
  }
}

// A new Audicle release on the selected channel. Dismissal is per version, so a newer release shows it again.
export default function ReleaseBanner({ pageWidth }: { pageWidth: string }) {
  const [dismissed, setDismissed] = useState(readDismissed);
  const settings = useQuery({
    queryKey: UPDATE_SETTINGS_KEY,
    queryFn: fetchUpdateSettings,
    staleTime: UPDATE_STALE_MS,
  });
  const status = useQuery({
    queryKey: UPDATE_STATUS_KEY,
    queryFn: () => fetchUpdateStatus(),
    staleTime: UPDATE_STALE_MS,
    refetchOnWindowFocus: false,
    enabled: settings.data?.enabled === true,
  });

  if (!status.data?.update_available) return null;
  const target = targetRelease(status.data);
  if (!target || dismissed === target.version) return null;
  const downloadUrl = status.data.mac_download_url;

  const dismiss = () => {
    try {
      localStorage.setItem(DISMISSED_KEY, target.version);
    } catch {
      /* private mode: dismissed for this page view only */
    }
    setDismissed(target.version);
  };

  return (
    <Banner
      role="status"
      tone={WARNING_TONE}
      pageWidth={pageWidth}
      action={
        <button type="button" className="btn-ghost shrink-0" onClick={dismiss}>
          Dismiss
        </button>
      }
    >
      Audicle {target.version} is available
      {target.url && (
        <>
          {" ("}
          <a href={target.url} target="_blank" rel="noopener noreferrer" className={NOTICE_LINK}>
            release notes
          </a>
          {")"}
        </>
      )}
      .
      {downloadUrl && (
        <>
          {" "}
          <a href={downloadUrl} className={`${NOTICE_LINK} font-medium`}>
            Download update
          </a>
          <span className="block">Quit Audicle, then drag the new app into Applications.</span>
        </>
      )}
    </Banner>
  );
}
