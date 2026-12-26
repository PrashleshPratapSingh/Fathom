export function formatDuration(ms: number): string {
  if (ms >= 60_000) {
    const minutes = Math.floor(ms / 60_000);
    return `${minutes} min ${Math.round((ms % 60_000) / 1000)} s`;
  }
  if (ms >= 1000) return `${(ms / 1000).toFixed(1)} s`;
  if (ms >= 10 || ms === 0) return `${Math.round(ms)} ms`;
  return `${ms.toFixed(1)} ms`;
}

export function formatAge(iso: string, now = Date.now()): string {
  const minutes = Math.floor((now - new Date(iso).getTime()) / 60_000);
  if (minutes < 1) return 'just now';
  if (minutes < 60) return `${minutes} min ago`;
  if (minutes < 24 * 60) return `${Math.floor(minutes / 60)} h ago`;
  return new Date(iso).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' });
}

/** 0.004 reads as "0.4%", 0.97 as "97%". */
export function asPercent(share: number): string {
  const percent = share * 100;
  if (percent > 0 && percent < 0.1) return 'under 0.1%';
  return `${percent > 0 && percent < 2 ? percent.toFixed(1) : Math.round(percent)}%`;
}

export function plural(count: number, word: string): string {
  return `${count.toLocaleString()} ${word}${count === 1 ? '' : 's'}`;
}

/** `score_lead_with_llm` reads as "Score lead with LLM" in plain-language mode. */
export function stepName(name: string, isDevMode: boolean): string {
  if (isDevMode) return name;
  const words = name.replace(/[_-]+/g, ' ').trim().replace(/\b(llm|crm|api|url|sql|faq)\b/gi, (w) => w.toUpperCase());
  return words.charAt(0).toUpperCase() + words.slice(1);
}

export function toJson(value: unknown): string {
  return JSON.stringify(value ?? {}, null, 2);
}

/** An upper limit in a sentence: "at most 1.3%". */
export function atMostPercent(share: number): string {
  return share < 0.001 ? 'less than 0.1%' : `at most ${asPercent(share)}`;
}
