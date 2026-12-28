import Link from "next/link";

import { ArticleShell } from "@/components/articles/article-shell";
import { CLIPPER_SOURCES } from "@/components/articles/clipper-sources";
import { ComparisonTable } from "@/components/articles/comparison-table";
import type { BlogPost } from "@/lib/blog-posts";
import { SELF_HOSTING_GUIDE_HREF } from "@/lib/marketing-links";

const { klap, vizard, supoclip } = CLIPPER_SOURCES;
const docs = `${supoclip.repo}/blob/main/docs`;

export function KlapAlternativeArticle({ post }: { post: BlogPost }) {
  return (
    <ArticleShell
      post={post}
      breadcrumb="Klap alternative"
      toc={[["framing", "Framing"], ["audition", "Three test cuts"], ["time", "Time per Short"], ["faq", "FAQ"]]}
      faqs={[
        { question: "Should I switch for split screen alone?", answer: "No. Both tools offer ways to show two people. Check whether each keeps the right reaction visible when voices overlap on your set." },
        { question: "What if I only have one wide camera?", answer: "Test a moment when both people lean away from the table. If a tight crop loses a face, compare the full-width fit on a phone before deciding to use it for the whole interview." },
      ]}
      cta={{ title: "Inspect the cuts yourself", body: "Watch finished SupoClip clips before uploading an episode.", label: "Watch examples", href: "/examples" }}
    >
      <h2 id="framing">When is SupoClip worth trying instead of Klap?</h2>
      <p>
        Keep Klap if you already like its first pass and rarely open an editor. <a href={klap.home}>Klap lists split screen, screencast and gaming layouts</a> and accepts files or YouTube links. If your producer still spends Friday rebuilding every interview cut, try SupoClip on one difficult exchange before moving the show.
      </p>
      <p>
        SupoClip’s <a href={`${docs}/automatic-framing.md`}>vertical framing</a> can switch between a single speaker and stacked panels within a shot. That helps when a quiet listener becomes part of the story. It can also be distracting if a quick “right” causes a change just before the punchline. Watch the listener on the second pass, even if the speaker looks perfect.
      </p>
      <h2 id="audition">Give both tools the same three cuts</h2>
      <p>
        Use the same original recording, with the same audio mix. Before generating anything, mark three moments you would actually publish. Write down the opening and closing words so you can tell a missed highlight from a good selection with a bad crop.
      </p>
      <ComparisonTable
        caption="A producer’s scorecard for one episode"
        headers={["Moment", "Pass condition", "Count as a repair"]}
        rows={[
          ["Guest interrupts the question", "The setup still explains the answer", "Moving the start back to recover the subject"],
          ["Host silently shakes their head", "The reaction is visible before the guest finishes", "Restoring the second face or changing layout"],
          ["Both speakers laugh", "The final word is audible and the next question stays out", "Trimming the tail or correcting a stray caption"],
        ]}
      />
      <p>
        For a missing moment, record a miss rather than giving the tool credit for an unrelated fourth clip. For a rough cut, open <a href={`${docs}/editor.md`}>Clip Studio</a>, adjust the trim handles and fix any mistimed words. Time the work through the final phone preview. Include the time spent rejecting near-duplicates.
      </p>
      <h2 id="time">Compare minutes per finished Short</h2>
      <p>
        Suppose one batch takes 18 minutes to review and yields two usable Shorts. Another takes 21 minutes and yields three. The slower batch wins on editing time: seven minutes per Short instead of nine. These are sample numbers, not results from either product. If the sponsor requires a specific answer, missing that answer disqualifies a batch regardless of the average.
      </p>
      <p>
        Repeat with a remote interview before switching a mixed-format show. Then check the <Link href="/blog/supoclip-vs-opusclip-klap-vizard">four-way plan comparison</Link> against your actual episode volume and use the <Link href="/blog/podcast-to-shorts">podcast workflow</Link> for the first full batch.
      </p>
    </ArticleShell>
  );
}

