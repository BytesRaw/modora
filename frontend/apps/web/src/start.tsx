// SPDX-License-Identifier: Apache-2.0
/** The client, once its language is loaded (`main.tsx`). */
import "@modora/fields"; // registers the built-in widgets
import { installErrorReporting, readStudioChoice, reportClientError } from "@modora/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BannerProvider, ConfirmProvider, ToastProvider, Wallpaper } from "@modora/ui";
import { isRtl } from "@modora/i18n";
import { DirectionProvider } from "@radix-ui/react-direction";
import { App } from "./app";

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
      <DirectionProvider dir={isRtl() ? "rtl" : "ltr"}>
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
      </DirectionProvider>
    </StrictMode>,
  );
}
