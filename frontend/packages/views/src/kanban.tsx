// SPDX-License-Identifier: Apache-2.0
/** The kanban view interpreter: cards from the view's nodes, in columns when grouped. */

import { type ArchNode, call, type Fields, useSession, today } from "@modora/core";
import { evalFlag, type Scope } from "@modora/expr";
import { formatValue, normalize } from "@modora/fields";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { type ReactNode, useMemo, useState } from "react";
import { readSpec } from "./arch";
import { Field } from "./field";

type Values = Record<string, any>;

export interface KanbanViewProps {
  model: string;
  arch: ArchNode;
  fields: Fields;
  models: Record<string, Fields>;
  domain: unknown[];
  context: Record<string, unknown>;
  groupBy: string[];
  onOpen: (id: number, ids: number[]) => void;
}

function Card({ record, props, scope }: { record: Values; props: KanbanViewProps; scope: Scope }) {
  const render = (node: ArchNode, key: number): ReactNode => {
    if (evalFlag(node.attrs.invisible, scope)) return null;
    if (node.tag === "field") {
      return (
        <div key={key} className="md-card-field" data-name={node.attrs.name}>
          <Field node={node} model={props.model} id={record.id} values={record} fields={props.fields} models={props.models} scope={scope} mode="kanban" readonly />
        </div>
      );
    }
    if (node.tag === "button") {
      return (
        <button
          key={key}
          type="button"
          className={`md-button ${node.attrs.class ?? ""}`}
          onClick={async (event) => {
            event.stopPropagation();
            if (node.attrs.type !== "action") {
              await call(props.model, node.attrs.name, { ids: [record.id], context: props.context });
            }
          }}
        >
          {node.attrs.string ?? node.attrs.name}
        </button>
      );
    }
    if (node.tag === "separator") return <hr key={key} />;
    return (
      <div key={key} className={node.attrs.class}>
        {node.children.map(render)}
      </div>
    );
  };
  return <>{props.arch.children.map(render)}</>;
}

function Cards({ props, domain, groupValue }: { props: KanbanViewProps; domain: unknown[]; groupValue?: unknown }) {
  const { model, arch, fields, models, context, onOpen } = props;
  const session = useSession();
  const spec = useMemo(() => readSpec(arch, fields, models), [arch, fields, models]);
  const limit = Number(arch.attrs.limit ?? 40);
  const query = useQuery({
    queryKey: ["records", model, "kanban", domain, spec, context, limit],
    queryFn: () =>
      call<{ length: number; records: Values[] }>(model, "search_read_spec", {
        args: [spec],
        kwargs: { domain, limit, order: arch.attrs.default_order ?? null },
        context,
      }),
  });
  const records = query.data?.records ?? [];
  void groupValue;
  return (
    <div className="md-cards">
      {records.map((record) => (
        <article
          key={record.id}
          className="md-card"
          data-id={record.id}
          draggable
          onDragStart={(event) => event.dataTransfer.setData("text/plain", String(record.id))}
          onClick={() => onOpen(record.id, records.map((r) => r.id))}
        >
          <Card record={record} props={props} scope={{ values: normalize(record), context, uid: session.uid, today: today(session.tz) }} />
        </article>
      ))}
      {!query.isLoading && records.length === 0 ? <p className="md-empty">No records</p> : null}
      {query.data && query.data.length > records.length ? (
        <p className="md-more">+{query.data.length - records.length} more</p>
      ) : null}
    </div>
  );
}

export function KanbanView(props: KanbanViewProps) {
  const { model, fields, domain, context } = props;
  const groupBy = props.groupBy[0] ?? (props.arch.attrs.default_group_by as string | undefined);
  const client = useQueryClient();
  const [over, setOver] = useState<number | null>(null);
  const groups = useQuery({
    enabled: Boolean(groupBy),
    queryKey: ["records", model, "kanban-groups", domain, groupBy, context],
    queryFn: () =>
      call<{ groups: Values[] }>(model, "read_group_spec", { args: [domain, [groupBy], ["__count"]], context }),
  });
  if (!groupBy) {
    return (
      <div className="md-kanban">
        <Cards props={props} domain={domain} />
      </div>
    );
  }
  const name = groupBy.split(":")[0];
  const field = fields[name];
  const movable = !groupBy.includes(":") && (field?.type === "many2one" || field?.type === "selection");
  return (
    <div className="md-kanban md-kanban-grouped">
      {(groups.data?.groups ?? []).map((group, index) => {
        const value = group[groupBy];
        const label =
          value === null || value === false
            ? "None"
            : field?.type === "many2one"
              ? value.display_name
              : formatValue(field, value) || String(value);
        return (
          <section
            key={index}
            className={`md-column${over === index ? " md-drop" : ""}`}
            aria-label={label}
            onDragOver={(event) => {
              if (!movable) return;
              event.preventDefault();
              setOver(index);
            }}
            onDragLeave={() => setOver(null)}
            onDrop={async (event) => {
              setOver(null);
              const id = Number(event.dataTransfer.getData("text/plain"));
              if (!movable || !id) return;
              const target = field.type === "many2one" ? (value?.id ?? false) : (value ?? false);
              await call(model, "write", { ids: [id], args: [{ [name]: target }], context });
              client.invalidateQueries({ queryKey: ["records", model] });
            }}
          >
            <h3 className="md-column-title">
              {label} <span className="md-count">{group.__count}</span>
            </h3>
            <Cards props={props} domain={group.__domain} groupValue={value} />
          </section>
        );
      })}
    </div>
  );
}
