// SPDX-License-Identifier: Apache-2.0
import { t } from "@modora/i18n";
import { Popover, TextInput } from "@modora/ui";
import { type ReactNode, useState } from "react";
import { EMOJI } from "./emoji";

/** A small choice of emoji, found by a word. */
export function EmojiPicker({ open, onOpenChange, onPick, trigger }: { open: boolean; onOpenChange: (open: boolean) => void; onPick: (emoji: string) => void; trigger: ReactNode }) {
  const [text, setText] = useState("");
  const words = text.toLowerCase().trim();
  const found = EMOJI.filter(([, names]) => names.includes(words));
  const choose = (emoji: string) => {
    onOpenChange(false);
    setText("");
    onPick(emoji);
  };
  return (
    <Popover open={open} onOpenChange={onOpenChange} trigger={trigger} label={t("Emoji")} align="end" side="top" className="md-emoji">
      <TextInput
        block
        aria-label={t("Find an emoji")}
        placeholder={t("Find an emoji")}
        value={text}
        onChange={(event) => setText(event.target.value)}
        onKeyDown={(event) => {
          if (event.key !== "Enter") return;
          event.preventDefault();
          if (found.length) choose(found[0][0]);
        }}
      />
      <div className="md-emoji-grid">
        {found.map(([emoji, names]) => (
          <button key={emoji} type="button" title={names} aria-label={names} onClick={() => choose(emoji)}>
            {emoji}
          </button>
        ))}
      </div>
      {found.length ? null : <p className="md-emoji-none">{t("None found; any emoji can be typed.")}</p>}
    </Popover>
  );
}
