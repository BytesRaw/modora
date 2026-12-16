// SPDX-License-Identifier: Apache-2.0
/** The confirm dialog: an alert dialog, worked by the keyboard, with its action run inside it. */
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vitest";
import { ConfirmProvider, type ConfirmOptions, SkeletonRows, useConfirm, ViewSkeleton } from "../src";

afterEach(cleanup);

function Asker({ options, onAnswer }: { options: ConfirmOptions; onAnswer: (ok: boolean) => void }) {
  const confirm = useConfirm();
  return (
    <button type="button" onClick={async () => onAnswer(await confirm(options))}>
      Ask
    </button>
  );
}

function ask(options: ConfirmOptions) {
  const answer = vi.fn();
  render(
    <ConfirmProvider>
      <Asker options={options} onAnswer={answer} />
    </ConfirmProvider>,
  );
  fireEvent.click(screen.getByRole("button", { name: "Ask" }));
  return answer;
}

describe("ConfirmDialog", () => {
  test("is an alert dialog named by its question; a danger question focuses Cancel", async () => {
    const answer = ask({ title: "Delete 3 records?", message: "This cannot be undone.", confirmLabel: "Delete", tone: "danger" });
    const dialog = await screen.findByRole("alertdialog", { name: "Delete 3 records?" });
    expect(dialog.textContent).toContain("This cannot be undone.");
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("button", { name: "Cancel" })));
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(answer).toHaveBeenCalledWith(true));
    expect(screen.queryByRole("alertdialog")).toBeNull();
  });

  test("Escape answers no; a plain question focuses its own button", async () => {
    const answer = ask({ title: "Send the quotation?", confirmLabel: "Send" });
    const dialog = await screen.findByRole("alertdialog");
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("button", { name: "Send" })));
    fireEvent.keyDown(dialog, { key: "Escape" });
    await waitFor(() => expect(answer).toHaveBeenCalledWith(false));
  });

  test("runs the action inside: a failure stays in the dialog, a success closes it", async () => {
    let fail = true;
    const action = vi.fn(async () => {
      if (fail) throw new Error("The record is used by an order.");
    });
    const answer = ask({ title: "Delete this record?", confirmLabel: "Delete", tone: "danger", action });
    await screen.findByRole("alertdialog");
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Delete" })));
    expect((await screen.findByRole("alert")).textContent).toBe("The record is used by an order.");
    expect(answer).not.toHaveBeenCalled();
    fail = false;
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Delete" })));
    await waitFor(() => expect(answer).toHaveBeenCalledWith(true));
    expect(action).toHaveBeenCalledTimes(2);
  });
});

describe("Skeletons", () => {
  test("a view's skeleton is announced once as loading, its shapes are hidden", () => {
    render(<ViewSkeleton kind="form" />);
    const status = screen.getByRole("status", { name: "Loading" });
    expect(status.getAttribute("aria-busy")).toBe("true");
    expect(status.firstElementChild?.getAttribute("aria-hidden")).toBe("true");
  });
  test("skeleton rows have a cell per column after the selection cell", () => {
    render(
      <table>
        <tbody>
          <SkeletonRows rows={2} columns={4} />
        </tbody>
      </table>,
    );
    const rows = document.querySelectorAll("tr.md-skeleton-row");
    expect(rows).toHaveLength(2);
    expect(rows[0].querySelectorAll("td")).toHaveLength(5);
  });
});
