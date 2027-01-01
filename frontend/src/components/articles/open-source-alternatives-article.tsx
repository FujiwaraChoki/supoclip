import Link from "next/link";

import { ArticleShell } from "@/components/articles/article-shell";
import { CLIPPER_SOURCES } from "@/components/articles/clipper-sources";
import { ComparisonTable } from "@/components/articles/comparison-table";
import type { BlogPost } from "@/lib/blog-posts";

const { openshorts, funclip, clipsai, supoclip, opusclip } = CLIPPER_SOURCES;

export function OpenSourceAlternativesArticle({ post }: { post: BlogPost }) {
  return (
    <ArticleShell
      post={post}
      breadcrumb="OpusClip alternatives on GitHub"
      toc={[["repositories", "GitHub projects"], ["workflow", "One interview, four workflows"], ["migration", "Before switching"], ["faq", "FAQ"]]}
      faqs={[
        { question: "Can I run an AI clipper without paying for an API?", answer: "Yes. For example, you can run local Whisper and Ollama with SupoClip. Download the models before your first job and budget for storage, processing time and electricity." },
        { question: "Can I move my existing OpusClip projects?", answer: "Start with your original recordings. Keep an export of each approved clip and a list of cut points. A finished MP4 preserves the pixels but loses the separate caption, crop and timeline controls." },
      ]}
      cta={{ title: "See the finished result", body: "Compare the original recording with two SupoClip exports before setting up a worker.", label: "Watch the demo", href: "/demo" }}
    >
      <h2 id="repositories">Which GitHub project replaces the part you use?</h2>
      <p>
        A typical <a href={opusclip.tool}>OpusClip job</a> involves finding a moment, cutting it, following a speaker in a vertical frame and adding captions. A repository that returns timestamps may solve your hardest problem or leave you with three more to solve.
      </p>
      <p>We build SupoClip. We reviewed the project documentation on January 1, 2027 and included our app as a self-hosted option. The links below go straight to the repositories.</p>
      <ComparisonTable
        caption="Where to begin with a wide interview recording"
        headers={["Project", "Best starting point", "First thing to check"]}
        rows={[
          [<a key="openshorts" href={openshorts.repo}>OpenShorts</a>, "Docker app for captioned vertical clips", "Does the stacked layout keep both faces clear when a guest leans forward?"],
          [<a key="funclip" href={funclip.repo}>FunClip</a>, "A precise phrase or one speaker’s answers", "Does the transcript match the quote you need?"],
          [<a key="clipsai" href={clipsai.repo}>Clips AI</a>, "Python pipeline for finding segments", "Can your renderer consume the returned times and crops?"],
          [<a key="supoclip" href={supoclip.repo}>SupoClip</a>, "Browser editor with a worker, API and MCP server", "Can you fix a cut and a caption without starting the job over?"],
        ]}
      />
      <h2 id="workflow">One interview, four ways to cut it</h2>
      <p>Imagine a guest says “We stopped running ads” twice. The first time they explain a failed test. The second time they explain why referrals finally worked. You want the second explanation and the host’s reaction.</p>
      <h3>OpenShorts for a first batch of vertical drafts</h3>
      <p>
        Start with the <a href={openshorts.repo}>Docker setup</a> and let the app propose highlights. Look for the referral story in the transcript, then play through the cut from a solo crop to two stacked speakers. If you need a local model for selection, the project documents how to point <code>LLM_BASE_URL</code> at Ollama.
      </p>
      <h3>FunClip for a quote you already know</h3>
      <p>
        In <a href={funclip.repo}>FunClip</a>, run speech recognition first. For English, the project documents <code>python funclip/launch.py -l en</code>. Copy a longer phrase that includes “referrals” from the transcript to distinguish the two answers. Check the clipped subtitle file against the new start time. For a vertical delivery, budget a separate framing pass.
      </p>
      <h3>Clips AI for a searchable archive</h3>
      <p>
        The <a href={clipsai.repo}>Python example</a> feeds a WhisperX transcript into <code>ClipFinder</code>. Keep the candidate start and end times alongside the matching text so a producer can choose between the two quotes. Resizing is a separate call that uses a Hugging Face token for speaker detection. Plan how your application will render captions and save the final file.
      </p>
      <h3>SupoClip for reviewing and revising an edit</h3>
      <p>
        Follow the <Link href="/blog/self-host-supoclip-docker">Docker guide</Link>, upload the interview and open the selected answer in Clip Studio. Move the start back if the guest opens with “that worked.” Check the two-person frame and correct the caption before export. For recurring batches, the <a href={supoclip.mcp}>MCP server</a> gives an assistant access to the clipping workflow.
      </p>
      <h2 id="migration">Before moving a whole channel</h2>
      <ol>
        <li>Keep one reference export and write down the precise opening and closing words. Compare every draft with that reference.</li>
        <li>Change one caption, export again and reopen the project the next day. Include that second edit in your time estimate.</li>
        <li>Check <Link href="/blog/self-hosted-video-clipping">where audio and transcripts go</Link>. A local interface can still call a hosted model.</li>
        <li>Compare your total monthly costs with the <Link href="/blog/best-ai-clipper-2027">hosted plan calculator</Link>. Include the time someone spends keeping the worker running.</li>
      </ol>
      <p>OpenShorts, FunClip and Clips AI use MIT, while <a href={supoclip.license}>SupoClip allows free self-hosting</a> for noncommercial use and solo creators monetizing their own channels and requires prior written permission for other commercial use.</p>
    </ArticleShell>
  );
}
