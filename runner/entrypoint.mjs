// The agent runner (ADR 0004): runs one agent once. It fetches the run's bundle from loam, writes the bundle's
// files into a scratch directory of their own, runs the bundle's command there, and reports how it went with
// POST /runs/{id}/end. It reads LOAM_URL, LOAM_RUN_ID and LOAM_RUN_TOKEN, nothing else; every path after those
// are checked ends with that report. It never prints a token: the run token and the bundle's secrets are
// scrubbed from everything it prints or reports.
//
// Claude Code with --output-format stream-json prints one JSON event per line, the last its result (checked against
// 2.1.306): the run is ok only when claude exits 0 *and* that result says "is_error": false. Its "total_cost_usd" is
// reported as the cost. OpenCode with --format json prints one event per line too (checked against 1.19.3): the run is
// ok only when opencode exits 0 and printed no "error" event; the last "text" event is the answer, and the "step_finish"
// events' costs add up to the cost (none on a ChatGPT subscription, which OpenCode prices at 0, so none is reported then).
// Codex with `exec --json` (checked against 0.170.0) too: the run is ok only when codex exits 0 and printed
// "turn.completed" and no "turn.failed"; the last "agent_message" item is the answer; it reports tokens, never a cost.
// Its "error" events are retries and notices (a WebSocket falling back to HTTPS), not a failure.
// From any of them it reports the tools called, and for an agent that keeps transcripts the events themselves.
// A chat run's answer (the bundle's trigger "chat") is the agent's reply: it's reported whole, up to REPLY_MAX, as
// `reply`, beside the summary cut at SUMMARY_MAX.
//
// While a chat run goes on, the runner sends loam what the agent is writing, POST /runs/{id}/progress with the
// whole text so far (scrubbed, up to REPLY_MAX), at most once every PROGRESS_MS, and an empty one every HEARTBEAT_MS
// while nothing new is written, one call at a time. That text is the assistant message being written now: Claude
// Code's text deltas (--include-partial-messages, a chat run's command line) and its whole assistant messages, or
// OpenCode's newest text part (1.19.3 prints a part only once it's complete). A new message starts it over. A failed
// call is ignored; loam refusing it (401: the run token stopped, by Stop, Pause, a chat's delete or the orchestrator;
// 409: the run has ended) stops the agent at once, SIGTERM then SIGKILL. The runner still sends its end report, which
// closes the run should its token still work, and says the run was stopped when loam refuses that too.
//
// The bundle's tasks are written into the scratch directory before claude starts: tasks/<goal id>/task.md and
// each attachment at tasks/<goal id>/<path>, the bundle's `path` (files/<name>, renamed or numbered by bundle.task),
// fetched with the run token and kept only when its size and sha256 are what loam stored. Newest first, until the
// files would pass TASKS_MAX: from there on the older tasks are left out. Where they are, and what was left out or not
// handed over, is appended to the prompt, by ids only, so no name or title anyone wrote gets into the prompt itself.
// Read is all an agent needs to take in a whole task.
//
// A chat run's files (the bundle's `chat_files`) are written the same way, into chat/: each at chat/<path>, the
// bundle's `path` (<message id>/<name>), fetched with the run token from /runs/{id}/files/{attachment id} and kept only
// when its size and sha256 are loam's, newest message first within the same room, then chat/files.md, the bundle's
// list of them, with what wasn't handed over. Where they are, and what was left out or not handed over, is appended to
// the prompt by ids only, as for tasks.
//
// The bundle's skills (ADR 0022) are written before the tasks, each file at <skills_dir>/<name>/<path> in the
// scratch directory (.claude/skills, .opencode/skills or .agents/skills, where the runtime finds them), fetched by its sha256 with the
// run token and kept only when its size and hash are loam's: files 0600, a file starting with #! 0700, folders 0700.
// Their total must fit the directory's free space less RESERVE, or the run fails before the agent starts, naming the
// skills and their sizes; so does any file that can't be fetched or doesn't match, naming its skill and path. The tasks
// get what's left, at most TASKS_MAX. A skill the runtime uses is reported as `Skill(<name>)` (Claude Code's Skill tool)
// or `skill(<name>)` (OpenCode's), so the run log shows which it used; Codex has no skill tool (its shell reads SKILL.md).
//
// A bundle with a `home` (Codex's) names a folder the runtime reads its config and login from, by the variable in
// its `env` (CODEX_HOME): the runner makes a new one under its own home, outside the run's folder, writes the home's
// files there and the bundle's secrets as files beside them, each 0600, and the runtime gets that folder's path instead
// of the secrets in its environment. It's removed with the run's folder.
import { spawn } from "node:child_process";
import { createHash } from "node:crypto";
import { constants } from "node:fs";
import { access, chmod, copyFile, mkdir, mkdtemp, open, rename, rm, statfs, writeFile } from "node:fs/promises";
import { homedir, tmpdir } from "node:os";
import { dirname, join } from "node:path";

