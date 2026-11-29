import { expect, test } from "./fixtures";

// docs/ux/accessibility.md "Theme tokens": every text and status pair meets its minimum in both
// themes. Colours are resolved by the browser (light-dark(), alpha composited over the panel).
const TEXT = ["--text", "--text-muted", "--text-subtle", "--good", "--warn", "--bad", "--run", "--a-profiler", "--a-router", "--a-index-time", "--a-extraction", "--a-cim-mapper", "--a-drift-analyst", "--a-gate", "--a-orchestrator", "--a-validator", "--a-human"];
const PAIRS: [string, string, number][] = [
  ...TEXT.flatMap((t): [string, string, number][] => [[t, "--surface-solid", 4.5], [t, "--bg", 4.5]]),
  ["--good", "--good-bg", 4.5], ["--warn", "--warn-bg", 4.5], ["--bad", "--bad-bg", 4.5], ["--run", "--run-bg", 4.5],
  ["--text", "--surface-2", 4.5], ["--text-muted", "--surface-2", 4.5],
  ["--focus", "--surface-solid", 3], ["--border-strong", "--surface-solid", 3],
  ...["--ed-gutter", "--ed-stanza", "--ed-key", "--ed-op", "--ed-value", "--ed-comment"].map((t): [string, string, number] => [t, "--ed-bg", 4.5]),
];

for (const theme of ["light", "dark"] as const) {
  test(`every text and status token pair meets its contrast minimum (${theme})`, async ({ page, context }) => {
    await context.addCookies([{ name: "pmx_theme", value: theme, domain: "localhost", path: "/" }]);
    await page.route("**/api/engine/setup", (r) => r.fulfill({ json: { needed: false } }));
    await page.goto("/login");
    const low = await page.evaluate((pairs) => {
      const rgb = (v: string) => {
        const el = document.createElement("div");
        el.style.color = `var(${v})`;
        document.body.append(el);
        const c = getComputedStyle(el).color;
        el.remove();
        const n = c.match(/[\d.]+/g)!.map(Number);
        return { r: n[0]!, g: n[1]!, b: n[2]!, a: n[3] ?? 1 };
      };
      const over = (top: ReturnType<typeof rgb>, under: ReturnType<typeof rgb>) => ({ r: top.r * top.a + under.r * (1 - top.a), g: top.g * top.a + under.g * (1 - top.a), b: top.b * top.a + under.b * (1 - top.a), a: 1 });
      const lum = (c: ReturnType<typeof rgb>) => {
        const f = (x: number) => ((x /= 255) <= 0.03928 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4);
        return 0.2126 * f(c.r) + 0.7152 * f(c.g) + 0.0722 * f(c.b);
      };
      const bg = rgb("--bg");
      const panel = over(rgb("--surface-solid"), bg);
      return pairs
        .map(([fg, back, min]) => {
          const b = over(rgb(back), panel);
          const f = over(rgb(fg), b);
          const [hi, lo] = [lum(f), lum(b)].sort((x, y) => y - x);
          const ratio = (hi! + 0.05) / (lo! + 0.05);
          return { pair: `${fg} on ${back}`, ratio: Math.round(ratio * 100) / 100, min };
        })
        .filter((p) => p.ratio < p.min);
    }, PAIRS);
    expect(low).toEqual([]);
  });
}