export function VizardAlternativeArticle({ post }: { post: BlogPost }) {
  return (
    <ArticleShell
      post={post}
      breadcrumb="Vizard alternative"
      toc={[["deadline", "Project expiry"], ["handoff", "Thursday handoff"], ["revision", "Monday revision"], ["faq", "FAQ"]]}
      faqs={[
        { question: "Can I remove a baked-in watermark by importing an export?", answer: "Importing a rendered file preserves the pixels in it. Use your original recording and recreate the cut, or check your export options with Vizard." },
        { question: "Do I need to move every old webinar?", answer: "Start with recordings that still need revisions. For approved work, keep the master and approved export under your retention policy instead of recreating finished edits." },
      ]}
      cta={{ title: "Test a revision", body: "Start with a short recording you have permission to edit and share.", label: "Try hosted SupoClip" }}
    >
      <h2 id="deadline">Will the project outlast the review?</h2>
      <p>
        If you finish the same day and can use a watermarked file, staying on Vizard may be the simplest choice. <a href={vizard.freePlan}>Vizard’s free-plan help page</a> lists a three-day project lifetime, a watermark and upload limits of 1 GB and 60 minutes. Availability varies by region. A 45-minute webinar can fit the time limit and still exceed the file limit.
      </p>
      <p>
        A Thursday morning project with a Monday morning review needs four days. If you like your existing editor, check <a href={vizard.pricing}>Vizard’s paid plans</a> for the storage period you need before migrating. Consider SupoClip if you want to revise timed words and cuts in a saved draft, or run the storage yourself. Test the actual review interval before relying on either service.
      </p>
      <h2 id="handoff">Thursday: save enough to rebuild one answer</h2>
      <p>
        Imagine a presenter says “fifteen percent” while the transcript reads “fifty percent.” The reviewer needs the original audio, not just a screenshot of the caption. Keep these items together in a location approved for the recording:
      </p>
      <ol>
        <li><strong>The master.</strong> Save the exact recording you clipped. A replay with the opening music removed will shift every timestamp.</li>
        <li><strong>A cut list.</strong> For example: 18:12–18:47, starting at “For returning customers” and ending after “in the first month.” Note any pauses you removed.</li>
        <li><strong>A review copy.</strong> Mark it as a draft. Ask the speaker to identify the word, the intended spelling and whether the slide agrees with the audio.</li>
      </ol>
      <h2 id="revision">Monday: make the correction and reopen the draft</h2>
      <p>
        In SupoClip, open Edit on the generated clip. Use <a href={`${docs}/editor.md`}>Captions in Clip Studio</a> to correct the word and check its timing. If the speaker actually said the wrong number, don’t silently change the subtitle. Request a corrected recording or cut the claim. Watch the new export with sound and then muted.
      </p>
      <p>
        Close the editor, reopen it and confirm the correction survived. Download the approved file separately. A draft saves editing decisions; it isn’t a backup of the source. If storage control is why you’re moving, read the <Link href="/blog/self-hosted-video-clipping">self-hosting checklist</Link> first. Company and client work require prior written permission under the <a href={supoclip.license}>source license</a>.
      </p>
      <p>For the next event, use the <Link href="/blog/repurpose-webinar-clips">webinar clipping guide</Link> to choose answers that make sense without the slide deck.</p>
    </ArticleShell>
  );
}

export function LocalClippingArticle({ post }: { post: BlogPost }) {
  return (
    <ArticleShell
      post={post}
      breadcrumb="Self-hosted video clipping"
      toc={[["path", "Data path"], ["models", "Model settings"], ["test", "Offline check"], ["faq", "FAQ"]]}
      faqs={[
        { question: "Does using Ollama keep the audio local?", answer: "No. Ollama handles model requests separately from speech recognition. Check the transcription provider and the location of the machine running it." },
        { question: "Can I run this for paying clients?", answer: "The individual creator exception does not cover ordinary client editing. Obtain prior written permission for commercial client work before deploying the source for that purpose." },
      ]}
      cta={{ title: "Set up a test instance", body: "Use a disposable recording before bringing in your archive.", label: "Docker setup guide", href: SELF_HOSTING_GUIDE_HREF }}
    >
      <h2 id="path">Start with the file you want to protect</h2>
      <p>
        A self-hosted SupoClip installation can still send audio to a transcription service. If your rule is “no raw footage outside the studio,” decide whether that includes voices, transcripts and thumbnails too. A transcript of an unreleased interview may contain the entire story even without a single frame.
      </p>
      <ComparisonTable
        caption="Follow one file upload through SupoClip"
        headers={["Stage", "Data to account for", "What to check"]}
        rows={[
          ["Upload and render", "Original, working copies, previews and exports", "Location of the worker, local volumes and any S3 bucket"],
          ["Speech recognition", "Extracted audio and timed words", "Transcription provider and model files"],
          ["Highlight selection", "Transcript passages and instructions", "Main model, review models and their endpoints"],
          ["Editing", "Drafts, thumbnails and finished media", "PostgreSQL, media storage and backups"],
        ]}
      />
      <h2 id="models">Check the worker, not just the web app</h2>
      <p>
        The <a href={supoclip.compose}>Compose configuration</a> defaults to AssemblyAI for transcription. For local speech recognition, set <code>TRANSCRIPTION_PROVIDER=whisper</code> and make sure the worker has Whisper and the selected model available. Changing the language model alone won’t change where speech recognition happens.
      </p>
      <p>
        For highlight selection, set <code>LLM</code> to <code>ollama:</code> followed by the installed model name. Check where <code>OLLAMA_BASE_URL</code> actually points from inside the worker. A local model on a second machine still receives text over the network. Review overrides such as <code>FAST_LLM</code>, <code>RERANK_LLM</code> and <code>CLIP_EDGE_LLM</code> in the <a href={supoclip.config}>configuration reference</a>.
      </p>
      <p>
        With <code>MEDIA_STORAGE=local</code>, check the mounted disk and its backup destination. If you split the API and worker across machines, don’t depend on either machine’s temporary directory. The <a href={`${docs}/media-storage.md`}>storage guide</a> explains which files go to a bucket and which edits live in the database.
      </p>
      <h2 id="test">Run a fresh job without public internet access</h2>
      <ol>
        <li>Download the required models first. Record a new, harmless explanation with a distinctive phrase so an old transcript cannot satisfy the test.</li>
        <li>In an isolated test environment, restrict outbound traffic to approved internal services. Monitor attempted connections from the browser, API, worker and model server.</li>
        <li>Upload the file directly. Skip URL imports and social publishing. Generate a clip, find the phrase, edit a caption and export.</li>
        <li>Restart the worker and reopen the edit. If rendering fails, identify the missing model, media file or service before restoring network access.</li>
      </ol>
      <p>
        A successful export proves that particular path worked under the restriction. It doesn’t rule out attempted requests, delayed uploads or different behavior when you enable another feature. Review the connection records and repeat after configuration changes. Before using real footage, check the <a href={supoclip.license}>license terms for individual creators and organizations</a>.
      </p>
    </ArticleShell>
  );
}
