// SPDX-License-Identifier: Apache-2.0
import { describe, expect, it } from "vitest";
import { type ArchNode, linkSubviews } from "../src/views";

const node = (tag: string, attrs: Record<string, unknown> = {}, children: ArchNode[] = []): ArchNode => ({ tag, attrs, children });

describe("linkSubviews", () => {
  it("puts the views that fields name among their children, each one object", () => {
    const inPlace = node("list", {}, [node("field", { name: "pages" })]);
    const books = node("field", { name: "book_ids", views: { form: "books.book_form" } }, [inPlace]);
    const shelves = node("field", { name: "child_ids", views: { list: "books.shelf/list", form: "books.shelf/form", kanban: "gone" } });
    const old = node("field", { name: "old_ids", views: { form: "books.book_form" } });
    const form = node("form", {}, [node("sheet", {}, [books, shelves, old])]);
    const papers = node("field", { name: "paper_ids", views: { list: "books.paper/list" } });
    const bookForm = node("form", {}, [papers]);
    const shelfList = node("list");
    const paperList = node("list");
    linkSubviews({
      views: { form: { id: 1, model: "books.shelf", arch: form } },
      subviews: {
        "books.book_form": { id: 2, model: "books.book", arch: bookForm },
        "books.shelf/list": { id: 3, model: "books.shelf", arch: shelfList },
        "books.paper/list": { id: null, model: "books.paper", arch: paperList },
      },
      models: {},
    });
    expect(books.children).toEqual([inPlace, bookForm]);
    expect(shelves.children[0]).toBe(shelfList);
    expect(shelves.children[1]).toBe(form); // the form that was asked for: lines of its own model
    expect(shelves.children).toHaveLength(2);
    expect(old.children[0]).toBe(books.children[1]);
    expect(papers.children).toEqual([paperList]);
  });
});
