export function stamp(raw?: string | null, timeOnly = false) {
  if (!raw) return "—";
  const date = new Date(raw);
  return Intl.DateTimeFormat("en-GB", {
    timeZone: "UTC", ...(timeOnly ? {} : { month: "short", day: "numeric" }),
    hour: "2-digit", minute: "2-digit", hourCycle: "h23",
  }).format(date) + " UTC";
}

export function number(value?: number | null, decimals = 0) {
  return value == null ? "—" : Intl.NumberFormat("en-GB", { maximumFractionDigits: decimals }).format(value);
}

export function label(value: string) {
  return value.replaceAll("_", " ").replaceAll("-", " ");
}

export function scalar(value: unknown, digits = 2) {
  if (typeof value === "number") return number(value, digits);
  if (typeof value === "string" && value) return label(value);
  if (typeof value === "boolean") return value ? "Yes" : "No";
  return "—";
}