const SUMMARY_MAX = 2000; // loam's limit, in characters
const REPLY_MAX = 20_000; // a chat run's reply, loam's limit (loam/chat.py REPLY_MAX), in characters
const LINE_MAX = 64 * 1024 * 1024; // one line of the runtime's output (a tool result can hold a whole file); longer ones are dropped
const LINE_KEEP = 100_000; // a transcript line longer than this is kept as a stub naming its type and length
const TRANSCRIPT_MAX = 2_000_000; // characters, loam's limit (loam/runs.py TRANSCRIPT_MAX); the rest is cut
const GRACE_MS = 60_000; // stop the agent this long before the run token expires, so the report still gets through
const HTTP_TIMEOUT_MS = 30_000;
const PROGRESS_MS = 1000; // a chat run's progress, at most this often
const HEARTBEAT_MS = 5000; // an empty one this often while nothing new is written, so a Stop reaches the runner
const PROGRESS_TIMEOUT_MS = 10_000;
const KILL_AFTER_MS = 10_000; // SIGKILL this long after SIGTERM
const FILE_NAME = /^[A-Za-z0-9][A-Za-z0-9._-]*$/; // the bundle's files go into the scratch directory, nowhere else
const MB = 1024 * 1024;
// Task files per run: loam's 200 MB per goal, with room to spare. The scratch directory is on /tmp, a tmpfs of
// 768m in loam/orchestrator.py's spec, so this and what Claude Code writes there both fit.
const TASKS_MAX = 256 * MB;
const DOWNLOAD_TIMEOUT_MS = 120_000; // one attachment, at most 25 MB, over loam's internal network
const GOAL_ID = /^(?:[0-9A-HJKMNP-TV-Z]{26}|recurrence:[0-9A-HJKMNP-TV-Z]{26}:\d{4}-\d{2}-\d{2})$/;
const ATTACHMENT_ID = /^[0-9A-HJKMNP-TV-Z]{26}$/;
const TASK_FILE = /^files\/(?!\.\.?$)[^/\x00-\x1f\x7f]+$/; // one name inside the task's files folder
const CHAT_FILE = /^[0-9A-HJKMNP-TV-Z]{26}\/(?!\.\.?$)[^/\x00-\x1f\x7f]+$/; // one name inside a chat message's folder
const SHA256 = /^[0-9a-f]{64}$/;
const SKILL_NAME = /^[a-z0-9]+(?:-[a-z0-9]+)*$/; // loam/skills.py NAME, at most 64 characters
const SKILLS_DIR = /^\.[a-z]+\/skills$/; // .claude/skills, .opencode/skills or .agents/skills (Codex), inside the scratch directory
const SEGMENT = /^(?!\.\.?$)[^/\x00-\x1f\x7f]+$/; // one part of a skill file's path
const ENV_NAME = /^CODEX_HOME$/; // the variable that names a runtime's home: Codex's, the one runtime with one
const RESERVE = 64 * MB; // left free in the scratch directory for the runtime, after the skills
const TMPFS = "the runner's /tmp, a tmpfs of 768 MB (loam/orchestrator.py)";

const url = (process.env.LOAM_URL ?? "").replace(/\/+$/, "");
const runId = process.env.LOAM_RUN_ID ?? "";
const token = process.env.LOAM_RUN_TOKEN ?? "";
const hidden = [token]; // never printed or reported; the bundle's secrets join it
let stopping = null; // the signal that asked us to stop
let ended = false; // loam refused a progress call: the run has ended there
const ENDED = "Stopped: the run ended in loam";
let child = null;

// A secret, and when it's JSON (OpenCode's credentials) each long string in it, so a token printed alone is caught too.
function withParts(value) {
  try {
    const leaves = (v) => (typeof v === "string" ? [v] : v && typeof v === "object" ? Object.values(v).flatMap(leaves) : []);
    return [value, ...leaves(JSON.parse(value)).filter((v) => v.length >= 16)];
  } catch {
    return [value];
  }
}
const scrub = (text) => hidden.reduce((t, value) => (value ? t.split(value).join("[redacted]") : t), String(text ?? ""));
const clip = (text, max) => [...scrub(text).trim()].slice(0, max).join("").trim(); // characters, not UTF-16 units
const say = (line) => console.log(scrub(line));

async function loam(method, path, body, timeout = HTTP_TIMEOUT_MS) {
  const res = await fetch(`${url}/api/v1${path}`, {
    method,
    headers: { Authorization: `Bearer ${token}`, ...(body ? { "Content-Type": "application/json" } : {}) },
    body: body ? JSON.stringify(body) : undefined,
    signal: AbortSignal.timeout(timeout),
  });
  const text = await res.text();
  try {
    return { status: res.status, json: JSON.parse(text) };
  } catch {
    return { status: res.status, json: null };
  }
}

