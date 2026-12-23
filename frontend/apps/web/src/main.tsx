// SPDX-License-Identifier: Apache-2.0
import "@modora/fields"; // registers the built-in widgets
import { installErrorReporting, readStudioChoice, reportClientError } from "@modora/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BannerProvider, ConfirmProvider, ToastProvider, Wallpaper } from "@modora/ui";
import { App } from "./app";
import "@modora/ui/src/styles/index.css";
import { applyGlass, applyTheme, storedGlass, storedTheme } from "./theme";

// before the first paint, so a dark theme does not flash light
applyTheme(storedTheme());
applyGlass(storedGlass());
readStudioChoice(); // `?studio=off`: screens without the changes made in the studio
installErrorReporting(); // browser errors go to the server log

const client = new QueryClient({
  defaultOptions: { queries: { retry: false, refetchOnWindowFocus: false, staleTime: 5_000 } },
});

const root = document.getElementById("root");
if (root) {
  // React's own handlers print to the console; these do so too, and tell the server
  const onRenderError = (error: unknown, info: { componentStack?: string }) => {
    console.error(error);
    reportClientError("render", error, info.componentStack ?? "");
  };
  createRoot(root, { onUncaughtError: onRenderError, onCaughtError: onRenderError }).render(
    <StrictMode>
      <QueryClientProvider client={client}>
        <ToastProvider>
          <BannerProvider>
            <ConfirmProvider>
              <Wallpaper />
              <App />
            </ConfirmProvider>
          </BannerProvider>
        </ToastProvider>
      </QueryClientProvider>
    </StrictMode>,
  );
}
