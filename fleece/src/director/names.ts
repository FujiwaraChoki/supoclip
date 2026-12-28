/** Letters and digits only, lower case: "Kite's" and "kites" are the same word. */
export const plain = (text: string): string => text.normalize("NFKC").toLowerCase().replace(/[^\p{L}\p{M}\p{N}]/gu, "");

/** Ordinary words of labels. Short labels are often written With Capitals, so capitals alone do not make a name. */
const LABEL_WORDS = new Set(`a about after age all amount an and any are as at average away back bad be become before best better big bigger biggest billion both build but buy by can cash change cheap cheaper chance
check choose close cold cost costs count current daily date day days dead deal debt deep difference distance do does done double down each early earn easy end energy ever every fail fall fast faster
few final find finish first five food for four free from full game gain get give go goal gone good grow growth half hard have he head heat heavy height help her here high higher his hit home hot hour hours how
idea if in income inside into is it its job jump just keep key kill know large last late later learn left length less level life like limit line list little live long look lose loss lost lot love low lower
made main make maker many mark market max maximum men million min minimum minute minutes money month monthly months more most move much my near need net never new next night nights no nobody not nothing now number of off old on once
one only open or order other our out over own paid part pay payout people per percent person phone pick place plan play points power price prize problem profit pull push put quick rate ready real reason record rent
result return revenue right rise risk rule run safe salary sale sales same save saved savings say score second seconds see sell send share she ship shot show side simple single size skip sleep slow slower small smaller smallest so sold
some soon speed spend spent start step still stop strong subscribers success take tax team ten test than that the their them then there they thing things think this thousand three time times tiny to today together tomorrow tonight too top total trick trip trust try
two type under until up us use used users value versus very views vs wait walk want war was watch water way we week weekly weeks weight went what when where which while who why will win winner with women won work world worse worst worth wrong
year yearly years yes yesterday you young your zero
account ad ads advantage album answer app area article audience balance battery bill body bonus book bottom box brand budget business calories capacity car career channel chapter city class clicks clients company cons
content conversion country course customers data depth diet discount downloads drop effort email employees equity example exercise experience failure fat fee fees fine focus followers fuel funding goals health income inflation
interest investment knowledge launch leads lesson level levels loan location management market member members message method miles mistake model monday tuesday wednesday thursday friday saturday sunday january february march april may june july august september october november december
morning mortgage muscle offer office option options orders patients payment pension percentage performance photo pounds pressure product production profile progress project pros protein question questions quality range rating
reach reactions reason reasons recovery refund requests research response retention rewards rounds schedule school score season sessions shares sign site skills solution source space staff stage state stock storage store story strategy strength stress
students style success supply support system target tasks temperature tests ticket title tools traffic training treatment trend units update valuation version video videos visitors volume votes wage wages warning wealth website wins workers`.split(/\s+/));

/** Words of a shown text that are probably the name of a person, place or product. */
export function looksLikeName(text: string): string[] {
  const words = text.split(/[\s/–—|]+/).map((w) => w.replace(/^[^\p{L}\p{N}]+|[^\p{L}\p{N}]+$/gu, "").replace(/['’]s$/, "")).filter((w) => /^\p{L}/u.test(w));
  const letters = words.join("");
  if (letters === letters.toUpperCase()) return []; // all capitals say nothing about names
  const sentence = words.slice(1).some((w) => w.length >= 4 && /^\p{Ll}/u.test(w));
  return words.filter((w, i) => w.length >= 3 && /^\p{Lu}/u.test(w) && !(sentence && i === 0) && !LABEL_WORDS.has(w.toLowerCase()));
}