async function fetchFile(path, file, target, partial) {
  // The file at loam's `path` (an attachment, a skill's file) at `target`, or why not: "" once it's there with the
  // size and sha256 loam stored.
  let res;
  try {
    res = await fetch(`${url}/api/v1${path}`, {
      headers: { Authorization: `Bearer ${token}` }, signal: AbortSignal.timeout(DOWNLOAD_TIMEOUT_MS),
    });
  } catch (e) {
    return `the runner couldn't fetch it (${e.cause?.code ?? e.name})`;
  }
  if (res.status !== 200) {
    await res.body?.cancel();
    return `loam answered HTTP ${res.status}`;
  }
  const hash = createHash("sha256");
  let size = 0;
  const out = await open(partial, "w", 0o600);
  try {
    for await (const chunk of res.body) {
      size += chunk.length;
      if (size > file.size) break; // longer than it should be: stop reading, it won't match
      hash.update(chunk);
      await out.write(chunk);
    }
  } catch (e) {
    await out.close();
    await rm(partial, { force: true });
    return `the download broke off (${e.cause?.code ?? e.code ?? e.name})`;
  }
  await out.close();
  if (size !== file.size || hash.digest("hex") !== file.sha256) {
    await rm(partial, { force: true });
    return "it didn't match the size and sha256 loam stored";
  }
  await rename(partial, target);
  return "";
}

function checkTask(task) {
  const fileOk = (f) => ATTACHMENT_ID.test(f?.id) && TASK_FILE.test(f.path) && Number.isSafeInteger(f.size) && f.size >= 0
    && SHA256.test(f.sha256);
  if (!GOAL_ID.test(task?.goal_id) || typeof task.task_md !== "string" || !Array.isArray(task.files) || !task.files.every(fileOk)
      || new Set(task.files.map((f) => f.path)).size !== task.files.length) {
    throw new Error("the bundle has a task the runner can't write");
  }
}

function checkSkills(skills, skillsDir) {
  const fileOk = (f) => typeof f?.path === "string" && f.path.split("/").every((p) => SEGMENT.test(p)) && Number.isSafeInteger(f.size)
    && f.size >= 0 && SHA256.test(f.sha256);
  if (!Array.isArray(skills) || (skills.length && !SKILLS_DIR.test(skillsDir))) throw new Error("the bundle's skills aren't a list it can write");
  for (const s of skills) {
    if (!SKILL_NAME.test(s?.name) || s.name.length > 64 || !Number.isSafeInteger(s.version) || !Array.isArray(s.files)
        || !s.files.every(fileOk) || new Set(s.files.map((f) => f.path)).size !== s.files.length) {
      throw new Error(`the bundle has a skill the runner can't write${SKILL_NAME.test(s?.name) ? `: ${s.name}` : ""}`);
    }
  }
  if (new Set(skills.map((s) => s.name)).size !== skills.length) throw new Error("the bundle has a skill twice");
}

const free = async (dir) => { const s = await statfs(dir); return s.bavail * s.bsize; };
const mb = (bytes) => `${(bytes / MB).toFixed(1)} MB`;

async function writeSkills(skills, skillsDir, dir) {
  // Writes the skills into the scratch directory, before anything else takes its space, and returns the room left
  // for the tasks. Throws, naming the skill and the file, when one can't be written as loam stored it.
  checkSkills(skills, skillsDir);
  const sizes = skills.map((s) => s.files.reduce((n, f) => n + f.size, 0));
  const room = await free(dir);
  const tooBig = () => new Error(`its skills don't fit: ${skills.map((s, i) => `${s.name} v${s.version} (${mb(sizes[i])})`).join(", ")}`
    + ` need ${mb(sizes.reduce((a, b) => a + b, 0))}, and ${TMPFS} has ${mb(room)} free, of which the runner keeps ${mb(RESERVE)}`);
  if (sizes.reduce((a, b) => a + b, 0) > room - RESERVE) throw tooBig();
  // staff-engineer: one request per distinct file (a file several skills or paths share is fetched once and copied), in
  // turn, each a whole-file answer loam reads from SQLite: fine for skills of text and small scripts. At loam's
  // ceiling, 100 skills of 5,000 files, it's slow; the upgrade is one archive per skill version, checked the same way.
  const fetched = new Map(); // sha256 → where it was written first
  for (const s of skills) {
    for (const file of s.files) {
      const target = join(dir, skillsDir, s.name, file.path);
      let why;
      try {
        await mkdir(dirname(target), { recursive: true, mode: 0o700 });
        if (fetched.has(file.sha256)) {
          await copyFile(fetched.get(file.sha256), target);
          await chmod(target, 0o600);
          why = "";
        } else {
          why = await fetchFile(`/runs/${runId}/skills/${file.sha256}`, file, target, join(dir, ".download"));
        }
        if (!why) {
          fetched.set(file.sha256, target);
          const head = Buffer.alloc(2);
          const fh = await open(target, "r");
          await fh.read(head, 0, 2, 0);
          await fh.close();
          if (head.toString("latin1") === "#!") await chmod(target, 0o700);
        }
      } catch (e) {
        why = `the runner couldn't write it (${e.code ?? e.message})`;
      }
      if (why.includes("ENOSPC")) throw tooBig();
      if (why) throw new Error(`skill ${s.name} v${s.version}: ${file.path}: ${why}`);
    }
  }
  return Math.min(TASKS_MAX, (await free(dir)) - RESERVE);
}

