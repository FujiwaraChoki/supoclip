/** Finds the numbers in shown and spoken text, however they are written: "$1.5M", "1,500,000", "one and a half million". */

export interface FoundNumber {
  raw: string;
  /** Possible readings: "1.500" is 1500 in German and 1.5 in English. */
  values: number[];
  /** Smaller numbers inside it that stand on their own: 2,000,000 in "two million five hundred thousand". */
  parts: number[];
  /** Numbers in front of a scale word: 1.5 in "1.5 million". They are only right next to that word. */
  scaled: number[];
  /** Written with everyday words that often are not a claim: "one", "first", "half". */
  casual: boolean;
}

const list = (words: string, from = 0, step = 1): [string, number][] => words.split(" ").map((word, i) => [word, from + i * step]);
const SMALL = new Map<string, number>([
  ...list("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen"),
  ...list("twenty thirty forty fifty sixty seventy eighty ninety", 20, 10),
  ...list("twenties thirties forties fifties sixties seventies eighties nineties", 20, 10),
  ...list("first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth thirteenth fourteenth fifteenth sixteenth seventeenth eighteenth nineteenth", 1),
  ...list("twentieth thirtieth fortieth fiftieth sixtieth seventieth eightieth ninetieth", 20, 10),
  ["oh", 0], ["couple", 2], ["once", 1], ["twice", 2], ["double", 2], ["doubled", 2], ["triple", 3], ["tripled", 3], ["quadruple", 4],
  ["free", 0], ["nothing", 0],
]);
const CASUAL = new Set("zero oh one first second third once twice double doubled triple tripled couple free nothing half quarter".split(" "));
const FRACTIONS = new Map([["half", 0.5], ["halves", 0.5], ["quarter", 0.25], ["quarters", 0.25], ["third", 1 / 3], ["thirds", 1 / 3]]);
const SCALES = new Map<string, number>([
  ...["thousand", "thousands", "k", "grand", "tausend", "mille", "mil", "mila", "tsd"].map((w): [string, number] => [w, 1e3]),
  ...["million", "millions", "m", "mm", "mn", "mln", "mio", "millionen", "millón", "millones", "milhão", "milhões", "milione", "milioni", "miljoen"].map((w): [string, number] => [w, 1e6]),
  ...["billion", "billions", "b", "bn", "milliard", "milliards", "milliarde", "milliarden", "mrd", "miliardo", "miliardi", "miljard", "bilhão", "bilhões"].map((w): [string, number] => [w, 1e9]),
  ...["trillion", "trillions", "tn", "billionen"].map((w): [string, number] => [w, 1e12]),
]);

interface Token { raw: string; word: string; /** Readings of digits. */ digits?: number[]; stop: boolean }

