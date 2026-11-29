import { SettingsNav } from "@/components/shell/nav";

// Settings holds platform settings only; each page says so under its title.
export default function SettingsLayout({ children }: { children: React.ReactNode }) {
  return (
    <div className="grid gap-6 lg:grid-cols-[14rem_minmax(0,1fr)]">
      <div>
        <SettingsNav />
      </div>
      <div className="min-w-0">{children}</div>
    </div>
  );
}