async function writeHome(bundle) {
  // The runtime's home (a bundle's `home`), with its files and the bundle's secrets in it, or "" without one.
  if (bundle.home === undefined) return "";
  const files = bundle.home?.files;
  const entries = [...Object.entries(files ?? {}), ...Object.entries(bundle.secrets ?? {})];
  if (!ENV_NAME.test(bundle.home?.env ?? "") || typeof files !== "object" || files === null
      || !entries.every(([name, content]) => FILE_NAME.test(name) && typeof content === "string")) {
    throw new Error("the bundle has a home the runner can't write");
  }
  const home = await mkdtemp(join(homedir(), "runtime-")); // 0700
  try {
    for (const [name, content] of entries) await writeFile(join(home, name), content, { mode: 0o600, flag: "wx" }); // a name twice fails
  } catch (e) {
    await rm(home, { recursive: true, force: true });
    throw new Error(`the bundle has a home the runner can't write (${e.code ?? e.message})`);
  }
  return home;
}

async function writeTasks(tasks, dir, room = TASKS_MAX) {
  // Writes the tasks, newest first, within `room` bytes of files, and returns what to append to the prompt ("" without tasks).
  tasks.forEach(checkTask);
  const written = [], leftOut = [], notHanded = [];
  let used = 0;
  for (const task of tasks) {
    const size = task.files.reduce((n, f) => n + f.size, 0);
    if (leftOut.length || used + size > room) { // from the first that doesn't fit, every older one is left out
      leftOut.push(task.goal_id);
      continue;
    }
    used += size;
    const folder = join(dir, "tasks", task.goal_id);
    await mkdir(join(folder, "files"), { recursive: true, mode: 0o700 });
    const missing = [];
    for (const file of task.files) {
      const why = await fetchFile(`/attachments/${file.id}`, file, join(folder, file.path), join(dir, ".download"));
      if (why) {
        missing.push(`- \`${file.path}\` (attachment ${file.id}): ${why}`);
        notHanded.push(`attachment ${file.id} of goal ${task.goal_id} (${why})`);
      }
    }
    const note = missing.length ? `\n## Not handed over\n\nThese files aren't in files/:\n\n${missing.join("\n")}\n` : "";
    await writeFile(join(folder, "task.md"), task.task_md + note, { mode: 0o600 });
    written.push(join(folder, "task.md"));
  }
  if (!tasks.length) return "";
  const lines = ["", "", written.length
    ? `Your tasks are written into this run's folder, ${dir}. Each task.md holds a goal's title, notes and comments, oldest`
      + " first, and lists the goal's files, which are in the files folder beside it. Read them with the Read tool, task.md first:"
    : "None of your tasks are written into this run's folder."];
  lines.push(...written.map((path) => `- ${path}`));
  if (leftOut.length) {
    lines.push(`Left out, to stay within the runner's ${Math.max(Math.floor(room / MB), 0)} MB for task files, the oldest first: goal`
      + `${leftOut.length === 1 ? "" : "s"} ${leftOut.join(", ")}.`);
  }
  if (notHanded.length) lines.push(`Not handed over: ${notHanded.join("; ")}. The task.md says which file each is.`);
  return lines.join("\n");
}

