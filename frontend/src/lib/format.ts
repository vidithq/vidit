export const DAY_MS = 86_400_000;

/** How long something opened at `since` (an ISO instant) has been open, in whole days:
 * "Open today", "Open 1 day", "Open 12 days". */
export function formatOpenAge(since: string): string {
  const days = Math.max(0, Math.floor((Date.now() - new Date(since).getTime()) / DAY_MS));
  if (days === 0) return "Open today";
  return `Open ${countLabel(days, "day")}`;
}

/** Short UTC month label (`"Jan"`, `"Feb"`, ...) for a 0-based month index. */
export function formatMonthShort(monthIndex: number): string {
  return new Date(Date.UTC(2000, monthIndex, 1)).toLocaleDateString("en-GB", {
    month: "short",
    timeZone: "UTC",
  });
}

/** `2026-03` → "Mar 2026"; an unparsable key renders as-is. */
export function formatMonth(period: string): string {
  const [year, month] = period.split("-");
  const date = new Date(Date.UTC(Number(year), Number(month) - 1, 1));
  if (isNaN(date.getTime())) return period;
  return date.toLocaleDateString("en-GB", {
    month: "short",
    year: "numeric",
    timeZone: "UTC",
  });
}

/** The UTC day of a date-only value or an instant, as "28 Mar 2026", so the server and every
 * reader's time zone print the same day; an unparsable value renders as-is. */
export function formatDate(iso: string): string {
  const d = new Date(iso);
  if (isNaN(d.getTime())) return iso;
  return d.toLocaleDateString("en-GB", {
    day: "numeric",
    month: "short",
    year: "numeric",
    timeZone: "UTC",
  });
}

/** A UTC instant as "28 Mar 2026, 14:30 UTC"; the placeholder dash for null. `new Date(null)`
 * is the 1970 epoch, not invalid, so null needs its own check. */
export function formatInstant(iso: string | null): string {
  if (iso === null) return "—";
  const d = new Date(iso);
  if (isNaN(d.getTime())) return iso;
  const date = formatDate(iso);
  const time = d.toLocaleTimeString("en-GB", {
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
    timeZone: "UTC",
  });
  return `${date}, ${time} UTC`;
}

/** A UTC instant as `formatInstant` does, or as its day alone when it falls exactly on 00:00:00
 * UTC: the API takes a date-only value and stores it at midnight, and nothing records whether a
 * time was given, so midnight reads as "time unknown". */
export function formatInstantOrDate(iso: string): string {
  const d = new Date(iso);
  if (isNaN(d.getTime())) return iso;
  return d.getTime() % DAY_MS === 0 ? formatDate(iso) : formatInstant(iso);
}

/** A time of day as `HH:MM`: the API serves `HH:MM:SS`, a time input holds `HH:MM`. */
export function hhmm(time: string): string {
  return time.slice(0, 5);
}

/** An ISO instant as the UTC value an `<input type="datetime-local">` expects
 * ("YYYY-MM-DDTHH:MM"); empty on null or unparseable input. */
export function toDatetimeLocalUTC(iso: string | null): string {
  if (iso === null) return "";
  const d = new Date(iso);
  if (isNaN(d.getTime())) return "";
  return d.toISOString().slice(0, 16);
}

/** An ISO instant's UTC day as `"YYYY-MM-DD"`, or empty on null or unparseable input. */
export function toDateUTC(iso: string | null): string {
  return toDatetimeLocalUTC(iso).slice(0, 10);
}

/** An ISO instant's UTC time of day as `"HH:MM"`, or empty on null or unparseable input. */
export function toTimeUTC(iso: string | null): string {
  return toDatetimeLocalUTC(iso).slice(11, 16);
}

/** Hostname of a URL for display, without a leading `www.`; the raw input when malformed (never
 * throws in render). */
export function safeHostname(url: string): string {
  try {
    return new URL(url).hostname.replace(/^www\./, "");
  } catch {
    return url;
  }
}

export function parseHttp(href: string): URL | null {
  let parsed: URL;
  try {
    parsed = new URL(href);
  } catch {
    return null;
  }
  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return null;
  return parsed.hostname ? parsed : null;
}

/** `noun` for a count of one, `noun` plus `s` for any other: regular English plurals only. */
export function pluralNoun(count: number, noun: string): string {
  return count === 1 ? noun : `${noun}s`;
}

/** Format a number with US thousands grouping and optional decimal precision. */
export function formatNumber(
  value: number,
  options?: Intl.NumberFormatOptions,
): string {
  return value.toLocaleString("en-US", options);
}

/** Format a minute count in whole hours when exact, otherwise minutes. */
export function formatMinutes(minutes: number): string {
  if (minutes >= 60 && minutes % 60 === 0) return countLabel(minutes / 60, "hour");
  return countLabel(minutes, "minute");
}

/** `count` with thousands grouped and its noun: *1 result*, *1,284 results*. */
export function countLabel(count: number, noun: string): string {
  return `${formatNumber(count)} ${pluralNoun(count, noun)}`;
}

/** A distance or radius in metres, switching to kilometres from 1,000 m up. */
export function formatDistance(metres: number): string {
  if (metres < 1000) return `${Math.round(metres)} m`;
  return `${(metres / 1000).toFixed(1)} km`;
}

/** Bytes below 1 KB, then KB, then MB with one decimal below 100 MB. */
export function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  const mb = bytes / (1024 * 1024);
  return `${formatNumber(mb, { maximumFractionDigits: mb < 100 ? 1 : 0 })} MB`;
}

/** Split a sentinel-wrapped highlight string into alternating text and mark segments. The
 *  backend (`services/search.py`) wraps matches in STX / ETX (U+0002 / U+0003), control bytes
 *  absent from user text, and strips them from the source first, so a user can't plant
 *  markers to corrupt parity. */
export function splitHighlights(s: string): Array<{
  text: string;
  highlighted: boolean;
}> {
  // STX flips parity to highlighted, ETX flips it back. Empty segments are kept so parity holds.
  const parts = s.split(/[\u0002\u0003]/);
  return parts.map((text, i) => ({ text, highlighted: i % 2 === 1 }));
}
