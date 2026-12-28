import { Fragment, ReactNode, useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { api, ArtworkSource, Feed, FeedAuthStatus, FeedPatch, postForm } from "../lib/api";
import { useAuth } from "../lib/auth";
import { useCulvert } from "../lib/culvert";
import { feedAuthKey, useFeeds, useInvalidateFeedData } from "../lib/feeds";
import { settingsSectionLink } from "../lib/settingsSections";
import { useCopy } from "../lib/useCopy";
import { useUnsavedChanges } from "../lib/useUnsavedChanges";
import ArtworkPreview from "./ArtworkPreview";
import CopyRow from "./CopyRow";
import FeedUrlActions from "./FeedUrlActions";
import StatusMessage, { Msg, useStatusMessage } from "./StatusMessage";
import Toggle from "./Toggle";

type TextKey = "description" | "author" | "email" | "language" | "category" | "artwork_url";
type FieldKey = TextKey | "explicit" | "retention_days";

const TEXT_FIELDS: { key: TextKey; label: string }[] = [
  { key: "description", label: "Description" },
  { key: "author", label: "Author" },
  { key: "email", label: "Contact email" },
  { key: "language", label: "Language" },
  { key: "category", label: "Category" },
  { key: "artwork_url", label: "Artwork URL" },
];
const FIELD_KEYS: FieldKey[] = [...TEXT_FIELDS.map((f) => f.key), "explicit", "retention_days"];

interface FieldState {
  value: string;
  inherit: boolean;
}
interface Draft {
  title: string;
  fields: Record<FieldKey, FieldState>;
}

function initDraft(feed: Feed): Draft {
  const fields = {} as Record<FieldKey, FieldState>;
  for (const key of FIELD_KEYS) {
    const inherit = !feed.is_default && feed.inherited.includes(key);
    fields[key] = { inherit, value: inherit ? "" : String(feed[key]) };
  }
  return { title: feed.title, fields };
}

// Only what changed: a reset field goes out as null, an absent field stays as is.
function buildPatch(base: Feed, draft: Draft): { patch: FeedPatch; error: string | null } {
  const orig = initDraft(base);
  const patch: Record<string, unknown> = {};
  if (draft.title.trim() !== base.title) patch.title = draft.title.trim();
  for (const key of FIELD_KEYS) {
    const now = draft.fields[key];
    const was = orig.fields[key];
    if (now.inherit) {
      if (!was.inherit) patch[key] = null;
    } else if (was.inherit || now.value !== was.value) {
      if (key === "explicit") patch[key] = now.value === "true";
      else if (key === "retention_days") {
        const days = Number(now.value);
        if (now.value.trim() === "" || !Number.isInteger(days) || days < 0) {
          return { patch: {}, error: "Retention must be a whole number of days." };
        }
        patch[key] = days;
      } else patch[key] = now.value;
    }
  }
  return { patch: patch as FeedPatch, error: null };
}

export default function FeedsWidget() {
  const feedsQ = useFeeds();
  const [openId, setOpenId] = useState<string | null>(null);
  const feeds = feedsQ.data ?? [];
  const defaultFeed = feeds.find((f) => f.is_default);
  const { status } = useAuth();
  const culvertOn = useCulvert().data?.enabled === true;
  const keyOpen = status?.password_set === false && (culvertOn || feeds.some((f) => f.auth_enabled));

  return (
    <div className="space-y-3">
      <p className="text-mute text-xs">
        Each feed is its own podcast with its own address and access key. A feed uses the default
        feed's value for any field you leave unset.
      </p>
      {keyOpen && (
        <p
          className="rounded border border-warning/50 bg-warning/10 text-warning text-sm px-3 py-2"
          role="alert"
        >
          Feed keys are on, but this install has no admin password. Anyone who can open this page
          can read the keys.{" "}
          <Link to={settingsSectionLink("System", "Admin access")} className="underline">
            Set a password
          </Link>
        </p>
      )}
      {feedsQ.isLoading && <p className="text-mute text-sm" role="status">Loading feeds...</p>}
      {feedsQ.isError && (
        <div className="text-danger text-sm" role="alert">
          <p>Feeds could not be loaded.</p>
          <button className="btn-ghost mt-2" onClick={() => feedsQ.refetch()}>
            Retry
          </button>
        </div>
      )}
      {feeds.map((feed) => (
        <div key={feed.id} className="rule-card space-y-3">
          <div className="flex flex-wrap items-center gap-2">
            <div className="flex-1 min-w-0">
              <div className="flex items-center gap-2 min-w-0">
                <span className="text-sm font-bold truncate min-w-0">{feed.title}</span>
                {feed.is_default && <span className="format-badge shrink-0 normal-case">Default</span>}
              </div>
              <div className="text-xs text-mute break-all">
                {feed.episode_count} episode{feed.episode_count === 1 ? "" : "s"}, /{feed.slug}
              </div>
            </div>
            <button
              type="button"
              className="btn-ghost"
              aria-expanded={openId === feed.id}
              aria-label={`${openId === feed.id ? "Close" : "Edit"} feed ${feed.title}`}
              onClick={() => setOpenId(openId === feed.id ? null : feed.id)}
            >
              {openId === feed.id ? "Close" : "Edit"}
            </button>
          </div>
          {openId === feed.id && (
            <FeedEditor
              key={feed.id}
              feed={feed}
              defaultFeed={defaultFeed}
              onDeleted={() => setOpenId(null)}
            />
          )}
        </div>
      ))}
      <NewFeedForm onCreated={(id) => setOpenId(id)} />
    </div>
  );
}

function NewFeedForm({ onCreated }: { onCreated: (id: string) => void }) {
  const invalidate = useInvalidateFeedData();
  const [open, setOpen] = useState(false);
  const [title, setTitle] = useState("");
  const status = useStatusMessage();
  useUnsavedChanges(title.trim() !== "");
  const createM = useMutation({
    mutationFn: () =>
      api<Feed>("/api/v1/feeds", { method: "POST", body: JSON.stringify({ title: title.trim() }) }),
    onSuccess: (created) => {
      invalidate();
      setTitle("");
      status.clear();
      setOpen(false);
      onCreated(created.id);
    },
    onError: status.fail("Could not create the feed"),
  });
  if (!open) {
    return (
      <button type="button" className="btn-ghost" onClick={() => setOpen(true)}>
        Add feed
      </button>
    );
  }
  return (
    <form
      className="rule-card space-y-2"
      onSubmit={(e) => {
        e.preventDefault();
        if (title.trim()) createM.mutate();
      }}
    >
      <label className="label" htmlFor="new-feed-title">
        New feed title
      </label>
      <input
        id="new-feed-title"
        className="field"
        value={title}
        autoFocus
        onChange={(e) => setTitle(e.target.value)}
      />
      <p className="text-mute text-xs">
        The web address follows the title. The new feed gets its own access key and uses the
        default feed's other values until you change them.
      </p>
      <StatusMessage msg={status.msg} as="p" />
      <div className="flex gap-2">
        <button type="submit" className="btn-primary" disabled={createM.isPending || !title.trim()}>
          {createM.isPending ? "Creating..." : "Create feed"}
        </button>
        <button
          type="button"
          className="btn-ghost"
          onClick={() => {
            setOpen(false);
            setTitle("");
            status.clear();
          }}
        >
          Cancel
        </button>
      </div>
    </form>
  );
}

// Label, "Use default" reset and the inherit note around one field's control.
function FieldRow({
  id,
  label,
  resetLabel = label,
  inherit,
  canReset,
  onReset,
  inline,
  after,
  children,
}: {
  id: string;
  label: string;
  resetLabel?: string;
  inherit: boolean;
  canReset: boolean;
  onReset: () => void;
  inline?: boolean;
  after?: ReactNode;
  children: ReactNode;
}) {
  const reset = canReset ? (
    <button
      type="button"
      className="text-xs text-mute hover:text-fg underline"
      aria-label={`Use the default feed's ${resetLabel.toLowerCase()}`}
      onClick={onReset}
    >
      Use default
    </button>
  ) : null;
  return (
    <div>
      {inline ? (
        <div className="flex items-center justify-between gap-3 py-1">
          <label className="label mb-0" htmlFor={id}>
            {label}
          </label>
          <div className="flex items-center gap-3">
            {reset}
            {children}
          </div>
        </div>
      ) : (
        <>
          <div className="flex items-center justify-between gap-2">
            <label className="label" htmlFor={id}>
              {label}
            </label>
            {reset}
          </div>
          {children}
        </>
      )}
      {inherit && <span className="text-xs text-mute">Following the default feed</span>}
      {after}
    </div>
  );
}

function FeedEditor({
  feed,
  defaultFeed,
  onDeleted,
}: {
  feed: Feed;
  defaultFeed: Feed | undefined;
  onDeleted: () => void;
}) {
  const invalidate = useInvalidateFeedData();
  const [base, setBase] = useState(feed);
  const [draft, setDraft] = useState(() => initDraft(feed));
  const status = useStatusMessage();
  const { patch, error: patchError } = buildPatch(base, draft);
  const dirty = Object.keys(patch).length > 0;
  useUnsavedChanges(dirty);
  // A failed save's message describes the old draft; drop it once the draft changes.
  useEffect(() => status.clearFailure(), [draft]);

  const setField = (key: FieldKey, next: FieldState) =>
    setDraft((d) => ({ ...d, fields: { ...d.fields, [key]: next } }));
  const fallback = (key: FieldKey) => String(defaultFeed?.[key] ?? "");

  const saveM = useMutation({
    mutationFn: () =>
      api<Feed>(`/api/v1/feeds/${feed.id}`, { method: "PATCH", body: JSON.stringify(patch) }),
    onSuccess: (saved) => {
      status.succeed(
        saved.slug !== base.slug
          ? "Saved. The feed address changed, so subscribers must subscribe again."
          : "Saved"
      );
      setBase(saved);
      setDraft(initDraft(saved));
      invalidate();
    },
    onError: status.fail("Save failed"),
  });

  const recreateM = useMutation({
    mutationFn: () =>
      api(`/api/v1/feeds/${feed.id}/recreate?confirm=true`, { method: "POST" }),
    onSuccess: () => {
      status.succeed("Feed recreated. Subscribers will download its episodes again.");
      invalidate();
    },
    onError: status.fail("Recreate failed"),
  });
  const recreate = () => {
    if (
      confirm(
        `Recreate "${feed.title}"? Its podcast ID and every episode ID change, so all subscribers download everything again.`
      )
    ) {
      status.clear();
      recreateM.mutate();
    }
  };

  // Props every field row shares; `inline` and `after` are the per-field extras.
  const rowProps = (key: FieldKey, label: string, resetLabel?: string) => ({
    id: `fe-${feed.id}-${key === "retention_days" ? "retention" : key}`,
    label,
    resetLabel,
    inherit: draft.fields[key].inherit,
    canReset: !feed.is_default && !draft.fields[key].inherit,
    onReset: () => setField(key, { value: "", inherit: true }),
  });

  const explicit = draft.fields.explicit;
  const explicitOn = explicit.inherit ? fallback("explicit") === "true" : explicit.value === "true";
  const retention = draft.fields.retention_days;

  return (
    <div className="space-y-3">
      <FeedUrlRow feed={feed} />
      <div>
        <label className="label" htmlFor={`fe-${feed.id}-title`}>
          Title
        </label>
        <input
          id={`fe-${feed.id}-title`}
          className="field"
          value={draft.title}
          onChange={(e) => setDraft((d) => ({ ...d, title: e.target.value }))}
        />
        <p className="text-mute text-xs mt-1">
          Renaming changes the feed address, so subscribers must subscribe again.
        </p>
      </div>
      {TEXT_FIELDS.map(({ key, label }) => {
        const st = draft.fields[key];
        const row = rowProps(key, label);
        return (
          <Fragment key={key}>
            {key === "artwork_url" && <FeedArtwork feed={feed} />}
            <FieldRow
              {...row}
              after={
                key === "artwork_url" ? (
                  <p className="text-xs text-mute mt-1">
                    An uploaded image takes precedence over this URL.
                  </p>
                ) : undefined
              }
            >
              <input
                id={row.id}
                className={key === "language" ? "field field-num" : "field"}
                value={st.value}
                placeholder={st.inherit ? fallback(key) : undefined}
                onChange={(e) => setField(key, { value: e.target.value, inherit: false })}
              />
            </FieldRow>
          </Fragment>
        );
      })}
      <FieldRow {...rowProps("explicit", "Explicit content")} inline>
        <Toggle
          id={`fe-${feed.id}-explicit`}
          label="Explicit content"
          checked={explicitOn}
          onChange={(on) => setField("explicit", { value: String(on), inherit: false })}
        />
      </FieldRow>
      <FieldRow
        {...rowProps("retention_days", "Episode retention (days)", "Episode retention")}
      >
        <input
          id={`fe-${feed.id}-retention`}
          className="field field-num"
          type="number"
          min={0}
          value={retention.value}
          placeholder={retention.inherit ? fallback("retention_days") : undefined}
          onChange={(e) => setField("retention_days", { value: e.target.value, inherit: false })}
        />
      </FieldRow>

      <div className="flex flex-wrap items-center gap-3">
        <button
          type="button"
          className="btn-primary"
          disabled={!dirty || Boolean(patchError) || saveM.isPending}
          onClick={() => {
            status.clear();
            saveM.mutate();
          }}
        >
          {saveM.isPending ? "Saving..." : "Save feed"}
        </button>
        {patchError ? (
          <span className="text-sm text-danger" role="alert">{patchError}</span>
        ) : (
          <StatusMessage msg={status.msg} />
        )}
      </div>

      <FeedAccess feed={feed} />

      <div className="flex flex-wrap items-center gap-3 pt-2 border-t border-line">
        <button type="button" className="btn-ghost btn-danger" onClick={recreate} disabled={recreateM.isPending}>
          {recreateM.isPending ? "Recreating..." : "Recreate feed"}
        </button>
        <span className="text-xs text-mute">
          Gives the feed and every episode new IDs. Use it to push reprocessed audio to apps that
          cache by ID.
        </span>
      </div>

      <DeleteFeed feed={feed} onDeleted={onDeleted} />
    </div>
  );
}

const ARTWORK_SOURCE_LABEL: Record<ArtworkSource, string> = {
  upload: "Uploaded image",
  url: "Artwork URL",
  default_feed_upload: "Default feed's uploaded image",
  default_feed_url: "Default feed's artwork URL",
  builtin: "Fallback cover",
};

// Preview of the image the feed uses, plus upload and remove for the feed's own file.
function FeedArtwork({ feed }: { feed: Feed }) {
  const invalidate = useInvalidateFeedData();
  const status = useStatusMessage();
  const uploadM = useMutation({
    mutationFn: (file: File) => {
      const fd = new FormData();
      fd.append("file", file);
      return postForm<Feed>(`/api/v1/feeds/${feed.id}/artwork`, fd);
    },
    onSuccess: () => {
      status.succeed("Image uploaded");
      invalidate();
    },
    onError: status.fail("Upload failed"),
  });
  const removeM = useMutation({
    mutationFn: () => api<Feed>(`/api/v1/feeds/${feed.id}/artwork`, { method: "DELETE" }),
    onSuccess: () => {
      status.succeed("Image removed");
      invalidate();
    },
    onError: status.fail("Could not remove the image"),
  });
  const busy = uploadM.isPending || removeM.isPending;
  return (
    <div className="space-y-2">
      <h4 className="text-sm font-bold">Artwork</h4>
      <ArtworkPreview
        src={feed.artwork_image_url}
        label={`In use: ${ARTWORK_SOURCE_LABEL[feed.artwork_source]}`}
      />
      <div className="flex flex-wrap items-center gap-3">
        <label className="btn-ghost cursor-pointer" aria-disabled={busy}>
          {uploadM.isPending ? "Uploading..." : "Upload image"}
          <input
            type="file"
            accept="image/jpeg,image/png"
            className="sr-only"
            disabled={busy}
            onChange={(e) => {
              const file = e.target.files?.[0];
              if (file) {
                status.clear();
                uploadM.mutate(file);
              }
              e.target.value = "";
            }}
          />
        </label>
        {feed.artwork_uploaded && (
          <button
            type="button"
            className="btn-ghost btn-danger"
            disabled={busy}
            onClick={() => {
              status.clear();
              removeM.mutate();
            }}
          >
            {removeM.isPending ? "Removing..." : "Remove uploaded image"}
          </button>
        )}
        <StatusMessage msg={status.msg} />
      </div>
      <p className="text-xs text-mute">
        JPEG or PNG, at least 600 px on each side. It is cropped to a square.
      </p>
    </div>
  );
}

function FeedUrlRow({ feed }: { feed: Feed }) {
  return (
    <div className="flex flex-wrap items-center gap-2">
      <span className="text-xs text-mute flex-1 min-w-0 truncate" title={feed.feed_url}>
        {feed.feed_url}
      </span>
      <FeedUrlActions title={feed.title} url={feed.feed_url} remoteUrl={feed.remote_feed_url} />
    </div>
  );
}

// Authenticated feeds, per feed: a key required on feed and media URLs.
function FeedAccess({ feed }: { feed: Feed }) {
  const qc = useQueryClient();
  const invalidate = useInvalidateFeedData();
  const base = `/api/v1/feeds/${feed.id}/auth`;
  const culvertOn = useCulvert().data?.enabled === true;
  // The key and URL only exist while access is on, so an open feed costs no request.
  const authQ = useQuery({
    queryKey: feedAuthKey(feed.id),
    queryFn: () => api<FeedAuthStatus>(base),
    enabled: feed.auth_enabled || culvertOn,
  });
  const urlCopy = useCopy();
  const keyCopy = useCopy();
  const status = useStatusMessage();
  const refresh = (d: FeedAuthStatus) => {
    qc.setQueryData(feedAuthKey(feed.id), d);
    invalidate();
  };
  const toggleM = useMutation({
    mutationFn: (enabled: boolean) =>
      api<FeedAuthStatus>(base, { method: "PUT", body: JSON.stringify({ enabled }) }),
    onSuccess: refresh,
    onError: status.fail("Could not change access"),
  });
  const regenM = useMutation({
    mutationFn: () => api<FeedAuthStatus>(`${base}/regenerate`, { method: "POST" }),
    onSuccess: (d) => {
      refresh(d);
      status.succeed("Key rotated. Subscribe again in each app using the new URL.");
    },
    onError: status.fail("Could not rotate the key"),
  });
  const regenerate = () => {
    if (!confirm("Rotate the feed key? Every subscribed app must subscribe again with the new URL.")) return;
    status.clear();
    regenM.mutate();
  };
  const data = authQ.data;
  // The route's answer wins until the feed list refetches.
  const enabled = culvertOn || (data?.enabled ?? feed.auth_enabled);
  const copyFailed: Msg | null =
    urlCopy.failed || keyCopy.failed
      ? { ok: false, text: "Copy failed. Select the field and copy manually." }
      : null;
  return (
    <div className="space-y-3 pt-2 border-t border-line">
      <h4 className="text-sm font-bold">Access key</h4>
      <p className="text-sm text-mute">
        Require a key on this feed's URLs. When off, anyone with the URL can subscribe.
      </p>
      <div className="flex items-center justify-between gap-3 py-1">
        <label className="label mb-0" htmlFor={`fe-${feed.id}-auth`}>
          Require a key
        </label>
        <Toggle
          id={`fe-${feed.id}-auth`}
          label={`Require a key for ${feed.title}`}
          checked={enabled}
          disabled={culvertOn || authQ.isLoading || toggleM.isPending}
          onChange={(on) => {
            status.clear();
            toggleM.mutate(on);
          }}
        />
      </div>
      {culvertOn && (
        <p className="text-sm text-mute">Culvert is on, so every feed requires a key.</p>
      )}
      {enabled && (
        <p className="text-sm text-danger">
          Subscribe again using the URL below. Apps with the old URL cannot reach the feed.
        </p>
      )}
      {enabled && data?.keyed_feed_url && (
        <CopyRow
          label={`Feed URL for ${feed.title}`}
          value={data.keyed_feed_url}
          copied={urlCopy.copied}
          onCopy={() => urlCopy.copy(data.keyed_feed_url!)}
        />
      )}
      {enabled && data?.key && (
        <CopyRow
          label={`Key for ${feed.title}`}
          value={data.key}
          copied={keyCopy.copied}
          onCopy={() => keyCopy.copy(data.key!)}
        />
      )}
      <StatusMessage msg={status.msg ?? copyFailed} />
      {enabled && (
        <button className="btn-ghost btn-danger" onClick={regenerate} disabled={regenM.isPending}>
          {regenM.isPending ? "Rotating..." : "Regenerate key"}
        </button>
      )}
    </div>
  );
}

function DeleteFeed({ feed, onDeleted }: { feed: Feed; onDeleted: () => void }) {
  const invalidate = useInvalidateFeedData();
  const [typed, setTyped] = useState("");
  const status = useStatusMessage();
  const deleteM = useMutation({
    mutationFn: () => api(`/api/v1/feeds/${feed.id}?confirm=true`, { method: "DELETE" }),
    onSuccess: () => {
      invalidate();
      onDeleted();
    },
    onError: status.fail("Could not delete the feed"),
  });
  const inputId = `fe-${feed.id}-delete`;
  return (
    <div className="space-y-2 pt-2 border-t border-line">
      <h4 className="text-sm font-bold">Delete feed</h4>
      {feed.is_default ? (
        <p className="text-sm text-mute">The default feed cannot be deleted.</p>
      ) : (
        <>
          <p className="text-sm text-mute">
            Deletes this feed and its {feed.episode_count} episode{feed.episode_count === 1 ? "" : "s"}.
            This cannot be undone.
          </p>
          <label className="label" htmlFor={inputId}>
            Type "{feed.title}" to confirm
          </label>
          <input
            id={inputId}
            className="field"
            autoComplete="off"
            value={typed}
            onChange={(e) => setTyped(e.target.value)}
          />
        </>
      )}
      <StatusMessage msg={status.msg} as="p" />
      <button
        type="button"
        className="btn-ghost btn-danger"
        disabled={feed.is_default || typed.trim() !== feed.title || deleteM.isPending}
        title={feed.is_default ? "The default feed cannot be deleted" : undefined}
        onClick={() => {
          status.clear();
          deleteM.mutate();
        }}
      >
        {deleteM.isPending ? "Deleting..." : "Delete feed and episodes"}
      </button>
    </div>
  );
}
