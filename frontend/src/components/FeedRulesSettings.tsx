import { useRef, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { api, FeedRule } from "../lib/api";
import { FEED_RULES_KEY, useFeedRules, useFeeds } from "../lib/feeds";
import { useUnsavedChanges } from "../lib/useUnsavedChanges";
import StatusMessage, { useStatusMessage } from "./StatusMessage";

interface Row {
  id: number;
  host: string;
  feedId: string;
}

const NO_RULES: FeedRule[] = [];
const ruleContent = (rules: FeedRule[]) => JSON.stringify(rules.map((r) => [r.host, r.feed.id]));
const rowContent = (rows: Row[]) => JSON.stringify(rows.map((r) => [r.host.trim(), r.feedId]));

export default function FeedRulesWidget() {
  const qc = useQueryClient();
  const feedsQ = useFeeds();
  const rulesQ = useFeedRules();
  const feeds = feedsQ.data ?? [];
  const serverRules = rulesQ.data ?? NO_RULES;
  const serverContent = ruleContent(serverRules);
  const nextId = useRef(0);
  const toRows = (rules: FeedRule[]): Row[] =>
    rules.map((r) => ({ id: nextId.current++, host: r.host, feedId: r.feed.id }));
  const [rows, setRows] = useState(() => toRows(serverRules));
  const [seen, setSeen] = useState(serverContent);
  const status = useStatusMessage();

  // Dirty is rows against the server's rules. A refetch that changes them (a deleted
  // feed drops its rules) replaces the rows only while they are clean, so it never
  // clobbers unsaved edits.
  const dirty = rowContent(rows) !== serverContent;
  if (seen !== serverContent) {
    setSeen(serverContent);
    if (rowContent(rows) === seen) setRows(toRows(serverRules));
  }
  useUnsavedChanges(dirty);

  const saveM = useMutation({
    mutationFn: async () => {
      const sent = rows.filter((r) => r.host.trim());
      const res = await api<{ rules: FeedRule[] }>("/api/v1/feed-rules", {
        method: "PUT",
        body: JSON.stringify({ rules: sent.map((r) => ({ host: r.host.trim(), feed: r.feedId })) }),
      });
      return res.rules;
    },
    onSuccess: (rules) => {
      qc.setQueryData(FEED_RULES_KEY, rules);
      setRows(toRows(rules));
      status.succeed("Saved");
    },
    onError: status.fail("Save failed"),
  });

  const patch = (id: number, p: Partial<Row>) =>
    setRows((rs) => rs.map((r) => (r.id === id ? { ...r, ...p } : r)));

  return (
    <div className="space-y-3">
      <p className="text-mute text-xs">
        Articles from a website go to the feed you pick. A rule matches the host and its
        subdomains; the longest match wins. Rules apply to new submissions only and never move
        existing episodes.
      </p>
      {rulesQ.isError && (
        <div className="text-danger text-sm" role="alert">
          <p>Feed rules could not be loaded.</p>
          <button className="btn-ghost mt-2" onClick={() => rulesQ.refetch()}>
            Retry
          </button>
        </div>
      )}
      {rows.map((row, i) => (
        <div key={row.id} className="rule-card flex flex-wrap items-center gap-2">
          <input
            className="field flex-1 min-w-[10rem]"
            placeholder="example.com"
            aria-label={`Host for rule ${i + 1}`}
            value={row.host}
            onChange={(e) => patch(row.id, { host: e.target.value })}
          />
          <select
            className="field w-full sm:w-56"
            aria-label={`Feed for rule ${i + 1}`}
            value={row.feedId}
            onChange={(e) => patch(row.id, { feedId: e.target.value })}
          >
            {feeds.map((f) => (
              <option key={f.id} value={f.id}>
                {f.title}
              </option>
            ))}
          </select>
          <button
            type="button"
            className="btn-ghost btn-danger"
            aria-label={`Remove rule for ${row.host.trim() || `row ${i + 1}`}`}
            onClick={() => setRows((rs) => rs.filter((r) => r.id !== row.id))}
          >
            Remove
          </button>
        </div>
      ))}
      {rows.length === 0 && rulesQ.isSuccess && (
        <p className="text-mute text-sm">No rules. New articles go to the default feed.</p>
      )}
      <div className="flex flex-wrap items-center gap-3">
        <button
          type="button"
          className="btn-ghost"
          disabled={feeds.length === 0}
          onClick={() =>
            setRows((rs) => [
              ...rs,
              { id: nextId.current++, host: "", feedId: feeds.find((f) => f.is_default)?.id ?? feeds[0].id },
            ])
          }
        >
          Add rule
        </button>
        <button
          type="button"
          className="btn-primary"
          disabled={!dirty || saveM.isPending}
          onClick={() => {
            status.clear();
            saveM.mutate();
          }}
        >
          {saveM.isPending ? "Saving..." : "Save rules"}
        </button>
        <StatusMessage msg={status.msg} />
      </div>
    </div>
  );
}