async function writeChat(chat, dir, room = TASKS_MAX) {
  // Writes a chat run's files, newest message first, within `room` bytes, and chat/files.md; returns what to append to
  // the prompt ("" without files). A chat run has no tasks, so the room is all theirs.
  if (chat === undefined) return "";
  const fileOk = (f) => ATTACHMENT_ID.test(f?.id) && CHAT_FILE.test(f.path) && Number.isSafeInteger(f.size) && f.size >= 0 && SHA256.test(f.sha256);
  if (typeof chat?.files_md !== "string" || !Array.isArray(chat.files) || !chat.files.every(fileOk)
      || new Set(chat.files.map((f) => f.path)).size !== chat.files.length) {
    throw new Error("the bundle has chat files the runner can't write");
  }
  if (!chat.files.length) return "";
  const folder = join(dir, "chat"), leftOut = [], notHanded = [];
  let used = 0;
  for (const file of chat.files) {
    if (leftOut.length || used + file.size > room) { // from the first that doesn't fit, every older one is left out
      leftOut.push(file.id);
      continue;
    }
    used += file.size;
    await mkdir(dirname(join(folder, file.path)), { recursive: true, mode: 0o700 });
    const why = await fetchFile(`/runs/${runId}/files/${file.id}`, file, join(folder, file.path), join(dir, ".download"));
    if (why) notHanded.push([file, why]);
  }
  const missing = [...notHanded.map(([f, why]) => `- \`${f.path}\` (file ${f.id}): ${why}`),
    ...chat.files.filter((f) => leftOut.includes(f.id)).map((f) => `- \`${f.path}\` (file ${f.id}): left out, to stay within the runner's room`)];
  const note = missing.length ? `\n## Not handed over\n\nThese files aren't in the chat folder:\n\n${missing.join("\n")}\n` : "";
  await mkdir(folder, { recursive: true, mode: 0o700 });
  await writeFile(join(folder, "files.md"), chat.files_md + note, { mode: 0o600 });
  const lines = ["", "", `The files your owner attached in this chat are written into this run's folder, ${folder}, each message's in a`
    + ` folder named by its id. ${join(folder, "files.md")} lists them, newest message first. Read them with the Read tool, files.md first.`];
  if (leftOut.length) {
    lines.push(`Left out, to stay within the runner's ${Math.max(Math.floor(room / MB), 0)} MB for files, the oldest first: file`
      + `${leftOut.length === 1 ? "" : "s"} ${leftOut.join(", ")}.`);
  }
  if (notHanded.length) lines.push(`Not handed over: ${notHanded.map(([f, why]) => `file ${f.id} (${why})`).join("; ")}. files.md says which file each is.`);
  return lines.join("\n");
}

// What the runtime prints on stdout is one JSON event per line: Claude Code's stream-json (assistant messages with
// their tool calls, tool results, and last the result) or OpenCode's --format json (text, tool_use, step_finish, error).
// Each line is folded in as it arrives, so a long run's output never has to fit in memory: the result, the last answer,
// the cost, errors, every tool called (refused or failed ones count as errors; a skill by its name, as Skill(<name>) or
// skill(<name>)), and for an agent that keeps transcripts
// the lines themselves, scrubbed, each cut to a stub past LINE_KEEP and all of them at TRANSCRIPT_MAX. Anything
// that isn't a JSON object (a refused permission OpenCode prints, say) is skipped.
function fold(keep) {
  const f = { result: null, answer: "", text: "", cost: 0, errors: [], tools: new Map(), calls: new Map(), transcript: [], size: 0, cut: false };
  const tool = (name) => f.tools.get(name) ?? f.tools.set(name, { name: name.slice(0, 200), calls: 0, errors: 0 }).get(name);
  const blocks = (e) => (Array.isArray(e.message?.content) ? e.message.content : []);
  const remember = (text, e) => {
    const line = scrub(text.length > LINE_KEEP ? JSON.stringify({ type: e?.type ?? "unknown", loam_omitted: text.length }) : text);
    if (f.cut || f.size + line.length + 1 > TRANSCRIPT_MAX) {
      f.cut = true;
      return;
    }
    f.transcript.push(line);
    f.size += line.length + 1;
  };
  f.line = (text) => {
    let e = null;
    try {
      e = JSON.parse(text);
    } catch { /* not JSON */ }
    // Claude Code's text deltas only add up to its assistant messages, which the transcript keeps whole.
    if (keep && text.trim() && e?.type !== "stream_event") remember(text, e);
    if (!e || typeof e !== "object" || Array.isArray(e) || typeof e.type !== "string") return;
    if (e.type === "result") f.result = e; // Claude Code
    if (e.type === "stream_event" && e.parent_tool_use_id == null) { // Claude Code's partial messages: the agent's own, not a subagent's
      if (e.event?.type === "message_start") f.text = "";
      if (e.event?.type === "content_block_delta" && e.event.delta?.type === "text_delta" && typeof e.event.delta.text === "string") {
        f.text += e.event.delta.text;
      }
    }
    if (e.type === "assistant" && e.parent_tool_use_id == null) {
      const said = blocks(e).filter((b) => b?.type === "text" && typeof b.text === "string").map((b) => b.text).join("");
      if (said.trim()) f.text = said;
    }
    if (e.type === "assistant") {
      for (const b of blocks(e)) {
        if (b?.type !== "tool_use" || typeof b.name !== "string") continue;
        const name = b.name === "Skill" && typeof b.input?.skill === "string" ? `Skill(${b.input.skill})` : b.name;
        tool(name).calls++;
        f.calls.set(b.id, name);
      }
    }
    if (e.type === "user") {
      for (const b of blocks(e)) if (b?.type === "tool_result" && b.is_error && f.calls.has(b.tool_use_id)) tool(f.calls.get(b.tool_use_id)).errors++;
    }
    if (e.type === "tool_use" && typeof e.part?.tool === "string") { // OpenCode
      const used = e.part.state?.input?.name;
      const t = tool(e.part.tool === "skill" && typeof used === "string" ? `skill(${used})` : e.part.tool);
      t.calls++;
      if (e.part.state?.status === "error") t.errors++;
    }
    if (e.type === "text" && typeof e.part?.text === "string" && e.part.text.trim()) f.answer = f.text = e.part.text.trim(); // OpenCode
    if (e.type === "step_finish" && Number.isFinite(e.part?.cost)) f.cost += e.part.cost;
    if (e.type === "error") f.errors.push({ message: String(e.error?.data?.message ?? e.error?.name ?? "error"), ref: e.error?.data?.ref });
    if (e.type === "item.completed" && e.item && typeof e.item.type === "string") codexItem(e.item); // Codex
    if (e.type === "turn.completed") f.turn = "completed";
    if (e.type === "turn.failed") {
      f.turn = "failed";
      f.failure = String(e.error?.message ?? "the turn failed");
    }
  };
  const CODEX_TOOLS = { command_execution: "exec_command", file_change: "apply_patch", web_search: "web_search" };
  const codexItem = (item) => {
    if (item.type === "agent_message" && typeof item.text === "string" && item.text.trim()) f.answer = f.text = item.text.trim();
    const name = item.type === "mcp_tool_call" && typeof item.server === "string" && typeof item.tool === "string"
      ? `mcp__${item.server}__${item.tool}` : CODEX_TOOLS[item.type];
    if (!name) return;
    const t = tool(name);
    t.calls++;
    if (["failed", "declined"].includes(item.status) || item.error) t.errors++;
  };
  f.transcriptText = () => (keep ? [...f.transcript, ...(f.cut ? [JSON.stringify({ type: "loam_cut", at: TRANSCRIPT_MAX })] : [])].join("\n") : undefined);
  return f;
}

