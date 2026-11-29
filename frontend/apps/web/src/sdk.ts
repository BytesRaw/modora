// SPDX-License-Identifier: Apache-2.0
/**
 * `@modora/web`: what addon widgets import (ARCHITECTURE §10).
 *
 *     import { registry, type FieldProps } from "@modora/web";
 *     registry.fields.add("stock_badge", StockBadge);
 */
export { call, type FieldInfo, jsonRequest, Registry, RpcError, registry, useSession } from "@modora/core";
export { evalAttr, evalFlag, evaluate } from "@modora/expr";
export { type FieldProps, formatNumber, formatValue, type RecordData, selectionLabel, widgetFor } from "@modora/fields";