function tokens(text: string): Token[] {
  const clean = text
    .replace(/[\d#*]\uFE0F?\u20E3/gu, " ") // keycap emoji
    .replace(/(\d)[\u00A0\u202F](?=\d{3})/gu, "$1'")
    .replace(/(?<!\d)\d{1,3}(?: \d{3})* 000(?!\d)/g, (n) => n.replaceAll(" ", "'")) // "1 000 000"
    .normalize("NFKC")
    .replace(/[٠-٩۰-۹]/g, (d) => String((d.codePointAt(0) ?? 0) & 15));
  const out: Token[] = [];
  // Digits inside a name ("GPT-4" is split by the dash, "B2B" is not) are not numbers; "x3" is.
  for (const match of clean.matchAll(/(?<![\p{L}\d])[x×]?(\d+(?:[.,'’]\d+)*)|(\p{L}[\p{L}\p{M}\d]*)|([.!?;:](?=\s|$))/gu)) {
    const [raw, digits, word, stop] = match;
    if (stop !== undefined) { const last = out.at(-1); if (last) last.stop = true; continue; }
    if (digits === undefined) out.push({ raw, word: (word ?? "").toLowerCase(), stop: false });
    else for (const values of readDigits(digits)) out.push({ raw, word: "", digits: values, stop: false });
  }
  // "5M" and "$5k" are scales, "5 m" and "plan B" are not.
  return out.flatMap((token, i): Token[] => {
    if (!/^(k|m|b)$/i.test(token.raw)) return [token];
    const attached = new RegExp(`\\d${token.raw}(?!\\p{L})`, "u").test(clean);
    const before = out[i - 1];
    if (!before?.digits && !(token.word === "k" && SMALL.has(before?.word ?? ""))) return [{ ...token, word: "" }];
    if (!attached && token.word !== "k") return [{ ...token, word: "" }];
    return [token];
  });
}

/** One number, or several when the marks are neither decimals nor thousands ("12.10.2024"). */
function readDigits(text: string): number[][] {
  const plain = Number(text.replace(",", ".").replace(/['’]/g, ""));
  if (/^\d{1,3}(['’]\d{3})+([.,]\d+)?$/.test(text)) return [[plain]];
  if (/^\d{1,3}(,\d{3})+(\.\d+)?$/.test(text)) return [[Number(text.replaceAll(",", ""))]];
  if (/^\d{1,3}(\.\d{3})+(,\d+)?$/.test(text)) {
    const thousands = Number(text.replaceAll(".", "").replace(",", "."));
    return [/^\d+\.\d+$/.test(text) ? [thousands, Number(text)] : [thousands]];
  }
  if (/^\d+([.,]\d+)?$/.test(text)) return [[plain]];
  return text.split(/\D/).filter(Boolean).map((part) => [Number(part)]);
}

const isNumberWord = (t: Token | undefined): boolean => t !== undefined && (t.digits !== undefined || SMALL.has(t.word) || FRACTIONS.has(t.word) || SCALES.has(t.word) || t.word === "hundred" || t.word === "dozen");

export function findNumbers(text: string): FoundNumber[] {
  const all = tokens(text);
  const found: (FoundNumber & { from: number; to: number; lastScale: number })[] = [];
  for (let i = 0; i < all.length;) {
    const next = readNumber(all, i);
    if (next) { found.push({ ...next.number, from: i, to: next.end, lastScale: next.lastScale }); i = next.end; } else i++;
  }
  return found;
}

/** Everything a listener could have understood: all readings, all parts, and neighbours said as one ("nineteen ninety-nine", "one fifty"). */
export function spokenNumbers(text: string): { values: number[]; scaled: number[] } {
  const all = tokens(text);
  const values = new Set<number>(), scaled = new Set<number>();
  for (const [, count] of text.toLowerCase().matchAll(/(\S+) \p{L}+ and a half/gu)) { // "an hour and a half"
    const whole = /^an?$/.test(count ?? "") ? 1 : findNumbers(count ?? "")[0]?.values[0];
    if (whole !== undefined) values.add(whole + 0.5);
  }
  let previous: { value: number; end: number } | undefined, series = "";
  for (let i = 0; i < all.length;) {
    const next = readNumber(all, i);
    if (!next) { i++; continue; }
    const { number, lastScale } = next;
    for (const v of [...number.values, ...number.parts]) values.add(v);
    for (const v of number.scaled) scaled.add(v);
    const value = number.values[0] ?? 0;
    if (previous?.end === i) {
      const a = previous.value, tail = value / lastScale;
      if (a < 100 && a >= 1 && tail >= 10 && tail < 100) {
        values.add((a * 100 + tail) * lastScale); // "one fifty (thousand)", "twenty twenty-four"
        if (lastScale === 1) values.add(a + tail / 100); // "three twenty-five" for $3.25
      }
      if (all[i]?.word === "oh") { // "nineteen oh five"
        const digit = SMALL.get(all[i + 1]?.word ?? "");
        if (digit !== undefined) values.add(a * 100 + digit);
      }
    }
    series = previous?.end === i ? series : "";
    series = Number.isInteger(value) && value < 10 ? series + value : "";
    if (series.length > 2) values.add(Number(series)); // "nine one one"
    previous = all[next.end - 1]?.stop ? undefined : { value, end: next.end };
    i = next.end;
  }
  return { values: [...values], scaled: [...scaled] };
}

function readNumber(all: Token[], start: number): { number: FoundNumber; end: number; lastScale: number } | undefined {
  const parts: number[] = [], scaled: number[] = [];
  let total = 0, lastScale = 1, casual = true;
  let current: number[] | undefined;
  let i = start;
  const word = (at: number) => all[at]?.word ?? "";
  const leadsToScale = (at: number) => SCALES.has(word(at)) || word(at) === "hundred" || word(at) === "dozen";

  while (i < all.length && !(i > start && all[i - 1]?.stop)) {
    const token = all[i];
    if (!token) break;
    const small = SMALL.get(token.word), scale = SCALES.get(token.word), fraction = FRACTIONS.get(token.word);
    if (token.digits) {
      if (current) break;
      current = token.digits;
      casual = false;
    } else if (token.word === "hundred" || token.word === "dozen") {
      current = (current ?? [1]).map((n) => n * (token.word === "dozen" ? 12 : 100));
      casual = false;
    } else if (scale !== undefined) {
      if (!current && total === 0 && i === start) break; // "thousands of people" is no number
      if (current) scaled.push(...current);
      const group = (current ?? [total]).map((n) => n * scale);
      total = (current ? total : 0) + (group[0] ?? 0);
      parts.push(...group);
      lastScale = scale;
      current = undefined;
      casual = false;
    } else if (fraction !== undefined && (current || small === undefined || /^(a|one)$/.test(word(i - 1)))) { // "third" alone is the ordinal below
      if (!current && total > 0) current = [fraction * lastScale]; // "a million and a half"
      else if (!current) current = [fraction];
      else if (word(i - 1) === "and" || (/^(a|an|one)$/.test(word(i - 1)) && word(i - 2) === "and")) current = current.map((n) => n + fraction);
      else current = current.map((n) => n * fraction); // "three quarters"
      if (/^(of|a|an)$/.test(word(i + 1)) && (leadsToScale(i + 2) || (/^(a|an)$/.test(word(i + 2)) && leadsToScale(i + 3)))) i += leadsToScale(i + 2) ? 1 : 2;
    } else if (small !== undefined) {
      const value = current?.[0];
      if (value === undefined) current = [small];
      else if ((value % 100 >= 20 && value % 10 === 0 && small > 0 && small < 10) || (value >= 100 && value % 100 === 0 && small < 100)) current = [value + small];
      else break;
      casual &&= CASUAL.has(token.word);
    } else if (token.word === "point" && (current || (SMALL.get(word(i + 1)) ?? 10) < 10)) {
      let digits = "";
      while (SMALL.has(word(i + 1)) && (SMALL.get(word(i + 1)) ?? 10) < 10) digits += SMALL.get(word(++i));
      if (digits === "") break;
      current = [Number(`${current?.[0] ?? 0}.${digits}`)];
    } else if (token.word === "and" && (current || total > 0)) {
      const joins = /^(a|an|one)$/.test(word(i + 1)) ? FRACTIONS.has(word(i + 2)) && !SMALL.has(word(i + 2)) : isNumberWord(all[i + 1]);
      const whole = current?.[0] ?? total;
      if (!joins || !(FRACTIONS.has(word(i + 1)) || FRACTIONS.has(word(i + 2)) || (whole >= 100 && !all[i + 1]?.digits))) break;
    } else if (/^(a|an)$/.test(token.word) && (leadsToScale(i + 1) || (current && word(i - 1) === "and") || FRACTIONS.has(word(i + 1)) || word(i + 1) === "couple")) {
      if (leadsToScale(i + 1) && !current) current = [1];
    } else break;
    i++;
  }
  while (i > start && /^(and|a|an|of)$/.test(word(i - 1))) i--;
  if (i === start || (!current && total === 0 && parts.length === 0)) return undefined;

  const rest = current ?? [0];
  const values = rest.map((n) => total + n);
  if (current && total > 0) parts.push(...current);
  if (all[i - 1]?.raw === "m") values.push(...scaled); // "5m" may be metres
  if (total === 0) for (const n of rest) if (n > 0 && n < 1) parts.push(n * 100, Math.round(n * 100)); // "a third" is 33 percent
  return { number: { raw: all.slice(start, i).map((t) => t.raw).join(" "), values, parts, scaled, casual }, end: i, lastScale };
}
