// SPDX-License-Identifier: Apache-2.0
/** Banners (PLAN P16.9): announced, with actions, leave by themselves but wait under the
 * pointer, and never cover the field being edited. */
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { useEffect } from "react";
import { afterEach, describe, expect, test, vi } from "vitest";
import { BannerProvider, type BannerOptions, useBanner } from "../src";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

function Show({ banner }: { banner: BannerOptions }) {
  const api = useBanner();
  useEffect(() => {
    api.show(banner);
  }, [api, banner]);
  return <input aria-label="Field" />;
}

describe("BannerProvider", () => {
  test("announced in a live region, with actions; leaves by itself, waits while hovered", () => {
    vi.useFakeTimers();
    const open = vi.fn();
    render(
      <BannerProvider>
        <Show banner={{ title: "Ann mentioned you", body: "Look at this", actions: [{ label: "Open", onClick: open }] }} />
      </BannerProvider>,
    );
    const news = screen.getByRole("region", { name: "News" });
    expect(news.getAttribute("aria-live")).toBe("polite");
    const banner = screen.getByRole("article", { name: "Ann mentioned you" });
    expect(banner.textContent).toContain("Look at this");

    fireEvent.pointerEnter(banner);
    fireEvent.pointerMove(banner);
    act(() => vi.advanceTimersByTime(20_000));
    expect(screen.queryByRole("article")).not.toBeNull();
    fireEvent.pointerLeave(banner);
    act(() => vi.advanceTimersByTime(7_000));
    act(() => vi.advanceTimersByTime(400));
    expect(screen.queryByRole("article")).toBeNull();
  });

  test("leaves although it came under a pointer at rest", () => {
    vi.useFakeTimers();
    render(
      <BannerProvider>
        <Show banner={{ title: "Ann mentioned you" }} />
      </BannerProvider>,
    );
    // browsers say "enter" when something appears under the pointer, but not "move"
    fireEvent.pointerEnter(screen.getByRole("article"));
    act(() => vi.advanceTimersByTime(7_000));
    act(() => vi.advanceTimersByTime(400));
    expect(screen.queryByRole("article")).toBeNull();
  });

  test("an action runs and closes the banner", () => {
    vi.useFakeTimers();
    const open = vi.fn();
    render(
      <BannerProvider>
        <Show banner={{ title: "Assigned", actions: [{ label: "Open", onClick: open }] }} />
      </BannerProvider>,
    );
    fireEvent.click(screen.getByRole("button", { name: "Open" }));
    expect(open).toHaveBeenCalledOnce();
    act(() => vi.advanceTimersByTime(400));
    expect(screen.queryByRole("article")).toBeNull();
  });

  test("moves to the bottom while a field it would cover is being edited", () => {
    render(
      <BannerProvider>
        <Show banner={{ title: "News" }} />
      </BannerProvider>,
    );
    const stack = screen.getByRole("region", { name: "News" });
    const field = screen.getByRole("textbox", { name: "Field" });
    // the banners stand at the top right; the field sits right under them
    vi.spyOn(stack, "getBoundingClientRect").mockReturnValue(new DOMRect(600, 72, 380, 90));
    vi.spyOn(field, "getBoundingClientRect").mockReturnValue(new DOMRect(700, 100, 200, 40));
    act(() => field.focus());
    expect(stack.classList.contains("md-banners-low")).toBe(true);
    act(() => field.blur());
    expect(stack.classList.contains("md-banners-low")).toBe(false);
  });

  test("stays at the top while a field elsewhere is edited", () => {
    render(
      <BannerProvider>
        <Show banner={{ title: "News" }} />
      </BannerProvider>,
    );
    const stack = screen.getByRole("region", { name: "News" });
    const field = screen.getByRole("textbox", { name: "Field" });
    vi.spyOn(stack, "getBoundingClientRect").mockReturnValue(new DOMRect(600, 72, 380, 90));
    vi.spyOn(field, "getBoundingClientRect").mockReturnValue(new DOMRect(40, 400, 200, 40));
    act(() => field.focus());
    expect(stack.classList.contains("md-banners-low")).toBe(false);
  });
});
