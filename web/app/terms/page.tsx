import Link from "next/link";
import { POLICY_VERSION } from "../../lib/policy";

export default function Terms() {
  return <main className="shell narrow">
    <Link href="/studio">Back to studio</Link>
    <h1>Beta terms</h1>
    <p className="muted">Version {POLICY_VERSION}</p>
    <section className="panel prose">
      <h2>Use your own or authorized material</h2>
      <p>Only submit video and reference images you have the rights to use. Get permission to use the likeness of every identifiable person for the intended edit and any distribution. Do not upload footage or generate an output that violates someone’s privacy, likeness, or intellectual property rights.</p>
      <h2>Acceptable use</h2>
      <p>This beta is for authorized creative edits involving adults or fictional characters. Explicit sexual generation, unauthorized impersonation, deceptive or harmful use, harassment, and sexual or exploitative depictions of minors are prohibited. Follow the applicable use restrictions in <a href="https://huggingface.co/MiniMaxAI/MiniMax-H3/blob/main/LICENSE">Section V and Exhibit A of the MiniMax H3 Community License</a>, including its territory and public disclosure requirements.</p>
      <h2>Generation and credits</h2>
      <p>Credits are reserved based on the selected output duration and resolution. Output duration is billed in six-second blocks, and higher resolutions use a disclosed multiplier. The exact charge is shown before generation. A failed render returns the full reserved amount. Moderators may inspect files to investigate reports and suspend access for misuse.</p>
      <h2>Public videos</h2>
      <p>Every video starts private. If you make one public, anyone can watch it on the Explore page or through its link, without an account. Your source video, reference image, description and email are not shown. Only publish a video when every identifiable person in it is an adult who agreed to it being public. You can make it private again at any time, but copies other people saved are outside our control. We may remove public videos that break these terms.</p>
      <h2>Private files and reports</h2>
      <p>Inputs and outputs are stored privately. Unless you make a video public, completed outputs are available only to the submitting account, through short-lived links. You can delete files from finished jobs. We retain job and credit records. Anyone can <Link href="/report">report misuse</Link>. Moderators may disable access to a result when investigating a report.</p>
    </section>
  </main>;
}
