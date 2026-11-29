"use client";

import { useEffect, useId, useRef, useState } from "react";

import { cn } from "@/lib/utils";

/** A disclosure: a button that shows a panel below it. Escape or a click elsewhere closes it and
 * Escape returns focus to the button. The panel holds ordinary links and buttons (Tab order). */
export function Popover({
  label,
  buttonLabel,
  buttonClassName,
  panelClassName,
  align = "end",
  children,
}: {
  label: React.ReactNode;
  /** The button's accessible name when `label` is not plain text. */
  buttonLabel?: string;
  buttonClassName?: string;
  panelClassName?: string;
  align?: "start" | "end";
  children: React.ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const button = useRef<HTMLButtonElement>(null);
  const root = useRef<HTMLDivElement>(null);
  const id = useId();

  useEffect(() => {
    if (!open) return;
    const onDown = (e: PointerEvent) => {
      if (!root.current?.contains(e.target as Node)) setOpen(false);
    };
    const onFocus = (e: FocusEvent) => {
      if (e.target instanceof Node && !root.current?.contains(e.target)) setOpen(false);
    };
    document.addEventListener("pointerdown", onDown);
    document.addEventListener("focusin", onFocus);
    return () => {
      document.removeEventListener("pointerdown", onDown);
      document.removeEventListener("focusin", onFocus);
    };
  }, [open]);


  return (
    <div
      ref={root}
      className="relative"
      onKeyDown={(e) => {
        if (e.key === "Escape" && open) {
          e.stopPropagation();
          setOpen(false);
          button.current?.focus();
        }
      }}
    >
      <button
        ref={button}
        type="button"
        aria-expanded={open}
        aria-controls={id}
        aria-label={buttonLabel}
        onClick={() => setOpen(!open)}
        className={cn("inline-flex min-h-9 items-center gap-2 rounded-full px-3 text-sm hover:bg-surface-2", buttonClassName)}
      >
        {label}
      </button>
      {/* A link chosen in the panel closes it (the page changes; focus goes to the new heading). */}
      <div
        id={id}
        hidden={!open}
        onClick={(e) => (e.target as HTMLElement).closest("a") && setOpen(false)}
        className={cn(
          "glass-strong absolute top-full z-40 mt-2 w-80 max-w-[calc(100vw-1rem)] rounded-xl p-2 shadow-2xl",
          align === "end" ? "right-0" : "left-0",
          panelClassName,
        )}
      >
        {open && children}
      </div>
    </div>
  );
}