// A chat run's progress: what the agent is writing, to loam, while it runs. Returns a function that stops it.
function report(out) {
  let sent = "", last = 0, busy = false; // `sent`: the text as the runtime wrote it, before clip
  const timer = setInterval(async () => {
    if (busy || ended) return;
    const text = out.text, fresh = text !== sent, now = Date.now();
    if (now - last < (fresh ? PROGRESS_MS : HEARTBEAT_MS)) return;
    busy = true;
    try {
      const res = await loam("POST", `/runs/${runId}/progress`, { partial: fresh ? clip(text, REPLY_MAX) : "" }, PROGRESS_TIMEOUT_MS);
      last = Date.now();
      if (res.status === 204) sent = text;
      if ((res.status === 401 || res.status === 409) && !ended) {
        ended = true;
        child?.kill("SIGTERM");
        setTimeout(() => child?.kill("SIGKILL"), KILL_AFTER_MS).unref();
      }
    } catch { /* loam out of reach for now: the run goes on, and so do the calls */
      last = Date.now();
    } finally {
      busy = false;
    }
  }, 250);
  return () => clearInterval(timer);
}

function run(bundle, dir, home) {
  const [command, ...args] = bundle.command;
  // The agent reaches loam with these (the primer in its system prompt says how): only the agent's process gets them.
  // A runtime with a home finds its secrets there (writeHome), not here.
  const secrets = home ? { [bundle.home.env]: home } : bundle.secrets;
  const env = { ...process.env, ...bundle.env, ...secrets, LOAM_URL: url, LOAM_TOKEN: token };
  delete env.LOAM_RUN_TOKEN; // the agent knows the run token as LOAM_TOKEN, like any other token
  const expiresIn = Date.parse(bundle.expires_at) - Date.now();
  const out = fold(bundle.keep_transcript === true);
  return new Promise((resolve, reject) => {
    child = spawn(command, args, { cwd: dir, env, stdio: ["ignore", "pipe", "pipe"] });
    const quiet = bundle.trigger === "chat" ? report(out) : () => {};
    let partial = "";
    let skipping = false; // a line longer than LINE_MAX: dropped up to its end
    let err = "";
    let timedOut = false;
    child.stdout.setEncoding("utf8").on("data", (d) => {
      const lines = (partial + d).split("\n");
      partial = lines.pop();
      for (const line of lines) {
        if (!skipping) out.line(line);
        skipping = false;
      }
      if (partial.length > LINE_MAX) {
        partial = "";
        skipping = true;
      }
    });
    child.stderr.setEncoding("utf8").on("data", (d) => { err = (err + d).slice(-8000); });
    const timer = setTimeout(() => {
      timedOut = true;
      child.kill("SIGTERM");
      setTimeout(() => child.kill("SIGKILL"), KILL_AFTER_MS).unref();
    }, Math.max(expiresIn - GRACE_MS, 0));
    child.on("error", (e) => { clearTimeout(timer); quiet(); reject(e); }); // e.g. the command doesn't exist
    child.on("close", (code, signal) => {
      clearTimeout(timer);
      quiet();
      if (partial && !skipping) out.line(partial);
      resolve({ code, signal, out, err, timedOut });
    });
  });
}

