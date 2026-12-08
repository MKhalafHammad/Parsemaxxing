"use client";

import { ArrowUpCircle, CircleAlert, CircleCheck, CircleX, Filter, Tag, TriangleAlert } from "lucide-react";
import { cloneElement, useId, useRef, useState, type ReactElement } from "react";

import { Badge } from "@/components/ui/badge";
import { CopyButton } from "@/components/ui/copy-button";
import { badges, type AddonVersion, type Tone } from "@/lib/addons";
import { cn } from "@/lib/utils";

const LOOK: Record<Tone, { variant: "good" | "running" | "waiting" | "bad" | "default"; icon: typeof CircleCheck }> = {
  good: { variant: "good", icon: CircleCheck },
  info: { variant: "running", icon: ArrowUpCircle },
  warn: { variant: "waiting", icon: TriangleAlert },
  bad: { variant: "bad", icon: CircleX },
  neutral: { variant: "default", icon: Tag },
};

/** A status as icon + word + colour. */
export function Word({ word, tone, title }: { word: string; tone: Tone; title?: string }) {
  const { variant, icon: Icon } = LOOK[tone];
  return (
    <Badge variant={variant} className="w-fit" title={title}>
      <Icon aria-hidden className="h-3.5 w-3.5" /> {word}
    </Badge>
  );
}

export function VersionBadges({ v, latest, failed }: { v: AddonVersion; latest: string | null; failed?: boolean }) {
  return (
    <>
      {badges(v, latest, failed).map((b) => (
        <Word key={b.word} word={b.word} tone={b.tone} />
      ))}
    </>
  );
}

export const LEGACY_NOTE = "Built as TA-parsewright-…; it keeps its name. History, downloads and reverts work as for any add-on.";
export function LegacyBadge() {
  const id = useId();
  return (
    <span className="inline-flex items-center gap-1">
      <span aria-describedby={id}>
        <Word word="Legacy name" tone="neutral" title={LEGACY_NOTE} />
      </span>
      <span id={id} className="sr-only">
        {LEGACY_NOTE}
      </span>
    </span>
  );
}

export function NotFiltered() {
  return (
    <span className="inline-flex items-center gap-1 text-[13px] text-muted">
      <Filter aria-hidden className="h-3.5 w-3.5" /> Not filtered by customer
    </span>
  );
}

/** A full SHA-256, monospace, with a Copy button that says which hash. */
export function Hash({ sha, of }: { sha: string; of: string }) {
  return (
    <span className="flex flex-wrap items-center gap-2">
      <code className="font-mono text-[13px] break-all">{sha}</code>
      <CopyButton text={sha} failed="Select the hash and copy it." name={`Copy SHA-256 of ${of}`} />
    </span>
  );
}

/** A control that can't be used here, with the reason as its description (like AdminOnly). */
export function Unavailable({ reason, children, ...passed }: { reason: string; children: ReactElement<{ className?: string }> } & Record<string, unknown>) {
  const id = useId();
  // Props from an outer AdminOnly reach the control itself.
  if (!reason) return Object.keys(passed).length ? cloneElement(children, passed) : children;
  return (
    <span className="inline-flex flex-wrap items-center gap-2">
      {cloneElement(children, {
        "aria-disabled": true,
        "aria-describedby": id,
        title: reason,
        onClick: (e: React.MouseEvent) => e.preventDefault(),
        className: cn(children.props.className, "cursor-not-allowed opacity-50"),
      } as Record<string, unknown>)}
      <span id={id} className="inline-flex items-center gap-1 text-[13px] text-muted">
        <CircleAlert aria-hidden className="h-3.5 w-3.5" /> {reason}
      </span>
    </span>
  );
}

/** `label` is the visible row; `name` its accessible name (the visible words plus context). */
export type TreeNode = { id: string; label: React.ReactNode; name: string; children?: TreeNode[]; selectable?: boolean };

/** An ARIA tree, every node expanded: arrows move, Home and End jump, Enter or a click activates. */
export function Tree({ label, nodes, selected, onActivate }: { label: string; nodes: TreeNode[]; selected?: string; onActivate: (id: string) => void }) {
  // A flat list with aria-level (no nested groups), so each item's name is its own row only.
  const flat: { node: TreeNode; parent: string | null; level: number }[] = [];
  const walk = (list: TreeNode[], parent: string | null, level: number) => list.forEach((n) => (flat.push({ node: n, parent, level }), walk(n.children ?? [], n.id, level + 1)));
  walk(nodes, null, 1);
  const [focus, setFocus] = useState<string | null>(null);
  const active = flat.some((f) => f.node.id === focus) ? focus : (selected ?? flat[0]?.node.id);
  const refs = useRef(new Map<string, HTMLLIElement>());
  const move = (id: string | undefined | null) => {
    if (!id) return;
    setFocus(id);
    refs.current.get(id)?.focus();
  };
  function onKey(e: React.KeyboardEvent, n: TreeNode, parent: string | null) {
    const i = flat.findIndex((f) => f.node.id === n.id);
    const go: Record<string, () => void> = {
      ArrowDown: () => move(flat[i + 1]?.node.id),
      ArrowUp: () => move(flat[i - 1]?.node.id),
      ArrowRight: () => move(n.children?.[0]?.id),
      ArrowLeft: () => move(parent),
      Home: () => move(flat[0]?.node.id),
      End: () => move(flat[flat.length - 1]?.node.id),
      Enter: () => n.selectable !== false && onActivate(n.id),
      " ": () => n.selectable !== false && onActivate(n.id),
    };
    if (go[e.key]) {
      e.preventDefault();
      e.stopPropagation();
      go[e.key]!();
    }
  }
  return (
    <ul role="tree" aria-label={label} className="grid gap-0.5">
      {flat.map(({ node: n, parent, level }) => {
        const siblings = flat.filter((f) => f.parent === parent);
        return (
          <li
            key={n.id}
            ref={(el) => void (el ? refs.current.set(n.id, el) : refs.current.delete(n.id))}
            role="treeitem"
            aria-label={n.name}
            aria-level={level}
            aria-setsize={siblings.length}
            aria-posinset={siblings.findIndex((f) => f.node.id === n.id) + 1}
            aria-expanded={n.children?.length ? true : undefined}
            aria-selected={n.selectable === false ? undefined : n.id === selected}
            tabIndex={n.id === active ? 0 : -1}
            onKeyDown={(e) => onKey(e, n, parent)}
            onClick={() => {
              setFocus(n.id);
              if (n.selectable !== false) onActivate(n.id);
            }}
            style={{ paddingLeft: `${0.5 + (level - 1) * 1.25}rem` }}
            className={cn(
              "flex min-h-7 cursor-pointer flex-wrap items-center gap-x-2 rounded-md px-2 text-sm outline-none hover:bg-surface-2 focus-visible:ring-2 focus-visible:ring-focus",
              level > 1 && "border-l border-line",
              n.id === selected && "bg-surface-2 font-semibold",
            )}
          >
            {n.label}
          </li>
        );
      })}
    </ul>
  );
}
