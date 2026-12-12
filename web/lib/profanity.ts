const profanity = /(?:^|[^\p{L}\p{N}])(?:fuck(?:s|ed|er|ers|ing)?|motherfuck(?:er|ers|ing)|shit(?:ty|s|ting)?|bullshit|bitch(?:es|y)?|asshole(?:s)?|cunt(?:s)?|dickhead(?:s)?|bastard(?:s)?|whore(?:s)?|slut(?:s)?)(?=$|[^\p{L}\p{N}])/iu;

export const PROFANITY_WARNING = "Your prompt may contain profanity. Edit it or acknowledge the warning to continue.";

export function containsProfanity(input: string) {
  return profanity.test(input.normalize("NFKC"));
}
