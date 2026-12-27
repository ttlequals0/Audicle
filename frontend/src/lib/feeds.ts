import { useQuery } from "@tanstack/react-query";
import { api, Feed, FeedRef, FeedRule } from "./api";

export const FEEDS_KEY = ["feeds"] as const;
export const FEED_RULES_KEY = ["feed-rules"] as const;

export function useFeeds() {
  return useQuery({
    queryKey: FEEDS_KEY,
    queryFn: async () => {
      const feeds = await api<Feed[]>("/api/v1/feeds");
      return Array.isArray(feeds) ? feeds : [];
    },
    staleTime: 30_000,
  });
}

export function useFeedRules() {
  return useQuery({
    queryKey: FEED_RULES_KEY,
    queryFn: async () => (await api<{ rules?: FeedRule[] }>("/api/v1/feed-rules"))?.rules ?? [],
    staleTime: 30_000,
  });
}

// Hostname of a typed URL, lowercased; null until it parses as http(s).
export function urlHost(url: string): string | null {
  try {
    const u = new URL(url.trim());
    return u.protocol === "http:" || u.protocol === "https:" ? u.hostname.toLowerCase() : null;
  } catch {
    return null;
  }
}

// Mirrors the server: a rule matches the exact host or a parent domain, longest host wins.
export function matchRule(host: string | null, rules: FeedRule[]): FeedRef | null {
  if (!host) return null;
  let best: FeedRule | null = null;
  for (const rule of rules) {
    const h = rule.host.toLowerCase();
    if ((host === h || host.endsWith(`.${h}`)) && (!best || h.length > best.host.length)) {
      best = rule;
    }
  }
  return best?.feed ?? null;
}

interface ErrorLike {
  status?: number;
  detail?: unknown;
}

// The 409 body for a URL already published in another feed is {detail, feed},
// not the usual {error, status} envelope.
export function feedConflict(e: unknown): { message: string; feed: FeedRef } | null {
  const err = e as ErrorLike;
  if (err?.status !== 409 || typeof err.detail !== "object" || !err.detail) return null;
  const body = err.detail as { detail?: unknown; feed?: FeedRef };
  if (!body.feed || typeof body.feed.title !== "string") return null;
  const message =
    typeof body.detail === "string" ? body.detail : `This URL already has an episode in ${body.feed.title}.`;
  return { message, feed: body.feed };
}

// Server reason from either error body shape, else the fallback.
export function errorMessage(e: unknown, fallback: string): string {
  const err = e as ErrorLike;
  const d = err?.detail;
  if (typeof d === "string" && d && !d.startsWith("<")) return d;
  if (d && typeof d === "object") {
    const body = d as { error?: unknown; detail?: unknown };
    if (typeof body.error === "string" && body.error) return body.error;
    if (typeof body.detail === "string" && body.detail) return body.detail;
  }
  return err?.status ? `${fallback} (HTTP ${err.status})` : fallback;
}
