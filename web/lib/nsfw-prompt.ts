const explicitLanguage = /(?:^|[^\p{L}\p{N}])(?:naked(?:ness)?|nudes?|nudity|fully[\s-]+undressed|in[\s-]+the[\s-]+buff|porn(?:o|ography|ographic)?|sexually[\s-]+explicit|sexual[\s-]+intercourse|masturbat(?:e|es|ed|ing|ion))(?=$|[^\p{L}\p{N}])/iu;

export const NSFW_PROMPT_WARNING = "Your prompt may describe nudity or explicit sexual content. Edit it or acknowledge this warning to continue. The generated video will still be screened.";

export function containsNsfwPromptTerms(prompt: string) {
  return explicitLanguage.test(prompt.normalize("NFKC"));
}
