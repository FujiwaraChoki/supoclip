import type { Locale } from "@/i18n/config";
import type { BlogPost } from "@/lib/blog-posts";
import {
  GUIDE_LOCALES,
  getLocalizedCreatorGuideContent,
  isLocalizedGuideSlug,
  resolveContentLocale,
  type GuideSection,
} from "@/lib/localized-guides";

export type { GuideSection };

export interface CreatorGuide {
  post: BlogPost;
  intro: string;
  sections: GuideSection[];
  faqs: Array<{ question: string; answer: string }>;
  cta: { title: string; body: string; label: string };
  related: [string, string, string];
}

const publishedAt = "2026-10-26";
const post = (
  slug: string,
  title: string,
  description: string,
  keywords: string[],
  readingTime: string,
  languages: readonly Locale[] = isLocalizedGuideSlug(slug) ? GUIDE_LOCALES : ["en"],
): BlogPost => ({
  slug, title, description, keywords, readingTime,
  summary: description,
  eyebrow: "Creator workflow",
  category: "Guide",
  publishedAt,
  updatedAt: publishedAt,
  author: "SupoClip Team",
  languages,
});

/** Editorial creator guides. Explicit `languages` keeps translated locales and English fallbacks honest. */
export const creatorGuides: CreatorGuide[] = [
  {
    post: {
      ...post("podcast-to-shorts", "How to Turn a Podcast into 10 Shorts", "Plan ten distinct cuts from one podcast, find stories the first pass missed and check each captioned Short against the original.", ["podcast to shorts", "podcast clips", "podcast to reels", "video podcast clipper"], "7 min read"),
      updatedAt: "2026-12-28",
      image: { src: "/clips/articles/ton-source.jpg", alt: "Ton Roosendaal in the source interview used for the SupoClip conversation clipping example", width: 960, height: 540 },
    },
    intro: "Ten Shorts is an editorial target. A strong episode might give you four lessons, three mistakes, two stories and one surprising answer. Give each a working title before editing. If two titles promise the same thing, keep the better answer and leave the slot empty.",
    sections: [
      {
        id: "prepare", heading: "1. Start with a recording you can repurpose",
        paragraphs: ["Use the video version of your episode: a YouTube link or a video file you can upload. A clear voice track matters more than an elaborate set. If the audio is muddy, correct it before you ask a transcription system to find useful moments.", "Choose an episode with distinct answers or stories. A conversation about one specific mistake, decision, or result is easier to turn into a standalone clip than a long introduction. Have permission to reuse the recording and any guest material. This workflow assumes video footage; an audio-only episode needs a visual treatment first."],
        bullets: ["Keep an episode title, guest name, and source link with your project notes.", "Check source duration against your hosted plan before submitting a long episode.", "If a source link cannot be imported, upload your own original video file."],
      },
      {
        id: "select", heading: "2. Make a first cut, then look for missing stories",
        paragraphs: ["Paste the episode link into SupoClip or upload the file. The app transcribes speech and proposes short segments. Start with Highlights. Write down a title and timestamp for each keeper. Suppose six survive. Check the show notes for the other four, then review those passages in the source recording. Use Topic for a specific missing story, such as the first failed launch. Check the extra processing allowance before starting another run.", "Play each candidate without the rest of the conversation. Can you identify the subject in the opening sentence? Does the answer deliver something specific? A clip that starts with ‘that was the problem’ needs an earlier sentence or a different starting point. Trim greetings and repeated setup, but keep any qualification that changes the speaker's meaning."],
        links: [{ href: "/blog/find-best-moments-in-video", label: "Use the highlight-selection checklist" }],
      },
      {
        id: "example", heading: "A worked example: cutting a recorded interview",
        paragraphs: ["A recorded interview has the same context problem as a video podcast: an answer can depend on a question or an earlier discussion. For the examples below, we ran a Creative Commons interview with Blender founder Ton Roosendaal through SupoClip and rendered complete captioned excerpts.", "Use the source links to compare each cut with the original. Listen for the subject, follow the explanation, and check what was left outside the excerpt. These are examples of the clipping workflow, not a claim that the speaker uses or endorses SupoClip."],
      },
      {
        id: "edit", heading: "3. Review speaker framing and captions together",
        paragraphs: ["Open a chosen clip in the editor. Use vertical framing for Shorts and Reels, then watch the entire cut. A crop that works on the host can miss the guest after a camera change. Where a chart or two-person composition matters, preserve enough of the original frame for it to make sense.", "Correct names, brand spellings, numbers, and punctuation in the transcript. Keep captions away from faces and the platform's controls. Preview at phone size rather than judging readability on a desktop monitor. If the caption style distracts from the answer, simplify the animation and highlight fewer words."],
        links: [{ href: "/blog/word-by-word-video-captions", label: "Style and correct word-by-word captions" }],
      },
      {
        id: "publish", heading: "4. Export each clip with a clear reason to watch",
        paragraphs: ["Export using the preset for your destination. Give each clip a title that describes the actual takeaway. Avoid a dramatic hook that the guest never supports: people should find the promised answer inside the clip.", "Try a two-week calendar with one clip each weekday. Alternate practical lessons with stories. On Creator or Team, schedule approved clips to connected YouTube or TikTok accounts. For Reels, export the file and upload it to Instagram. Keep the episode link in the appropriate description or profile destination so interested viewers can continue watching."],
        bullets: ["Watch the exported file, including the first and last seconds.", "Check that important text survives the destination app's overlays.", "Record which episode and source moment each clip came from.", "Review actual viewing and response data before deciding which topics to clip next."],
        links: [{ href: "/blog/schedule-week-of-youtube-shorts", label: "Build a week of Shorts from one recording" }],
      },
    ],
    faqs: [
      { question: "Can I make Reels from a YouTube podcast?", answer: "Yes. If you have permission to repurpose it, use the YouTube video as your source, create a vertical clip, and download the Reels export. Upload that file to Instagram; this guide does not assume direct Instagram publishing is available." },
      { question: "How many clips should I make from an episode?", answer: "Keep as many as contain distinct, complete ideas worth publishing. There is no fixed number per episode, and repeating the same answer with a different hook does not create a new takeaway." },
      { question: "Can a short clip omit the interviewer's question?", answer: "Yes, when the answer names its subject and makes sense on its own. Otherwise keep a short version of the question or choose an earlier starting point that preserves the context." },
    ],
    cta: { title: "Turn your next podcast episode into clips", body: "Bring one video episode. Review the suggested moments, correct the captions, and export the clips you would actually publish. Hosted SupoClip is paid; self-hosting is another option.", label: "Clip my podcast" },
    related: ["/blog/automate-weekly-podcast-workflow", "/blog/how-much-time-does-ai-clipping-actually-save", "/blog/manage-short-form-content-for-five-clients"],
  },
  {
    post: post("find-best-moments-in-video", "How to Find the Best Moments in a Long Video", "Choose stronger video highlights with a practical checklist for hooks, context, payoff, and clean cuts. Use AI suggestions without relying on a virality score.", ["find best moments in video", "find video highlights", "AI highlight detection", "choose podcast clips"], "6 min read"),
    intro: "The best moment in a recording is not always the loudest, funniest, or most emotional one. For a short video, it also needs to survive outside its original context. Use the checks below to turn a long recording into a shortlist of moments that a new viewer can understand.",
    sections: [
      {
        id: "brief", heading: "Decide who the clip should help",
        paragraphs: ["Write one sentence before you search: ‘This clip should help a first-time founder handle a difficult customer conversation,’ for example. A narrow audience gives you a useful selection rule. Without one, any surprising line can look like a good highlight.", "Scan chapters, questions, and topic changes for answers to that brief. Useful candidates often include a concrete mistake, a before-and-after explanation, a demonstration, or a disagreement with a clear reason. Mark approximate timestamps; you will refine boundaries later."],
      },
      {
        id: "checklist", heading: "Use four checks before you keep a moment",
        paragraphs: ["Watch a candidate as if it appeared in a feed with no episode title. Each check answers a different question. A compelling opening cannot compensate for a missing explanation, and a complete explanation can still need a cleaner first sentence."],
        table: { caption: "Editorial checklist for a standalone video highlight", headers: ["Check", "Keep it when", "Revise it when"], rows: [
          ["Hook", "The opening names a problem, tension, or specific result", "It begins with greetings or unexplained ‘this’ and ‘that’"],
          ["Context", "The subject and relevant conditions are clear", "You need the previous five minutes to understand it"],
          ["Payoff", "The speaker delivers a reason, example, or useful answer", "The clip makes a promise but cuts before the answer"],
          ["Boundaries", "The clip starts and ends on complete thoughts", "A cut changes the meaning or interrupts the conclusion"],
        ] },
        bullets: ["Listen once without watching: is the argument still coherent?", "Watch once without sound: can the framing and captions carry the topic?", "Check the source around both cuts for a qualification you might have removed."],
      },
      {
        id: "example", heading: "Compare a complete idea with an isolated quote",
        paragraphs: ["A broad statement about practicing a skill can make an appealing quote while leaving out the useful explanation. A stronger cut includes the action the speaker recommends and enough of the reason behind it. The original recording around both boundaries is the reference for whether the shortened version stays accurate.", "The Andrew Price examples below come from the same popular presentation. Apply the checklist to each one: does the excerpt retain the explanation that makes its opening useful? If a candidate needs more context than a short can reasonably hold, leave it in the full recording."],
      },
      {
        id: "ai", heading: "Let AI reduce the search, then make the decision",
        paragraphs: ["An AI video clipper can transcribe the recording, propose candidate segments, and rank them for review. In SupoClip, hook, engagement, value, and shareability scores help organize that shortlist. They are editorial signals, not predicted view counts.", "Transcript-based analysis works best when the interesting moment is expressed in speech. A silent product demonstration, a visual reveal, or a game-winning play may matter without being described aloud. Review those moments yourself instead of assuming a transcript search has found everything."],
        links: [{ href: "/ai-video-clipper", label: "See what the AI video clipper automates" }],
      },
      {
        id: "refine", heading: "Refine the cut before adding effects",
        paragraphs: ["Set the start before the first useful complete thought. Remove repeated setup where you can, then play the ending with the preceding sentence. Stop after the payoff rather than carrying an unrelated next topic into the clip. Preserve pauses that make the answer understandable.", "Only then adjust captions, crop, and hook text. Save a note about why you selected the moment. After publishing, compare the audience's response with that original hypothesis. If viewers leave before the explanation, test a clearer opening; if they watch but do not respond, reconsider whether the takeaway is useful to the audience you chose."],
        links: [{ href: "/blog/podcast-to-shorts", label: "Apply the checklist to a video podcast" }, { href: "/blog/repurpose-webinar-clips", label: "Apply it to a webinar recording" }],
      },
    ],
    faqs: [
      { question: "Does a high virality score guarantee a successful clip?", answer: "No. Scores can help prioritize review, but distribution, audience fit, the final edit, and the recording itself still matter. Judge performance using actual publishing results." },
      { question: "Should every highlight be the same length?", answer: "No. Keep the shortest cut that delivers a complete, accurate idea. Check the destination platform's current format requirements separately." },
      { question: "What if the best moment is mostly visual?", answer: "Inspect it manually. Transcript-led discovery may miss events that are not described in speech. Choose framing that preserves the visual action instead of assuming a face crop is appropriate." },
    ],
    cta: { title: "Find a shortlist in your own recording", body: "Use SupoClip to propose moments, then apply the hook, context, payoff, and boundary checks before exporting.", label: "Find my video highlights" },
    related: ["/blog/podcast-to-shorts", "/blog/repurpose-webinar-clips", "/ai-video-clipper"],
  },
  {
    post: post("twitch-vod-to-shorts", "How to Turn Twitch VODs into TikTok Clips and Shorts", "Repurpose a Twitch VOD into vertical clips: import a past broadcast, find spoken highlights, check gameplay framing, add captions, and export for TikTok or Shorts.", ["Twitch VOD to shorts", "Twitch VOD to TikTok", "Twitch clip maker", "AI stream clipper"], "6 min read"),
    intro: "A long stream contains different kinds of moments: stories, reactions, explanations, and action that happens without a word. They need different editing decisions. Use an AI shortlist for spoken moments, then review the gameplay and framing yourself before turning a Twitch VOD into vertical clips.",
    sections: [
      {
        id: "import", heading: "1. Import a finished broadcast",
        paragraphs: ["Use a Twitch VOD or clip link, or upload your own recording. On Creator and Team you can also paste your channel while you're still live and clip the newest part of the stream. Retain an original copy of recordings you plan to reuse.", "If a VOD is unavailable, restricted, or cannot be downloaded, use a local recording you have permission to edit. Start with a manageable recording rather than sending your entire archive in one attempt. Check the upload and duration limits shown by the app for your deployment."],
      },
      {
        id: "moments", heading: "2. Separate spoken highlights from silent action",
        paragraphs: ["Submit the recording for analysis and review the proposed moments. Transcript-led selection is useful for a story between matches, an explanation of a strategy, or a reaction where the commentary establishes what happened.", "A silent clutch play or subtle on-screen event may never appear in the transcript. Use timestamps from your own notes to check those passages in the source recording. Do not interpret a missing AI candidate as evidence that nothing interesting happened."],
        table: { caption: "Which stream moments need which kind of review", headers: ["Moment", "What to look for", "Review before exporting"], rows: [
          ["Story or opinion", "An opening and a self-contained payoff", "Remove references to earlier chat that viewers cannot see"],
          ["Spoken reaction", "Enough lead-in to understand the reaction", "Keep the event and the reaction in the same cut"],
          ["Silent gameplay", "The actual play in the source footage", "Select manually; speech analysis may miss it"],
          ["Chat response", "The question plus a clear answer", "Preserve context without exposing private information"],
        ] },
        links: [{ href: "/blog/find-best-moments-in-video", label: "Check whether a highlight stands on its own" }, { href: "/blog/how-to-clip-gta-6", label: "Clipping GTA 6 streams? Follow the full workflow" }],
      },
      {
        id: "frame", heading: "3. Keep the important action inside the vertical frame",
        paragraphs: ["A face crop is useful when you are talking to the camera. It can be the wrong choice when the viewer needs a minimap, scoreboard, inventory, or a wide view of the play. Watch the entire candidate with the destination shape selected and adjust the framing in the editor.", "If the action does not survive a crop, use framing that preserves more of the source rather than forcing every moment into a close-up. This workflow does not promise an automatic stacked webcam-and-gameplay layout. A readable wide shot can serve the clip better than a large face that hides the event."],
        bullets: ["Check the beginning, the action itself, and every camera or scene change.", "Make sure captions do not cover game UI or the relevant target.", "Preview on a phone; tiny interface text may be unreadable even when it remains in frame."],
      },
      {
        id: "captions", heading: "4. Correct game names and trim the ending",
        paragraphs: ["Automatic captions can miss usernames, character names, abbreviations, and shouted words. Correct those in the transcript and replay the audio. Keep intentional slang when it matters to the speaker's meaning, but do not leave a transcription error just because it sounds plausible.", "Cut after the event or explanation resolves. If the clip ends with ‘wait until you see what happens,’ include the thing the viewer was asked to wait for. A readable hook should describe the actual situation rather than making a claim the footage does not support."],
        links: [{ href: "/blog/word-by-word-video-captions", label: "Make captions readable without hiding the action" }],
      },
      {
        id: "export", heading: "5. Export for TikTok or YouTube Shorts",
        paragraphs: ["Choose the platform export preset and download the rendered video. Upload the TikTok version yourself. For YouTube, you can also use SupoClip publishing where enabled for your account; scheduled posting requires the appropriate plan and access.", "Keep a simple record of the source VOD, timestamp, topic, and published destination. Compare results for stories, reactions, and explanations separately. That tells you which kind of stream moment your audience values instead of treating every clip as the same experiment."],
      },
    ],
    faqs: [
      { question: "Can SupoClip clip my Twitch stream while I am live?", answer: "Yes, on Creator and Team. Paste your channel link while you're live and clip the last 15 minutes to 2 hours, or keep clipping: a new batch every 30 minutes until the stream ends. On other plans, use a VOD or clip after the broadcast ends." },
      { question: "Will AI detect every gaming highlight?", answer: "No. SupoClip uses the transcript to select moments, so important silent gameplay can be missed. Review visual events manually and inspect the final crop." },
      { question: "Does this post clips directly to TikTok?", answer: "This guide uses downloaded TikTok exports. Do not assume direct TikTok publishing is available; check the connected platforms and access shown in your account." },
    ],
    cta: { title: "Give your next VOD a second life", body: "Import a completed stream, review the spoken highlights, and export the moments that work outside the live broadcast.", label: "Clip my Twitch VOD" },
    related: ["/blog/find-best-moments-in-video", "/blog/word-by-word-video-captions", "/youtube-shorts-clipper"],
  },
  {
    post: post("repurpose-webinar-clips", "How to Repurpose a Webinar into Social Media Clips", "Turn a webinar recording into useful social clips. Select audience questions, preserve slide context, correct technical captions, and create a focused publishing plan.", ["repurpose webinar", "webinar to social media clips", "webinar video clips", "webinar repurposing"], "6 min read"),
    intro: "A webinar is organized for people who agreed to spend time on a topic. A social clip must earn that attention from someone who has not seen the invitation, slides, or introduction. Start with the attendee's problem and keep only the context needed to deliver an answer.",
    sections: [
      {
        id: "inventory", heading: "Map the recording to audience questions",
        paragraphs: ["Look for three types of material: an explanation of a common problem, a demonstration of one task, and an answer from the Q&A. Write the question each possible clip answers. ‘How do I hand off a lead without losing context?’ is a better brief than ‘Clip the CRM webinar.’", "Remove housekeeping, introductions, holding screens, and extended sales setup from your shortlist. A product clip can still sell, but it should show a useful outcome before asking the viewer to book a meeting. Check that speakers and any customer examples are approved for public reuse."],
      },
      {
        id: "generate", heading: "Generate candidates from the video file or source link",
        paragraphs: ["Upload your webinar video to SupoClip, or paste a supported YouTube link. Review the transcript-led candidates against your question list. A useful answer may start in Q&A rather than in the section with the most polished slides.", "Trim a candidate until it contains one problem, one explanation, and a conclusion. Keep necessary conditions: an answer about a specific integration or pricing tier can become misleading if you remove the qualification. When an audience question is not audible, make the subject clear in the spoken answer or choose a more complete passage."],
        links: [{ href: "/blog/find-best-moments-in-video", label: "Evaluate hook, context, payoff, and boundaries" }],
      },
      {
        id: "slides", heading: "Choose framing for the information, not just the speaker",
        paragraphs: ["A face-centered crop is a good fit for a direct answer. A product walkthrough needs the interface, and a chart explanation needs its axes and labels. Inspect every shot where the recording moves between a presenter and a screen share.", "If a slide becomes unreadable in vertical framing, keep more of the source, tighten the cut to the relevant explanation, or prepare a separate simplified visual in your normal editor. Do not cover tiny original text with even more tiny captions. A clip should remain useful on the phone where it will be watched."],
        table: { caption: "Framing decisions for webinar clips", headers: ["Source content", "Keep visible", "Common failure"], rows: [
          ["Presenter answer", "Face and enough body language", "Captions covering the speaker's mouth"],
          ["Chart", "Axes, labels, and the change being explained", "Cropping away the scale that gives a number meaning"],
          ["Product demo", "The action and its result", "A cursor or key control outside the crop"],
          ["Panel discussion", "The active speaker and relevant reactions", "A fixed crop that misses the next speaker"],
        ] },
      },
      {
        id: "review", heading: "Check technical language and the final claim",
        paragraphs: ["Correct product names, acronyms, units, dates, and numbers in the captions. Then compare the final clip with the source around its boundaries. A statement such as ‘this works for all accounts’ may have been followed immediately by an exception you need to retain.", "Use a hook that names the viewer's task. An illustrative title such as ‘Why your demo handoff loses context’ gives a clearer reason to watch than ‘Webinar highlights, part 3.’ Treat that as a title-writing example, not a promise that one phrasing will improve performance."],
        links: [{ href: "/blog/word-by-word-video-captions", label: "Review and style the captions" }],
      },
      {
        id: "publish", heading: "Build a sequence with a useful next step",
        paragraphs: ["Publish clips that answer different questions rather than several excerpts that repeat the same pitch. Link each post to the appropriate next step: the full webinar, a relevant product walkthrough, or a signup page. The destination should deliver what the clip suggests.", "Keep source timestamps and approval notes with the final files. Review actual audience responses and downstream actions before investing in another batch. A clip that produces a useful question from the intended buyer can be more valuable than a broadly entertaining clip with no connection to the product."],
        bullets: ["Choose a platform preset and watch the exported file.", "Verify that the linked resource is public and relevant to this particular clip.", "Give each excerpt a distinct question and takeaway.", "Keep an owner responsible for correcting outdated product claims."],
      },
    ],
    faqs: [
      { question: "Can I use a webinar file instead of a public link?", answer: "Yes. Upload the video recording directly. Check the size and duration limits in your app, and confirm you can reuse speaker and customer material publicly." },
      { question: "Should I crop all webinar clips vertically?", answer: "Choose the format for the destination, but preserve the information the answer depends on. A slide or product interface may need more of the source frame than a talking-head shot." },
      { question: "Should every clip include a sales call to action?", answer: "Use a next step that fits the question the clip answers. Some clips naturally lead to a product page; others are better introductions to the full webinar or a detailed guide." },
    ],
    cta: { title: "Find useful clips in your webinar", body: "Upload a recording, review candidate answers, and turn the clearest moments into captioned social videos.", label: "Repurpose my webinar" },
    related: ["/blog/find-best-moments-in-video", "/blog/word-by-word-video-captions", "/blog/schedule-week-of-youtube-shorts"],
  },
  {
    post: {
      ...post("word-by-word-video-captions", "How to Add Word-by-Word Captions to Short Videos", "Create readable word-by-word captions for Shorts, Reels, and TikTok. Correct the transcript, choose a style, check safe areas, and export with SupoClip.", ["word by word captions", "animated video captions", "add captions to shorts", "automatic video subtitles"], "6 min read"),
      image: { src: "/blog/supoclip-editor.webp", alt: "SupoClip editor with caption styles, word timing, and a vertical video preview", width: 1800, height: 1109 },
    },
    intro: "Word-by-word captions highlight speech as it happens. They help only when the words are accurate, easy to read, and placed where the viewer can see them. Build the style around the recording rather than choosing the busiest animation first.",
    sections: [
      {
        id: "transcribe", heading: "1. Generate a clip and inspect its transcript",
        paragraphs: ["Import a supported video link or upload a video to SupoClip. Once a clip has been generated, open it in the editor and inspect the transcript alongside playback. Word-level timestamps connect the text to the spoken audio.", "Start with accuracy. Check names, numbers, product terms, and words spoken over music or another voice. Listen to an uncertain phrase in its surrounding sentence before changing it. Captions should reflect what was actually said; they should not silently rewrite an ambiguous statement into a more confident claim."],
      },
      {
        id: "correct", heading: "2. Correct the words before styling them",
        paragraphs: ["Use the transcript controls to fix a misheard word and replay that portion of the clip. A spelling correction should not require moving an otherwise correct timestamp. If you rewrite a larger portion of the script, check the resulting synchronization rather than assuming the new text will fit the old cadence.", "Remove distracting transcription artifacts, but retain qualifications that matter to meaning. For an illustrative example, ‘fifteen percent’ and ‘fifty percent’ can both look plausible in a transcript; the audio determines which belongs in the finished clip."],
        example: "editor",
      },
      {
        id: "style", heading: "3. Choose a readable caption style",
        paragraphs: ["Start from a caption preset, then adjust the font, size, colors, position, and active-word highlight. Use a small, consistent palette. Highlighting every word with an aggressive color change can compete with a demonstration or a fast-moving scene.", "Check the least convenient frame, not just a clean still. White text that works against a dark shirt can disappear when the camera cuts to a bright slide. A contrasting background or outline can help, but it should leave the subject visible. Save a style only after you have watched it across a representative clip."],
        bullets: ["Use a font that remains legible at phone size.", "Break captions into short, readable groups rather than filling the width.", "Keep essential text clear of faces, charts, and product controls.", "Apply a saved style consistently, then review exceptions on each clip."],
      },
      {
        id: "safe-area", heading: "4. Preview against platform controls",
        paragraphs: ["Short-form apps place interface elements around and over the video. Use the editor's safe-area preview as a guide, then inspect the exported clip in the actual destination app before publishing. There is no single caption position that works for every app, device, and piece of footage.", "Pay particular attention to the bottom description area and the controls along the side. If the source already contains text, move or simplify the captions so two different messages do not overlap. The right position can change when you switch from a face crop to a wider screen recording."],
        table: { caption: "Caption problems to check in playback", headers: ["Problem", "What to inspect", "Adjustment"], rows: [
          ["Words disappear", "Bright and dark scene changes", "Increase contrast or use a readable background"],
          ["Captions feel late", "The spoken word against its highlight", "Review transcript timing and the final render"],
          ["Text hides the action", "Faces, hands, slides, and game UI", "Move captions or reduce the amount on screen"],
          ["Too much movement", "Animation during fast speech", "Choose a quieter style and shorter text groups"],
        ] },
      },
      {
        id: "export", heading: "5. Export and watch without sound",
        paragraphs: ["Choose the destination preset and render the clip. SupoClip's rendered captions are part of the video image, so they remain visible when you upload the file. Watch the exported version with sound to check synchronization, then without sound to check whether the topic and argument remain understandable.", "Burned-in captions cannot be turned off by a viewer like a separate subtitle track. They also do not replace every accessibility feature a platform may offer. Where you provide additional platform captions, check that the two presentations do not create confusing duplicated text."],
        links: [{ href: "/youtube-shorts-clipper", label: "Finish and export a YouTube Short" }, { href: "/blog/podcast-to-shorts", label: "Use captions in a podcast clipping workflow" }],
      },
    ],
    faqs: [
      { question: "Can I correct automatically generated captions?", answer: "Yes. Review the transcript in the clip editor, correct misheard words, and check playback before exporting. Recheck timing after larger script changes." },
      { question: "Do I need a different style for every platform?", answer: "You can reuse a visual style, but inspect placement and readability in each destination. Platform controls and the footage itself can require different caption positions." },
      { question: "Will viewers be able to turn these captions off?", answer: "Captions rendered into the video image stay visible. They are different from a separate subtitle track that a platform can let viewers enable or disable." },
    ],
    cta: { title: "Make your next clip easier to follow", body: "Generate a clip, correct the transcript, and create a caption style that stays readable on a phone.", label: "Create a captioned clip" },
    related: ["/blog/podcast-to-shorts", "/blog/twitch-vod-to-shorts", "/blog/repurpose-webinar-clips"],
  },
  {
    post: { ...post("schedule-week-of-youtube-shorts", "How to Create and Schedule a Week of YouTube Shorts", "Build a weekly Shorts workflow from one recording: choose distinct clips, finish captions, connect YouTube, schedule eligible posts, and verify publication.", ["schedule YouTube Shorts", "week of shorts from one video", "YouTube Shorts workflow", "batch create shorts"], "6 min read"), updatedAt: "2027-01-01" },
    intro: "Batching Shorts works when you finish the editorial decisions before filling a calendar. One recording may contain enough distinct ideas for a week, or it may contain only two worth posting. Let the material determine the number, then build a schedule you can review and maintain.",
    sections: [
      {
        id: "shortlist", heading: "Choose distinct ideas from one recording",
        paragraphs: ["Import a podcast, interview, tutorial, or webinar into SupoClip. Review the suggested candidates and give each useful moment a one-sentence takeaway. If two candidates teach the same lesson, keep the clearer one before looking for another angle.", "Do not set a quota that forces weak clips into the week. A consistent workflow can include days without a post. Keep a small reserve of approved clips so an unavailable source or a last-minute correction does not force you to publish something unfinished."],
        links: [{ href: "/blog/find-best-moments-in-video", label: "Select complete, useful moments" }],
      },
      {
        id: "finish", heading: "Finish the clips before assigning dates",
        paragraphs: ["For each selected moment, check the opening, context, ending, transcript, and vertical framing. Export or complete the render needed for publishing. Watch the finished file rather than relying only on the editor preview.", "Write a title around the specific idea in that clip. Review any AI-drafted title and description for accuracy, especially names, numbers, and claims. A week of clips from one interview should feel like several useful answers, not the same teaser repeated on different days."],
        bullets: ["One distinct takeaway per clip.", "Caption spelling and synchronization checked.", "Framing reviewed through scene changes.", "Final title and description match what the clip actually says."],
      },
      {
        id: "calendar", heading: "Arrange a simple weekly sequence",
        paragraphs: ["The example below is an illustrative planning template, not a tested best-time-to-post recommendation. Replace the topics with the moments your source actually contains. Use your channel's audience data to choose times, then keep the schedule simple enough to maintain."],
        table: { caption: "Example weekly sequence from one source recording", headers: ["Slot", "Editorial role", "Question before approval"], rows: [
          ["Monday", "Introduce a common problem", "Does a new viewer recognize the situation?"],
          ["Tuesday", "Explain a practical step", "Can someone apply the advice?"],
          ["Wednesday", "Show an example", "Is the result visible or clearly explained?"],
          ["Thursday", "Answer an objection", "Have we preserved important conditions?"],
          ["Friday", "Share a different lesson", "Is this distinct from the earlier clips?"],
        ] },
        links: [{ href: "/youtube-shorts-planner", label: "Build and download your weekly Shorts calendar" }, { href: "/blog/podcast-to-shorts", label: "Create the batch from a video podcast" }],
      },
      {
        id: "connect", heading: "Connect YouTube and check publishing access",
        paragraphs: ["Where social publishing is enabled for your account, open Settings → Social and connect the intended YouTube account. Confirm the channel before posting, especially when you manage more than one. Use the connection and access status shown in your app as the source of truth.", "On the hosted product, immediate YouTube publishing is available on Pro and scheduled posting is a Creator feature when publishing is enabled. Self-hosted deployments also need the platform integration and publishing access configured. A paid plan alone does not configure a deployment's YouTube credentials."],
        links: [{ href: "/#pricing", label: "Check current hosted plans" }],
      },
      {
        id: "schedule", heading: "Schedule, then verify the actual result",
        paragraphs: ["Open a finished clip's publishing controls, select the connected YouTube account, and review the title and description. Enable scheduling, choose the intended date and time, and double-check the time displayed before submitting. The displayed time should match the publishing time you intended; check your device's timezone if it does not.", "Confirm that the post appears in the scheduled list. After the due time, check its status and the video on the actual channel. If a post fails, read the error and verify the connection before retrying. Check the existing post or platform result first so a retry does not create an accidental duplicate."],
        bullets: ["Use the scheduled-post controls to cancel a post you no longer want to send.", "Keep exported files as a fallback if the publishing connection needs attention.", "For TikTok or Reels, use exports and the destination platform's available publishing workflow.", "Review which topics earn useful viewing and audience responses before filling the next week."],
        links: [{ href: "https://support.google.com/youtube/answer/15424877", label: "YouTube's current Shorts format guidance" }],
      },
    ],
    faqs: [
      { question: "Can I schedule Shorts with SupoClip?", answer: "Where YouTube publishing is enabled for your account, eligible users can schedule finished clips. On the hosted service, scheduling is a Creator feature. Availability also depends on the deployment's publishing configuration." },
      { question: "Do I need seven clips for a weekly workflow?", answer: "No. Schedule only distinct clips that are complete and useful. A smaller batch can be more appropriate than filling every day with repetitive material." },
      { question: "What if scheduling is unavailable in my account?", answer: "Export the finished videos and use the publishing controls available in YouTube Studio. Check your plan, connection, and deployment access before expecting SupoClip's scheduling controls to appear." },
    ],
    cta: { title: "Build your next batch of Shorts", body: "Start with one recording and finish a shortlist of clips. Then publish or schedule through the options available to your account.", label: "Create my Shorts batch" },
    related: ["/blog/podcast-to-shorts", "/youtube-shorts-clipper", "/blog/repurpose-webinar-clips"],
  },
  {
    post: {
      ...post("open-source-video-clippers", "Open-Source OpusClip Alternatives You Can Self-Host", "SupoClip, AutoClip, OpenShorts, Clipsmith, FunClip and Clips AI compared: what each one does, how you install it, whether it runs offline, and what its license allows.", ["open source OpusClip alternative", "self hosted OpusClip alternative", "open source video clippers", "SupoClip vs OpenShorts", "SupoClip vs AutoClip"], "6 min read"),
      eyebrow: "Open-source comparison", category: "Comparison", updatedAt: "2026-12-28",
    },
    intro: "The main self-hosted alternatives to OpusClip are SupoClip, AutoClip, OpenShorts and Clipsmith. All four take a long video and return captioned vertical clips. SupoClip is a browser app with a timeline editor and an optional hosted version. AutoClip is a desktop app. OpenShorts is a web dashboard you run with Docker. Clipsmith is a small local tool for ordinary laptops.",
    sections: [
      {
        id: "compare", heading: "The options side by side",
        paragraphs: ["We build SupoClip, so read this knowing that. The facts come from each project's own README and license, read on December 28, 2026. We did not run the tools against each other, so nothing here ranks speed or clip quality."],
        table: { caption: "Self-hosted AI video clippers, from their own documentation on December 28, 2026", headers: ["Project", "What you get", "How you run it", "Works without cloud AI", "License"], rows: [
          ["SupoClip", "Browser app: scored clip picks, 9:16 face framing, word-synced captions, timeline editor, publishing and an API", "Docker Compose, or the paid hosted and iOS apps", "Yes, with Whisper and Ollama", "SupoClip Noncommercial 1.1: free for noncommercial use and for individual creators, including monetized channels"],
          ["AutoClip (zhouxiaoka)", "Desktop app: clip picks, reframing, captions, covers, scheduling and an MCP server", "Installer for Apple Silicon Macs and Windows, or Docker", "Yes, with Whisper and Ollama or LM Studio", "MIT"],
          ["OpenShorts", "Web dashboard: 3 to 15 clips per video, face tracking, split screen, captions, a clip editor, AI-actor videos, an API and an MCP server", "Docker, or its hosted version", "Yes, for picking clips, with a local model", "MIT"],
          ["Clipsmith", "Local web page: ranked 30 to 60 second clips, face framing, word-by-word captions and YouTube posting", "Python, ffmpeg and Ollama, or Docker", "Yes, by default", "MIT"],
          ["FunClip", "Local web page: transcribe, then cut by text or speaker. No vertical reframing", "Python", "Yes, for cutting by text or speaker", "MIT"],
          ["Clips AI", "Python library for finding clips and resizing to follow speakers. No captions", "Python code you write", "Yes, but resizing needs a Hugging Face token", "MIT"],
        ] },
      },
      {
        id: "choose", heading: "Which one to pick",
        paragraphs: ["Start from how you want to work and what you will do with the clips."],
        bullets: [
          "You want an editor, publishing and clipping in one browser app: SupoClip.",
          "You may stop running a server one day and want the same app hosted: SupoClip or OpenShorts.",
          "You want an installer and no Docker: AutoClip.",
          "You clip for clients or a company and need a license that allows it without asking: AutoClip, OpenShorts or Clipsmith, all MIT.",
          "You have a laptop with no GPU and want everything offline: Clipsmith.",
          "You are writing your own pipeline: Clips AI.",
        ],
      },
      {
        id: "supoclip", heading: "SupoClip",
        paragraphs: ["SupoClip takes a YouTube, Twitch or Kick link or an uploaded file. It transcribes the video, scores the strongest moments for hook, engagement, value and shareability, and renders them as 9:16 clips with word-synced captions. Each clip opens in an editor where you can trim, split, merge, fix captions and change the framing. It can also make a numbered series, a recap, a trailer, or clips about one topic.", "A self-hosted copy adds no watermark and has no plan limits. You choose the AI: OpenAI, Google, Anthropic, OpenRouter or a local Ollama model for picking clips, and AssemblyAI, Soniox or local Whisper for transcription. You run the web app, API, worker, PostgreSQL and Redis, which Docker Compose starts together.", "The license is the main reason to choose something else. The source is public, and individual creators can earn from their clips without asking. Companies, agencies and client work need written permission, so it does not meet the Open Source Initiative's definition of open source."],
        links: [{ href: "https://github.com/FujiwaraChoki/supoclip", label: "SupoClip source code" }, { href: "/blog/self-host-supoclip-docker", label: "Install SupoClip with Docker" }, { href: "/demo", label: "See real SupoClip clips" }],
      },
      {
        id: "alternatives", heading: "AutoClip, OpenShorts and Clipsmith",
        paragraphs: ["AutoClip from zhouxiaoka had the most GitHub stars of these projects when we checked, about 25,500. It ships installers for Apple Silicon Macs and 64-bit Windows, takes links, files and stream replays, and also targets Douyin and Xiaohongshu. A separate, smaller project by artbyjazi is also called AutoClip, so check which one a guide means.", "OpenShorts had about 10,900 stars. Besides clipping, it makes marketing videos with AI actors and writes YouTube titles and thumbnails. Its README estimates 5 to 8 minutes of CPU time for an 8-minute video. Its hosted version has a watermarked free plan.", "Clipsmith is much newer and smaller. It uses a local Qwen model through Ollama by default, so it needs no API key. Its README reports about 10 minutes for a 12-minute video on a 4-core laptop."],
        links: [{ href: "https://github.com/zhouxiaoka/autoclip", label: "AutoClip repository" }, { href: "https://github.com/mutonby/openshorts", label: "OpenShorts repository" }, { href: "https://github.com/AbdulSamad94/clipsmith", label: "Clipsmith repository" }],
      },
      {
        id: "building-blocks", heading: "FunClip, Clips AI and Auto-Editor",
        paragraphs: ["These solve part of the job. FunClip is good for cutting an exact passage out of a transcript, but you reframe the result elsewhere. Clips AI is a library for developers, and its repository has not changed since January 2024. Auto-Editor removes silence and dead time from a recording; it does not look for highlights."],
        links: [{ href: "https://github.com/modelscope/FunClip", label: "FunClip repository" }, { href: "https://github.com/ClipsAI/clipsai", label: "Clips AI repository" }, { href: "https://github.com/WyattBlue/auto-editor", label: "Auto-Editor repository" }],
      },
      {
        id: "test", heading: "Test two of them on your own video",
        paragraphs: ["Use one recording you know well and have permission to process. It takes an afternoon and tells you more than any feature table."],
        steps: ["Write down three moments you would clip yourself.", "Run the same video through both tools with their documented settings.", "Check whether each one found your moments, and whether clips start and end on complete thoughts.", "Watch the crop when speakers change, and look for caption errors on names.", "Count the minutes you spend fixing each clip before you would post it."],
        links: [{ href: "/blog/free-opusclip-alternatives", label: "Compare hosted free plans too" }],
      },
    ],
    faqs: [
      { question: "What is the best open-source alternative to OpusClip?", answer: "It depends on how you want to work. SupoClip is a full browser app with a timeline editor, publishing and an optional hosted version. AutoClip is a desktop app you install. OpenShorts is a Docker dashboard that also makes AI-actor videos. If you need a license that allows company or client work without asking, choose AutoClip or OpenShorts, which are MIT-licensed." },
      { question: "Is SupoClip open source?", answer: "SupoClip's source code is public on GitHub, and you can self-host and modify it. Its license is free for noncommercial use and for individual creators, including on monetized channels. Companies and client work need written permission, so it is not open source by the Open Source Initiative's definition." },
      { question: "Can I run an OpusClip alternative completely offline?", answer: "Yes, for uploaded files. SupoClip, AutoClip and Clipsmith can transcribe with a local Whisper model and pick clips with a local language model. You need internet access to install them and to download videos from links." },
      { question: "Do self-hosted clippers add a watermark?", answer: "SupoClip, OpenShorts and Clipsmith say they add none when you run them yourself. OpenShorts' hosted free plan does add one." },
      { question: "Is self-hosting free?", answer: "The software costs nothing within its license. You still supply the computer, and cloud AI providers charge for what you use. Local models avoid that cost but run slower on a weak machine." },
    ],
    cta: { title: "Try SupoClip", body: "Install it with Docker on your own computer, or use the paid hosted app.", label: "Start with SupoClip" },
    related: ["/open-source-video-clipper", "/blog/self-host-supoclip-docker", "/blog/supoclip-vs-opusclip"],
  },
  {
    post: {
      ...post(
        "manage-short-form-content-for-five-clients",
        "How to Manage Short-Form Content for Five Clients",
        "Run a repeatable weekly short-form workflow for five podcast or video clients: plan source-minute budgets, organize show briefs, share clean approval links, and ship without cross-client mistakes.",
        ["manage short-form content for multiple clients", "agency short form video workflow", "podcast clipping agency workflow", "manage 5 clients shorts reels tiktok", "client approval workflow video clips"],
        "3 min read",
      ),
      eyebrow: "Agency workflow",
      publishedAt: "2026-12-28",
      updatedAt: "2026-12-28",
    },
    intro: "Five weekly shows can fit in one editing calendar. The difficult part is keeping each brand, approval and destination straight when a producer sends a last-minute change. Here is a four-week example with 22 short videos due each week.",
    sections: [
      {
        id: "capacity", heading: "1. Count the minutes you receive",
        paragraphs: ["Add the length of each source recording before quoting the job. These five shows total 260 minutes each week. That becomes 1,040 minutes over four weeks or 1,300 over five. With a 1,500-minute Creator allowance, a fifth week leaves 200 minutes for extra recordings and repeat runs."],
        table: {
          caption: "One editor, five shows and four weekly deliveries",
          headers: ["Show", "Weekly input", "Four weeks", "Weekly output", "Delivery"],
          rows: [
            ["Founder podcast", "60 min", "240 min", "5 Shorts", "YouTube"],
            ["Customer interviews", "45 min", "180 min", "4 clips", "Approved files"],
            ["Coaching show", "50 min", "200 min", "5 clips", "TikTok"],
            ["Design roundtable", "60 min", "240 min", "4 Reels", "Instagram exports"],
            ["Engineering vlog", "45 min", "180 min", "4 Shorts", "YouTube"],
          ],
        },
      },
      {
        id: "brand-system", heading: "2. Keep a one-page brief per show",
        paragraphs: ["For every show, save the approved font, caption size and position, brand colors, recurring spellings and one reference export. Give the brief a review date. When the brief changes, check a single new export on a phone before restyling the rest."],
        bullets: ["Name folders by show, episode and delivery date.", "Keep working files separate from approved exports.", "Record who can approve the cut and which account should publish it."],
      },
      {
        id: "cadence", heading: "3. Leave room for revisions",
        paragraphs: ["Start with the shows that need the longest review. While the next source processes, watch the previous cuts with sound on and then muted."],
        table: {
          caption: "A sample week with a one-day client review window",
          headers: ["Day", "Production", "Review and delivery"],
          rows: [
            ["Monday", "Process the podcast and interviews", "Send both shortlists"],
            ["Tuesday", "Cut coaching and design clips", "Collect Monday feedback"],
            ["Wednesday", "Prepare the vlog", "Deliver the first two shows"],
            ["Thursday", "Correct captions and crops", "Confirm remaining approvals"],
            ["Friday", "Check all 22 exports", "Confirm destinations and record next dates"],
          ],
        },
      },
      {
        id: "approval", heading: "4. Send each client the right version",
        paragraphs: ["A read-only task link can expose the whole set of results. Open it in a signed-out browser and check every clip before sending. If only a few clips are approved for review, send those exported files separately.", "Ask for one reply per version with the clip title, timestamp and requested change. After an edit, confirm the new version with the approver before scheduling."],
        links: [{ href: "/blog/word-by-word-video-captions", label: "Review caption timing and spelling" }],
      },
      {
        id: "isolation", heading: "5. Separate access from publishing",
        paragraphs: ["A solo editor can use Creator. Team includes three seats, a shared clip library and 60 pooled hours for $69 a month. Give each client a separate account if they require isolated access or billing.", "Before publishing, read the show name and destination back against the brief. For Instagram, export the Reel for upload. For scheduled YouTube or TikTok posts, confirm the channel, time zone and final status."],
      },
    ],
    faqs: [
      { question: "What if two clients deliver extra episodes?", answer: "Two more hour-long recordings add 120 minutes. In the five-week example that leaves 80 minutes on Creator. Check current usage before promising another batch." },
      { question: "Can an agency self-host for free?", answer: "The individual creator exception covers your own channels. For client work, use a hosted subscription or obtain written permission for commercial self-hosting." },
    ],
    cta: { title: "Start with one show", body: "Test a complete review cycle with one episode before adding the other four.", label: "Try a first clip" },
    related: ["/blog/tiktok-publishing-is-live", "/blog/automate-weekly-podcast-workflow", "/blog/how-much-time-does-ai-clipping-actually-save"],
  },
  {
    post: {
      ...post(
        "automate-weekly-podcast-workflow",
        "How to Automate a Weekly Podcast Workflow",
        "Queue podcast highlights with the SupoClip REST API or an MCP assistant, avoid duplicate submissions and keep an editor in charge of publishing.",
        ["automate weekly podcast workflow", "podcast clipping automation", "supoclip api", "supoclip mcp server", "automate podcast to shorts", "ai podcast workflow"],
        "3 min read",
      ),
      eyebrow: "Automation workflow",
      publishedAt: "2026-12-28",
      updatedAt: "2026-12-28",
    },
    intro: "A weekly show needs one trigger and one person who can stop a bad cut. Automate the handoff from a finished recording to a shortlist, then ask an editor to approve the files and publishing schedule.",
    sections: [
      {
        id: "no-code", heading: "1. Run the first episode by hand",
        paragraphs: ["Paste an episode link or upload your recording. Choose Highlights and add a repeatable instruction such as ‘Look for concrete lessons and mistakes. Skip sponsor reads.’ Save that instruction with your show notes.", "Check each clip for a complete opening, accurate names and a usable crop. On Creator or Team, schedule approved clips for YouTube or TikTok. Confirm the result on the destination before repeating the workflow."],
        links: [{ href: "/blog/schedule-week-of-youtube-shorts", label: "Plan a week of Shorts" }],
      },
      {
        id: "api", heading: "2. Queue new episodes with the REST API",
        paragraphs: ["Have your scheduler check the show feed for a new, approved video. Store the episode identifier alongside the returned task identifier. Skip episodes already queued. After an interrupted request, check the task list before trying again to avoid processing a recording twice.", "Create a key in Settings and load it from your scheduler’s secret store as SUPOCLIP_API_KEY. Set EPISODE_URL to a supported video link. This example needs curl and jq. Submitting an episode uses your processing allowance."],
        code: {
          label: "Queue highlights for one episode",
          body: `set -eu
: "$SUPOCLIP_API_KEY" "$EPISODE_URL"
jq -n --arg url "$EPISODE_URL" '{
  source: {url: $url},
  workflow: "highlights",
  clip_length: "medium",
  instructions: "Choose concrete lessons. Skip sponsor reads."
}' | curl --fail-with-body -sS https://api.supoclip.com/tasks/ \\
  -H "Authorization: Bearer $SUPOCLIP_API_KEY" \\
  -H "Content-Type: application/json" --data-binary @-`,
        },
        bullets: ["Use the returned identifier to check GET /tasks/{task_id} until the job completes or fails.", "Send the results to the editor. Pause on errors and check the source, permissions and remaining minutes before retrying."],
      },
      {
        id: "mcp", heading: "3. Use an assistant as an alternative",
        paragraphs: ["If your assistant supports MCP, connect https://mcp.supoclip.com/mcp and sign in. Use this route instead of submitting the same recording again through the API.", "Try this instruction with your episode link. “Check my remaining minutes and recent tasks. If this episode is new and fits, make highlights, wait for completion and list each clip with its timestamp. Leave all clips unpublished.”"],
      },
      {
        id: "review", heading: "4. Give the editor a deadline",
        paragraphs: ["For a Tuesday episode, queue the recording on Monday once the producer signs off. On Tuesday morning, review the shortlist against the original. Reserve Wednesday for corrections. Schedule the approved clips only after a final check of the destination account."],
      },
    ],
    faqs: [
      { question: "Does the API check my feed automatically?", answer: "Your scheduler detects a new episode and sends the request. SupoClip processes the supplied video." },
      { question: "What if the episode arrives late?", answer: "Move the review date with it. Skip a publishing slot when no approved clip is available." },
    ],
    cta: { title: "Try a weekly workflow", body: "Start with one recording and check the shortlist before connecting your scheduler.", label: "Create a shortlist" },
    related: ["/blog/podcast-to-shorts", "/blog/manage-short-form-content-for-five-clients", "/blog/schedule-week-of-youtube-shorts"],
  },
  {
    post: {
      ...post(
        "how-much-time-does-ai-clipping-actually-save",
        "How Much Time Does AI Clipping Actually Save?",
        "Learn how to separate unattended processing time from active editing minutes, inspect a timed Creative Commons interview run, and test your own episodes with a stopwatch.",
        ["how much time does ai clipping save", "ai video clipping time saved", "manual video editing vs ai clipping", "podcast clipping workflow time", "is ai video clipping worth it"],
        "4 min read",
      ),
      eyebrow: "Time breakdown",
      publishedAt: "2026-12-28",
      updatedAt: "2026-12-28",
      image: { src: "/clips/articles/ton-source.jpg", alt: "A speaker in the interview used for the local timing test", width: 960, height: 540 },
    },
    intro: "A fast render tells you little about how long an editor spent on a clip. To estimate the savings on a weekly show, time the work you do yourself and count only the videos you would publish.",
    sections: [
      {
        id: "measured-run", heading: "What we measured on an 11-minute interview",
        paragraphs: ["We timed two parts of a local run on an 11 minute, 41 second Creative Commons interview. The request for ten highlights timed out during analysis after ten minutes. We timed rendering separately using three selected passages. These measurements cannot establish an end-to-end speed or a saving over manual editing."],
        table: {
          caption: "Local processing on one recording, December 2026",
          headers: ["Stage", "Wall time", "Result"],
          rows: [
            ["Audio preparation and transcription", "164.9 seconds", "1,764 timed words with Whisper small on CPU"],
            ["Ten-clip selection", "600 seconds", "Timed out using a local 27B model"],
            ["Concurrent rendering", "12.9 seconds", "Three captioned vertical 1080p files totaling 118.7 seconds"],
          ],
        },
      },
      {
        id: "editing", heading: "Count the work after rendering",
        paragraphs: ["The examples below are earlier reviewed exports from the same interview. Compare the cut starting at 08:04 with the original. Try starting eleven seconds later and listen for the context that disappears. An editor still needs to choose that boundary, check the captions and review the crop.", "Keep machine wait separate from hands-on work. A producer can review another show during transcription, but the wait still matters when the client expects delivery in an hour."],
      },
      {
        id: "stopwatch", heading: "Measure active minutes per approved clip",
        paragraphs: ["Set the same brief for both methods. For example, ask for five captioned vertical clips with complete answers, accurate names and no sponsor reads. Give two editors the same recording independently, or alternate methods across comparable episodes so knowing the timestamps does not favor the second attempt."],
        steps: ["Time selection, trimming, framing, caption correction, review and delivery. Pause the active timer during unattended processing.", "Record elapsed time separately. Include retries, rejected cuts and the time spent learning a new setup.", "Apply the same acceptance criteria. Divide total active minutes by the number of approved clips. If none pass, record a failed run.", "Subtract assisted minutes per approved clip from manual minutes per approved clip. Repeat on several episodes."],
        table: {
          caption: "Worked example using hypothetical times",
          headers: ["Method", "Active minutes", "Approved clips", "Minutes per clip"],
          rows: [["Manual", "100", "5", "20"], ["Assisted", "60", "4", "15"]],
        },
      },
      {
        id: "interpret", heading: "Decide whether the result is useful",
        paragraphs: ["The example saves five minutes per approved clip but falls one clip short of the brief. Include the cost of finishing that fifth cut before promising a delivery time. Compare interviews separately from visual demonstrations, where a transcript can miss the most important action."],
      },
    ],
    faqs: [
      { question: "How much time did the local test save?", answer: "We did not time a manual edit or a hosted run. The local timings cover specific processing stages only." },
      { question: "Should I include caption corrections?", answer: "Yes. Count every correction and replay required to meet the publishing standard, even on clips you eventually discard." },
    ],
    cta: { title: "Time one episode", body: "Use your own footage and record how long it takes to approve the first clip.", label: "Try a first clip" },
    related: ["/blog/supoclip-vs-opusclip", "/blog/podcast-to-shorts", "/blog/manage-short-form-content-for-five-clients"],
  },
];

export function getCreatorGuide(slug: string, locale?: string): CreatorGuide | undefined {
  const base = creatorGuides.find((guide) => guide.post.slug === slug);
  if (!base) return undefined;
  const resolved = resolveContentLocale(base.post.languages, locale);
  if (resolved === "en") return base;
  const localized = getLocalizedCreatorGuideContent(slug, resolved);
  if (!localized) return base;
  return {
    ...base,
    post: {
      ...base.post,
      title: localized.post.title,
      description: localized.post.description,
      eyebrow: localized.post.eyebrow,
      category: localized.post.category,
      readingTime: localized.post.readingTime,
      summary: localized.post.summary,
      keywords: localized.post.keywords ?? base.post.keywords,
      image: base.post.image
        ? { ...base.post.image, alt: localized.post.imageAlt ?? base.post.image.alt }
        : undefined,
    },
    intro: localized.intro,
    sections: localized.sections,
    faqs: localized.faqs,
    cta: localized.cta,
  };
}