// What a crashed agent printed last, for the run's summary: its last lines of stderr, not just the very last one (Bun
// ends a crash report with a line naming its version, the error itself comes before it). Scrubbed when it's reported.
const ERR_LINES = 12;
const lastWords = (err) => err.trim().split("\n").map((l) => l.trimEnd()).filter(Boolean).slice(-ERR_LINES).join(" | ");

// OpenCode's error event for a failure inside it says only "Unexpected server error. Check server logs for details." and
// a ref; its log line on stderr with that ref (--print-logs --log-level ERROR, loam.bundle) holds the error itself, e.g.
// error="ProviderModelNotFoundError: Model not found: openai/gpt-6.1-terra. Did you mean: …" (checked against 1.19.3).
// Its first line only: a stack trace follows as \n in the same value.
const logged = (err, ref) => {
  if (typeof ref !== "string" || !/^err_[A-Za-z0-9]+$/.test(ref)) return null;
  const said = err.split("\n").find((l) => l.includes(` ref=${ref} `))?.match(/ error="((?:[^"\\]|\\.)*)"/)?.[1];
  return said ? said.split("\\n")[0].replace(/\\(["\\])/g, "$1") : null;
};

function judgeOpencode({ code, signal, out, err, timedOut }) {
  const base = { exitCode: code ?? undefined, costUsd: out.cost > 0 ? out.cost : undefined };
  if (ended) return { ...base, status: "failed", summary: ENDED };
  if (timedOut) return { ...base, status: "failed", summary: "Stopped: the run was about to expire" };
  if (stopping) return { ...base, status: "failed", summary: `Stopped by ${stopping}` };
  if (code === 0 && !out.errors.length) return { ...base, status: "ok", summary: out.answer };
  const why = out.errors.length ? `opencode: ${out.errors.map((e) => logged(err, e.ref) ?? e.message).join("; ")}`
    : (lastWords(err) || `opencode exited with ${signal ?? `code ${code}`}`);
  return { ...base, status: "failed", summary: why };
}

function judgeCodex({ code, signal, out, err, timedOut }) {
  const base = { exitCode: code ?? undefined };
  if (ended) return { ...base, status: "failed", summary: ENDED };
  if (timedOut) return { ...base, status: "failed", summary: "Stopped: the run was about to expire" };
  if (stopping) return { ...base, status: "failed", summary: `Stopped by ${stopping}` };
  if (code === 0 && out.turn === "completed") return { ...base, status: "ok", summary: out.answer };
  const why = out.failure ? `codex: ${out.failure}` : (lastWords(err) || `codex exited with ${signal ?? `code ${code}`}`);
  return { ...base, status: "failed", summary: why };
}

function judgeClaude({ code, signal, out, err, timedOut }) {
  const r = out.result;
  const base = { exitCode: code ?? undefined, costUsd: r?.total_cost_usd };
  const said = typeof r?.result === "string" ? r.result : "";
  // An error result has no `result` but says why in `errors`, e.g. "Reached maximum budget ($0.5)" (--max-budget-usd).
  const errors = Array.isArray(r?.errors) ? r.errors.filter((e) => typeof e === "string") : [];
  const limit = r?.subtype === "error_max_budget_usd" ? "Stopped at its cost limit: " : "";
  if (ended) return { ...base, status: "failed", summary: ENDED };
  if (timedOut) return { ...base, status: "failed", summary: "Stopped: the run was about to expire" };
  if (stopping) return { ...base, status: "failed", summary: `Stopped by ${stopping}` };
  if (code === 0 && r?.is_error === false) return { ...base, status: "ok", summary: said };
  const why = said || (errors.length ? limit + errors.join("; ")
    : (r ? "" : "claude printed no JSON result. ") + (lastWords(err) || `claude exited with ${signal ?? `code ${code}`}`));
  return { ...base, status: "failed", summary: why };
}

function judge(done, runtime) {
  const verdict = { opencode: judgeOpencode, codex: judgeCodex }[runtime]?.(done) ?? judgeClaude(done);
  return { ...verdict, tools: [...done.out.tools.values()].slice(0, 200), transcript: done.out.transcriptText() };
}

async function attempt() {
  const res = await loam("GET", `/runs/${runId}/bundle`);
  if (res.status !== 200) {
    return { status: "failed", summary: `The bundle answered HTTP ${res.status}: ${res.json?.error?.message ?? "no message"}` };
  }
  const bundle = res.json;
  hidden.push(...Object.values(bundle?.secrets ?? {}).filter((v) => typeof v === "string").flatMap(withParts));
  if (!Array.isArray(bundle?.command) || !bundle.command.length || !bundle.command.every((a) => typeof a === "string")
      || typeof bundle.files !== "object" || !Number.isFinite(Date.parse(bundle.expires_at))) {
    return { status: "failed", summary: "The bundle has no command, files or expiry the runner can use" };
  }
  if (stopping) return { status: "failed", summary: `Stopped by ${stopping} before the agent started` };
  try { // OpenCode keeps its session data under HOME: a home the runner can't write to fails it, so say so plainly
    await access(homedir(), constants.W_OK);
  } catch {
    return { status: "failed", summary: `The runner can't write to its home ${homedir()}: its tmpfs needs the runner's uid (loam/orchestrator.py)` };
  }
  const dir = await mkdtemp(join(tmpdir(), `run-${runId}-`));
  let home = "";
  try {
    for (const [name, content] of Object.entries(bundle.files)) {
      if (!FILE_NAME.test(name) || typeof content !== "string") throw new Error(`the bundle names a file it can't write: ${name}`);
      await writeFile(join(dir, name), content, { mode: 0o600 });
    }
    home = await writeHome(bundle);
    if (bundle.tasks !== undefined && !Array.isArray(bundle.tasks)) throw new Error("the bundle's tasks aren't a list");
    const room = await writeSkills(bundle.skills ?? [], bundle.skills_dir, dir);
    const where = await writeTasks(bundle.tasks ?? [], dir, room) + await writeChat(bundle.chat_files, dir, room);
    if (where) {
      const at = bundle.command.indexOf(bundle.prompt);
      if (typeof bundle.prompt !== "string" || at < 1) throw new Error("the bundle's command doesn't hold its prompt, so the agent can't be told where its files are");
      bundle.command[at] = bundle.prompt + where;
    }
    const verdict = judge(await run(bundle, dir, home), bundle.runtime);
    return bundle.trigger === "chat" && verdict.status === "ok" ? { ...verdict, reply: verdict.summary } : verdict;
  } finally {
    await rm(dir, { recursive: true, force: true });
    if (home) await rm(home, { recursive: true, force: true });
  }
}

async function end({ status, exitCode, costUsd, summary, reply, tools, transcript }) {
  const body = { status };
  if (Number.isInteger(exitCode)) body.exit_code = exitCode;
  if (typeof costUsd === "number" && costUsd >= 0 && costUsd <= 100_000) body.cost_usd = costUsd;
  const text = clip(summary, SUMMARY_MAX);
  if (text) body.summary = text;
  const answer = clip(reply, REPLY_MAX);
  if (answer) body.reply = answer;
  if (tools) body.tools = tools;
  if (transcript) body.transcript = transcript;
  const res = await loam("POST", `/runs/${runId}/end`, body);
  if (res.status !== 200) throw new Error(`loam answered HTTP ${res.status}: ${res.json?.error?.message ?? "no message"}`);
  const cost = body.cost_usd === undefined ? "" : `, $${body.cost_usd.toFixed(4)}`;
  say(`run ${runId}: ${status} (exit ${body.exit_code ?? "none"}${cost})${status === "ok" ? "" : `: ${clip(text, 300)}`}`);
}

for (const signal of ["SIGTERM", "SIGINT"]) {
  process.on(signal, () => {
    stopping = signal;
    child?.kill("SIGTERM");
  });
}

if (!/^https?:\/\/[^\s/]+$/.test(url) || !/^[1-9][0-9]*$/.test(runId) || !/^loamrun_[A-Za-z0-9]{32}$/.test(token)) {
  console.error("runner: set LOAM_URL (http://host:port), LOAM_RUN_ID and LOAM_RUN_TOKEN; nothing was run or reported");
  process.exit(2);
}
let outcome;
try {
  outcome = await attempt();
} catch (e) {
  outcome = { status: "failed", summary: `The runner failed: ${e.message}${e.cause?.code ? ` (${e.cause.code})` : ""}` };
}
try {
  await end(outcome);
  process.exitCode = outcome.status === "ok" ? 0 : 1;
} catch (e) {
  if (ended) say(`run ${runId}: stopped, the run ended in loam`); // and so loam refused the report: as expected
  else console.error(scrub(`runner: couldn't report the end of run ${runId}: ${e.message}${e.cause?.code ? ` (${e.cause.code})` : ""}`));
  process.exitCode = 1;
}
