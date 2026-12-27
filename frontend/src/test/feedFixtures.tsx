import { ReactElement } from "react";
import { render } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { Feed } from "../lib/api";

export const ref = (id: string, title: string) => ({ id, slug: id, title });

// A complete feed row; pass only the fields a test cares about.
export const feedRow = (id: string, title: string, over: Partial<Feed> = {}): Feed => ({
  ...ref(id, title),
  is_default: false,
  description: "Default description",
  author: "Default Author",
  email: "me@example.test",
  language: "en",
  category: "Technology",
  artwork_url: "",
  artwork_uploaded: false,
  artwork_source: "builtin",
  artwork_image_url: "/media/default.jpg",
  explicit: false,
  auth_enabled: false,
  retention_days: 90,
  inherited: [],
  episode_count: 0,
  feed_url: `https://feeds.test/${id}.xml`,
  remote_feed_url: null,
  created_at: "2026-01-01T00:00:00Z",
  ...over,
});

export function renderWithClient(ui: ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
}
