// SPDX-License-Identifier: Apache-2.0
/** Puts the chat into the client: its screen, and the button on every record's form. */

import { t } from "@modora/i18n";
import { type FormToolProps, registry } from "@modora/core";
import { Button, ChatIcon } from "@modora/ui";
import { lazy } from "react";
import { CallCheck } from "./call/check";
import { useDiscuss } from "./live";
import { setPanel } from "./store";

function DiscussTool({ model, id, label }: FormToolProps) {
  // settings and logs are no matter to talk about
  if (!useDiscuss() || /^(sys|discuss)\./.test(model)) return null;
  return (
    <Button variant="quiet" icon={ChatIcon} title={t("Talk about this record")} onClick={() => setPanel({ open: true, room: null, record: { model, id, label } })}>
      {t("Discuss")}
    </Button>
  );
}

registry.screens.add("discuss", lazy(() => import("./screen")));
registry.formTools.add("discuss", DiscussTool);
registry.fields.add("call_check", CallCheck);

export { closeChat, DiscussButton, DiscussLive, DiscussPanel, openChat, useChatCount, useDiscussOpen } from "./live";
