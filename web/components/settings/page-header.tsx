/** A Settings page title, its one-line description and the scope it applies to. */
export function SettingsHeader({ title, description, scope = "Platform setting: applies to every environment. Not filtered by customer.", children }: { title: string; description: string; scope?: string; children?: React.ReactNode }) {
  return (
    <div className="flex flex-wrap items-end justify-between gap-3">
      <div>
        <h1 className="text-xl font-semibold">{title}</h1>
        <p className="text-sm text-muted">{description}</p>
        <p className="text-[13px] text-subtle">{scope}</p>
      </div>
      {children}
    </div>
  );
}
