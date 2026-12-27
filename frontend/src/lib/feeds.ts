import { useCallback } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, ApiError, Feed, FeedRef, FeedRule } from "./api";

export const FEEDS_KEY = ["feeds"] as const;
export const FEED_RULES_KEY = ["feed-rules"] as const;
export const SETTINGS_KEY = ["settings"] as const;
export const EPISODES_KEY = ["episodes"] as const;
export const JOBS_KEY = ["jobs"] as const;
export const BOOKS_KEY = ["books"] as const;
const FEED_AUTH_KEY = ["feed-auth"] as const;
export const feedAuthKey = (feedId: string) => [...FEED_AUTH_KEY, feedId] as const;

// A feed change reaches the feed list, the rules, the settings feed URL and every
// list that shows episodes, jobs or books with a feed tag.
export function useInvalidateFeedData() {
  const qc = useQueryClient();
  return useCallback(() => {
    for (const queryKey of [FEEDS_KEY, FEED_RULES_KEY, SETTINGS_KEY, EPISODES_KEY, JOBS_KEY, BOOKS_KEY, FEED_AUTH_KEY]) {
      qc.invalidateQueries({ queryKey });
    }
  }, [qc]);
}

export function useFeeds() {
  return useQuery({
    queryKey: FEEDS_KEY,
    queryFn: () => api<Feed[]>("/api/v1/feeds"),
    staleTime: 30_000,
  });
}

export function useFeedRules() {
  return useQuery({
    queryKey: FEED_RULES_KEY,
    queryFn: async () => (await api<{ rules: FeedRule[] }>("/api/v1/feed-rules")).rules,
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

// A feed-conflict 409 carries {detail, feed}, not the usual {error, status} envelope.
export function feedConflict(e: unknown): { message: string; feed: FeedRef } | null {
  if (!(e instanceof ApiError) || !e.conflictFeed) return null;
  return {
    message: e.reason ?? `This URL already has an episode in ${e.conflictFeed.title}.`,
    feed: e.conflictFeed,
  };
}

// Server reason from either error body shape, else the fallback.
export function errorMessage(e: unknown, fallback: string): string {
  if (e instanceof ApiError) return e.reason ?? `${fallback} (HTTP ${e.status})`;
  return fallback;
}
