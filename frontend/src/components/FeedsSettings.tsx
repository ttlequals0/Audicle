import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, Feed, FeedAuthStatus, FeedPatch } from "../lib/api";
import { errorMessage, FEEDS_KEY, FEED_RULES_KEY, useFeeds } from "../lib/feeds";
import { useUnsavedChanges } from "../lib/useUnsavedChanges";
import ArtworkPreview from "./ArtworkPreview";
import CopyRow from "./CopyRow";
import FeedUrlActions from "./FeedUrlActions";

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

interface Msg {
  text: string;
  ok: boolean;
}

function StatusMsg({ msg }: { msg: Msg | null }) {
  if (!msg) return null;
  return (
    <span className={`text-sm ${msg.ok ? "text-accent" : "text-danger"}`} role={msg.ok ? "status" : "alert"}>
      {msg.text}
    </span>
  );
}

export default function FeedsWidget() {
  const feedsQ = useFeeds();
  const [openId, setOpenId] = useState<string | null>(null);
  const feeds = feedsQ.data ?? [];
  const defaultFeed = feeds.find((f) => f.is_default);

  return (
    <div className="space-y-3">
      <p className="text-mute text-xs">
        Each feed is its own podcast with its own address and access key. A feed uses the default
        feed's value for any field you leave unset.
      </p>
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
              <div className="text-sm font-bold truncate">
                {feed.title}
                {feed.is_default && <span className="format-badge ml-2 normal-case">Default</span>}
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
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);
  const [title, setTitle] = useState("");
  const [msg, setMsg] = useState<string | null>(null);
  useUnsavedChanges(title.trim() !== "");
  const createM = useMutation({
    mutationFn: () =>
      api<Feed>("/api/v1/feeds", { method: "POST", body: JSON.stringify({ title: title.trim() }) }),
    onSuccess: (created) => {
      qc.invalidateQueries({ queryKey: FEEDS_KEY });
      setTitle("");
      setMsg(null);
      setOpen(false);
      onCreated(created.id);
    },
    onError: (e) => setMsg(errorMessage(e, "Could not create the feed")),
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
      {msg && <p className="text-danger text-sm" role="alert">{msg}</p>}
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
            setMsg(null);
          }}
        >
          Cancel
        </button>
      </div>
    </form>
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
  const qc = useQueryClient();
  const [base, setBase] = useState(feed);
  const [draft, setDraft] = useState(() => initDraft(feed));
  const [msg, setMsg] = useState<Msg | null>(null);
  const { patch, error: patchError } = buildPatch(base, draft);
  const dirty = Object.keys(patch).length > 0;
  useUnsavedChanges(dirty);
  // A failed save's message describes the old draft; drop it once the draft changes.
  useEffect(() => setMsg((m) => (m && !m.ok ? null : m)), [draft]);

  const setField = (key: FieldKey, next: FieldState) =>
    setDraft((d) => ({ ...d, fields: { ...d.fields, [key]: next } }));
  const fallback = (key: FieldKey) => String(defaultFeed?.[key] ?? "");

  const saveM = useMutation({
    mutationFn: () =>
      api<Feed>(`/api/v1/feeds/${feed.id}`, { method: "PATCH", body: JSON.stringify(patch) }),
    onSuccess: (saved) => {
      setMsg({
        ok: true,
        text:
          saved.slug !== base.slug
            ? "Saved. The feed address changed, so subscribers must subscribe again."
            : "Saved",
      });
      setBase(saved);
      setDraft(initDraft(saved));
      qc.invalidateQueries({ queryKey: FEEDS_KEY });
      qc.invalidateQueries({ queryKey: ["settings"] });
      qc.invalidateQueries({ queryKey: FEED_RULES_KEY });
      qc.invalidateQueries({ queryKey: ["episodes"] });
    },
    onError: (e) => setMsg({ ok: false, text: errorMessage(e, "Save failed") }),
  });

  const recreateM = useMutation({
    mutationFn: () =>
      api(`/api/v1/feeds/${feed.id}/recreate?confirm=true`, { method: "POST" }),
    onSuccess: () => {
      setMsg({ ok: true, text: "Feed recreated. Subscribers will download its episodes again." });
      qc.invalidateQueries({ queryKey: FEEDS_KEY });
      qc.invalidateQueries({ queryKey: ["episodes"] });
    },
    onError: (e) => setMsg({ ok: false, text: errorMessage(e, "Recreate failed") }),
  });
  const recreate = () => {
    if (
      confirm(
        `Recreate "${feed.title}"? Its podcast ID and every episode ID change, so all subscribers download everything again.`
      )
    ) {
      setMsg(null);
      recreateM.mutate();
    }
  };

  const resetButton = (key: FieldKey, label: string) =>
    !feed.is_default && !draft.fields[key].inherit ? (
      <button
        type="button"
        className="text-xs text-mute hover:text-fg underline"
        aria-label={`Use the default feed's ${label.toLowerCase()}`}
        onClick={() => setField(key, { value: "", inherit: true })}
      >
        Use default
      </button>
    ) : null;
  const inheritNote = (key: FieldKey) =>
    draft.fields[key].inherit ? (
      <span className="text-xs text-mute">Following the default feed</span>
    ) : null;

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
        return (
          <div key={key}>
            <div className="flex items-center justify-between gap-2">
              <label className="label" htmlFor={`fe-${feed.id}-${key}`}>
                {label}
              </label>
              {resetButton(key, label)}
            </div>
            <input
              id={`fe-${feed.id}-${key}`}
              className="field"
              value={st.value}
              placeholder={st.inherit ? fallback(key) : undefined}
              onChange={(e) => setField(key, { value: e.target.value, inherit: false })}
            />
            {inheritNote(key)}
            {key === "artwork_url" && (
              <ArtworkPreview value={st.inherit ? fallback(key) : st.value} />
            )}
          </div>
        );
      })}
      <div>
        <div className="flex items-center justify-between gap-3 py-1">
          <label className="label mb-0" htmlFor={`fe-${feed.id}-explicit`}>
            Explicit content
          </label>
          <div className="flex items-center gap-3">
            {resetButton("explicit", "Explicit content")}
            <button
              type="button"
              id={`fe-${feed.id}-explicit`}
              role="switch"
              aria-checked={explicitOn}
              aria-label="Explicit content"
              className="toggle"
              onClick={() => setField("explicit", { value: String(!explicitOn), inherit: false })}
            />
          </div>
        </div>
        {inheritNote("explicit")}
      </div>
      <div>
        <div className="flex items-center justify-between gap-2">
          <label className="label" htmlFor={`fe-${feed.id}-retention`}>
            Episode retention (days)
          </label>
          {resetButton("retention_days", "Episode retention")}
        </div>
        <input
          id={`fe-${feed.id}-retention`}
          className="field w-36"
          type="number"
          min={0}
          value={retention.value}
          placeholder={retention.inherit ? fallback("retention_days") : undefined}
          onChange={(e) => setField("retention_days", { value: e.target.value, inherit: false })}
        />
        {inheritNote("retention_days")}
      </div>

      <div className="flex flex-wrap items-center gap-3">
        <button
          type="button"
          className="btn-primary"
          disabled={!dirty || Boolean(patchError) || saveM.isPending}
          onClick={() => {
            setMsg(null);
            saveM.mutate();
          }}
        >
          {saveM.isPending ? "Saving..." : "Save feed"}
        </button>
        {patchError ? (
          <span className="text-sm text-danger" role="alert">{patchError}</span>
        ) : (
          <StatusMsg msg={msg} />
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

function FeedUrlRow({ feed }: { feed: Feed }) {
  return (
    <div className="flex flex-wrap items-center gap-2">
      <span className="text-xs text-mute flex-1 min-w-0 truncate" title={feed.feed_url}>
        {feed.feed_url}
      </span>
      <FeedUrlActions title={feed.title} url={feed.feed_url} />
    </div>
  );
}

// Authenticated feeds, per feed: a key required on feed and media URLs.
function FeedAccess({ feed }: { feed: Feed }) {
  const qc = useQueryClient();
  const base = `/api/v1/feeds/${feed.id}/auth`;
  const authQ = useQuery({
    queryKey: ["feed-auth", feed.id],
    queryFn: () => api<FeedAuthStatus>(base),
  });
  const [copied, setCopied] = useState<string | null>(null);
  const [msg, setMsg] = useState<Msg | null>(null);
  const refresh = (d: FeedAuthStatus) => {
    qc.setQueryData(["feed-auth", feed.id], d);
    qc.invalidateQueries({ queryKey: FEEDS_KEY });
    qc.invalidateQueries({ queryKey: ["settings"] });
  };
  const toggleM = useMutation({
    mutationFn: (enabled: boolean) =>
      api<FeedAuthStatus>(base, { method: "PUT", body: JSON.stringify({ enabled }) }),
    onSuccess: refresh,
    onError: (e) => setMsg({ ok: false, text: errorMessage(e, "Could not change access") }),
  });
  const regenM = useMutation({
    mutationFn: () => api<FeedAuthStatus>(`${base}/regenerate`, { method: "POST" }),
    onSuccess: (d) => {
      refresh(d);
      setMsg({ ok: true, text: "Key rotated. Subscribe again in each app using the new URL." });
    },
    onError: (e) => setMsg({ ok: false, text: errorMessage(e, "Could not rotate the key") }),
  });
  const copy = async (field: string, value: string) => {
    try {
      await navigator.clipboard.writeText(value);
      setCopied(field);
      setTimeout(() => setCopied((c) => (c === field ? null : c)), 1500);
    } catch {
      setMsg({ ok: false, text: "Copy failed. Select the field and copy manually." });
    }
  };
  const regenerate = () => {
    if (!confirm("Rotate the feed key? Every subscribed app must subscribe again with the new URL.")) return;
    setMsg(null);
    regenM.mutate();
  };
  const data = authQ.data;
  const enabled = Boolean(data?.enabled);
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
        <button
          type="button"
          id={`fe-${feed.id}-auth`}
          role="switch"
          aria-checked={enabled}
          aria-label={`Require a key for ${feed.title}`}
          className="toggle"
          disabled={authQ.isLoading || toggleM.isPending}
          onClick={() => {
            setMsg(null);
            toggleM.mutate(!enabled);
          }}
        />
      </div>
      {enabled && (
        <p className="text-sm text-danger">
          Subscribe again using the URL below. Apps with the old URL cannot reach the feed.
        </p>
      )}
      {enabled && data?.keyed_feed_url && (
        <CopyRow
          label={`Feed URL for ${feed.title}`}
          value={data.keyed_feed_url}
          copied={copied === "url"}
          onCopy={() => copy("url", data.keyed_feed_url!)}
        />
      )}
      {enabled && data?.key && (
        <CopyRow
          label={`Key for ${feed.title}`}
          value={data.key}
          copied={copied === "key"}
          onCopy={() => copy("key", data.key!)}
        />
      )}
      <StatusMsg msg={msg} />
      {enabled && (
        <button className="btn-ghost btn-danger" onClick={regenerate} disabled={regenM.isPending}>
          {regenM.isPending ? "Rotating..." : "Regenerate key"}
        </button>
      )}
    </div>
  );
}

function DeleteFeed({ feed, onDeleted }: { feed: Feed; onDeleted: () => void }) {
  const qc = useQueryClient();
  const [typed, setTyped] = useState("");
  const [msg, setMsg] = useState<string | null>(null);
  const deleteM = useMutation({
    mutationFn: () => api(`/api/v1/feeds/${feed.id}?confirm=true`, { method: "DELETE" }),
    onSuccess: () => {
      for (const key of [FEEDS_KEY, FEED_RULES_KEY, ["episodes"], ["jobs"], ["books"], ["settings"]]) {
        qc.invalidateQueries({ queryKey: key });
      }
      onDeleted();
    },
    onError: (e) => setMsg(errorMessage(e, "Could not delete the feed")),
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
      {msg && <p className="text-sm text-danger" role="alert">{msg}</p>}
      <button
        type="button"
        className="btn-ghost btn-danger"
        disabled={feed.is_default || typed.trim() !== feed.title || deleteM.isPending}
        title={feed.is_default ? "The default feed cannot be deleted" : undefined}
        onClick={() => {
          setMsg(null);
          deleteM.mutate();
        }}
      >
        {deleteM.isPending ? "Deleting..." : "Delete feed and episodes"}
      </button>
    </div>
  );
}
