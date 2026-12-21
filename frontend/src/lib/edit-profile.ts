// Rebuild from the allowlist so ballot labels, filenames and votes stay local.
export function parseEditProfile(raw: string) {
  if (raw.length > 4096) throw new Error("Oversized profile");
  const profile = JSON.parse(raw);
  if (profile?.version !== 1) throw new Error("Unsupported profile");
  const preferences: Record<string, Record<string, number>> = {};
  for (const kind of ["irl", "action", "dialogue"]) {
    const row = profile.preferences?.[kind];
    for (const key of ["question", "context", "pace"]) {
      const weight = row?.[key];
      if (weight === undefined || weight === 0) continue;
      if (typeof weight !== "number" || !Number.isFinite(weight) || Math.abs(weight) > 1) {
        throw new Error("Invalid preference");
      }
      (preferences[kind] ??= {})[key] = weight;
    }
  }
  if (!Object.keys(preferences).length) throw new Error("Empty profile");
  return { version: 1, preferences };
}
