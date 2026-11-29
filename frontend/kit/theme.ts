/** ホストが送るテーマ（EmbeddedAddonView の ThemeTokens）。届いた値は全部使う。 */
export interface HostTheme {
  token_version?: string;
  color_scheme?: "light" | "dark";
  accent?: string;
  bg?: string;
  surface?: string;
  text?: string;
  border?: string;
  muted?: string;
  radius_sm?: number;
  radius_md?: number;
  spacing_unit?: number;
  density?: "comfortable" | "compact";
  locale?: "ja" | "en";
  safe_area?: Partial<Record<"top" | "right" | "bottom" | "left", number>>;
  motion_reduced?: boolean;
}

const COLOR = /^#[0-9a-f]{3,8}$|^(rgb|hsl|oklch)a?\([^;{}]{1,64}\)$/i;

/** アクセントの上に載せる字の色。明るいアクセント（黄・水色）では黒にする。 */
export function inkFor(color: string): string {
  const hex = /^#([0-9a-f]{6})$/i.exec(color)?.[1] ?? /^#([0-9a-f]{3})$/i.exec(color)?.[1]?.replace(/./g, "$&$&");
  if (!hex) return "#ffffff";
  const [r, g, b] = [0, 2, 4].map((offset) => {
    const channel = parseInt(hex.slice(offset, offset + 2), 16) / 255;
    return channel <= 0.03928 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4;
  });
  const luminance = 0.2126 * r + 0.7152 * g + 0.0722 * b;
  return luminance > 0.45 ? "#18181b" : "#ffffff";
}

export function applySafeArea(area: HostTheme["safe_area"] = {}): void {
  const root = document.documentElement;
  for (const side of ["top", "right", "bottom", "left"] as const) {
    const value = area?.[side];
    // ホストが 0 を送るのは「自分で余白を取った」の意味。env() の値で二重に空けない。
    if (typeof value === "number" && Number.isFinite(value)) root.style.setProperty(`--fk-safe-${side}`, `${Math.max(0, value)}px`);
  }
}

export function applyTheme(theme: HostTheme = {}): void {
  const root = document.documentElement;
  for (const name of ["bg", "surface", "text", "border", "muted", "accent"] as const) {
    const value = theme[name];
    if (typeof value === "string" && COLOR.test(value.trim())) root.style.setProperty(`--fk-${name}`, value.trim());
  }
  if (typeof theme.accent === "string" && COLOR.test(theme.accent.trim())) {
    root.style.setProperty("--fk-accent-ink", inkFor(theme.accent.trim()));
  }
  if (theme.color_scheme === "light" || theme.color_scheme === "dark") {
    root.dataset.fkScheme = theme.color_scheme;
    root.style.colorScheme = theme.color_scheme;
  }
  if (typeof theme.radius_md === "number" && theme.radius_md >= 0 && theme.radius_md <= 32) root.style.setProperty("--fk-radius", `${theme.radius_md}px`);
  if (typeof theme.radius_sm === "number" && theme.radius_sm >= 0 && theme.radius_sm <= 32) root.style.setProperty("--fk-radius-sm", `${theme.radius_sm}px`);
  if (typeof theme.spacing_unit === "number" && theme.spacing_unit >= 2 && theme.spacing_unit <= 8) root.style.setProperty("--fk-unit", `${theme.spacing_unit}px`);
  if (theme.density === "compact" || theme.density === "comfortable") root.dataset.fkDensity = theme.density;
  if (typeof theme.motion_reduced === "boolean") root.dataset.fkMotion = theme.motion_reduced ? "reduce" : "normal";
  if (theme.safe_area) applySafeArea(theme.safe_area);
}

export function prefersReducedMotion(): boolean {
  if (document.documentElement.dataset.fkMotion === "reduce") return true;
  return typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches;
}
