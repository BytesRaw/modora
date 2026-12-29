// SPDX-License-Identifier: Apache-2.0
/**
 * `@modora/web`: what addon widgets import (ARCHITECTURE §10).
 *
 *     import { registry, type FieldProps } from "@modora/web";
 *     registry.fields.add("stock_badge", StockBadge);
 *
 * The component library (`@modora/ui`) comes along, so a widget looks like the rest of the
 * client: `import { Button, StatusPill } from "@modora/web";`.
 */
export { call, type FieldInfo, jsonRequest, Registry, RpcError, registry, useSession } from "@modora/core";
export { currentLanguage, isRtl, locale, plural, rich, t } from "@modora/i18n";
export { evalAttr, evalFlag, evaluate } from "@modora/expr";
export { type FieldProps, formatNumber, formatValue, type RecordData, selectionLabel, widgetFor } from "@modora/fields";
export * from "@modora/ui";
