import { Circle, CircleCheck, CircleX, FlaskConical, Server, TriangleAlert, Users } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import type { EnvKind, EnvModel, Health, NodeCheck } from "@/lib/api";
import { HEALTH, KIND_WORD, MODEL_WORD } from "@/lib/environments";
import { cn } from "@/lib/utils";

const VARIANT = { good: "good", warn: "waiting", bad: "bad", neutral: "default" } as const;
const ICON = { good: CircleCheck, warn: TriangleAlert, bad: CircleX, neutral: Circle } as const;

/** Health as icon + word + colour (copy.md "Environments and nodes"). */
export function HealthBadge({ health }: { health: Health }) {
  const h = HEALTH[health] ?? { word: health, tone: "neutral" as const };
  const Icon = ICON[h.tone];
  return (
    <Badge variant={VARIANT[h.tone]} className="w-fit">
      <Icon aria-hidden className="h-3.5 w-3.5" /> {h.word}
    </Badge>
  );
}

export function KindBadge({ kind }: { kind: EnvKind }) {
  const Icon = kind === "sandbox" ? FlaskConical : Server;
  return (
    <Badge variant={kind === "sandbox" ? "running" : "default"} className="w-fit">
      <Icon aria-hidden className="h-3.5 w-3.5" /> {KIND_WORD[kind]}
    </Badge>
  );
}

export function ModelBadge({ model }: { model: EnvModel | null }) {
  if (!model) return null;
  return (
    <Badge className="w-fit">
      {model === "msp_shared" && <Users aria-hidden className="h-3.5 w-3.5" />}
      {MODEL_WORD[model]}
    </Badge>
  );
}

/** A node's last connection test as a word. */
export function CheckBadge({ check }: { check: NodeCheck | null }) {
  if (!check)
    return (
      <Badge className="w-fit">
        <Circle aria-hidden className="h-3.5 w-3.5" /> Not tested
      </Badge>
    );
  return (
    <Badge variant={check.ok ? "good" : "bad"} className="w-fit">
      {check.ok ? <CircleCheck aria-hidden className="h-3.5 w-3.5" /> : <CircleX aria-hidden className="h-3.5 w-3.5" />}
      {check.ok ? "Passed" : "Failed"}
    </Badge>
  );
}

/** The colour band of an environment (by kind: the contract has no per-environment colour yet). */
export function EnvBand({ kind, className }: { kind: EnvKind; className?: string }) {
  return <div aria-hidden className={cn("h-1 rounded-full", kind === "sandbox" ? "bg-run" : "bg-warn", className)} />;
}
