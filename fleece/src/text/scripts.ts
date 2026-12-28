/** Scripts that put no space between words, with the marks that are written among them ("ー" belongs to no script of its own). */
export const SPACELESS = /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Thai}\p{Script=Lao}\p{Script=Khmer}\p{Script=Myanmar}\u3001-\u3003\u3008-\u3011\u301c\u30fb\u30fc\uff01\uff0c\uff1f]/u;

const ZERO_WIDTH_SPACE = "\u200b";
const STARTS = new RegExp(`^${SPACELESS.source}`, "u"), ENDS = new RegExp(`${SPACELESS.source}$`, "u");

/** What stands between two words that are shown next to each other. Without a space, the line may still break there. */
export const separator = (before: string, after: string): string => (ENDS.test(before) && STARTS.test(after) ? ZERO_WIDTH_SPACE : " ");
