import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { registerSW } from "virtual:pwa-register";
import App from "./App";
import "./index.css";
import { purgeLegacyPlayerEntries } from "./components/AudioPlayer";
import { offerAppUpdate } from "./lib/appUpdate";

purgeLegacyPlayerEntries();

const applyUpdate = registerSW({
  immediate: true,
  onNeedRefresh() {
    offerAppUpdate(() => applyUpdate(true));
  },
  onRegisterError(error) {
    console.error("Service worker registration failed", error);
  },
});

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: 1,
      staleTime: 30_000,
    },
  },
});

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <App />
      </BrowserRouter>
    </QueryClientProvider>
  </React.StrictMode>
);
