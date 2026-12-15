// PhyslibArena: goals, directions and papers from the repository, a form to
// submit a question, a direction or a paper, and the maintainers' holding area.
// User text is only ever set with textContent, never as HTML.

const $ = (selector) => document.querySelector(selector);
let state = { user: null, submissions_open: false, sign_in: false };

async function api(path, body) {
  const options = body === undefined ? {} : {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  };
  const response = await fetch(path, { credentials: "same-origin", ...options });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.error || `The Arena answered ${response.status}.`);
  return data;
}

function notice(text) {
  const box = $("#notice");
  box.textContent = text || "";
  box.hidden = !text;
}

function date(seconds) {
  return new Date(seconds * 1000).toISOString().slice(0, 10);
}

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function itemNode({ title, href, meta, text, kind }) {
  const node = $("#item-template").content.firstElementChild.cloneNode(true);
  const heading = node.querySelector(".item-title");
  if (href) {
    const link = element("a", title);
    link.href = href;
    heading.append(link);
  } else {
    heading.textContent = title;
  }
  node.querySelector(".item-meta-text").textContent = meta || "";
  if (kind) {
    const tag = node.querySelector(".item-kind");
    tag.textContent = kind;
    tag.hidden = false;
  }
  node.querySelector(".prose").textContent = text || "";
  node.querySelector(".prose").hidden = !text;
  typeset(node.querySelector(".prose"));
  return node;
}

// Maths written in LaTeX ($…$, $$…$$, \(…\), \[…\]) in goals, directions, papers and
// submissions, typeset with KaTeX (public/vendor/katex). The text stays text until then,
// and KaTeX only adds its own markup: it runs no commands that load links or styles.
const MATH = [
  { left: "$$", right: "$$", display: true },
  { left: "\\[", right: "\\]", display: true },
  { left: "\\(", right: "\\)", display: false },
  { left: "$", right: "$", display: false },
];
function typeset(...nodes) {
  if (typeof window.renderMathInElement !== "function") return;
  for (const node of nodes) {
    if (!node) continue;
    // One text node per paragraph: KaTeX leaves everything after an unclosed delimiter as
    // text, so a stray $ then only affects its own paragraph. "\\(" is Markdown's escape
    // of "\(", which is what the author meant (but "\\[" stays: it is LaTeX's line break).
    // Every text node, in paragraphs and lists too, but not in code.
    const walker = document.createTreeWalker(node, NodeFilter.SHOW_TEXT,
      { acceptNode: (text) => (text.parentElement.closest("code, pre.lean-code") ? NodeFilter.FILTER_REJECT
                                                                                 : NodeFilter.FILTER_ACCEPT) });
    const texts = [];
    while (walker.nextNode()) texts.push(walker.currentNode);
    for (const text of texts) {
      text.replaceWith(...text.data.replace(/\\\\([()])/g, "\\$1").split(/(?<=\n[ \t]*\n)/));
    }
    try {
      window.renderMathInElement(node, { delimiters: MATH, throwOnError: false, trust: false,
                                         ignoredTags: ["script", "noscript", "style", "textarea", "option", "code"] });
    } catch { /* leave the text as it was */ }
  }
}

function emptyNode(text) {
  return element("li", text, "item empty muted");
}

// The repository files start with "# Title" and end with a credit line
// after "---". Split them into the description and the credit, with the
// credit's Markdown links reduced to their text. Only who proposed it, and
// when, is shown: not which maintainer approved it.
function parts(text) {
  const withoutTitle = text.replace(/^# .*\n+/, "");
  const cut = withoutTitle.lastIndexOf("\n---\n");
  if (cut < 0) return { body: withoutTitle.trim(), credit: "" };
  const credit = withoutTitle.slice(cut + 5).trim().replace(/\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/\s*Approved by @[\w-]+\.?/g, "").trim();
  return { body: withoutTitle.slice(0, cut).trim(), credit };
}

// ------------------------------------------------------------ moderation

// A maintainer edits, moves or removes a goal ("question" on the page), a direction or a paper.
// Each action opens a change on the Core server, which the reviewers merge (see Writer/tasks.toml).
const MODERATE_WORDS = {
  goal: {
    name: "question",
    move: "Make it a direction",
    moveLead: "Make this question a direction: general guidance every writer reads, rather than a question to answer. Its evidence (Basic.md and the Lean statement and proof) is removed; code it led to in the library stays.",
    removeLead: "Removes the question and its evidence from PhyslibFrontier. Code it led to in the library stays.",
  },
  direction: {
    name: "direction",
    move: "Make it a question",
    moveLead: "Make this direction a question: a goal that writers work on and gather evidence for, rather than guidance for all the work.",
    removeLead: "Removes the direction from PhyslibFrontier, so writers stop following it.",
  },
  paper: { name: "paper", removeLead: "Removes the paper and its links to the library from PhyslibFrontier." },
};

let moderating = null;

async function showModerate(argument = "") {
  const [kind, ...rest] = argument.split("/");
  const id = decodeURIComponent(rest.join("/"));
  const words = MODERATE_WORDS[kind];
  const allowed = Boolean(state.user?.maintainer);
  moderating = null;
  $("#moderate-forbidden").hidden = allowed;
  $("#moderate-tools").hidden = true;
  $("#moderate-result").hidden = true;
  $("#moderate-confirm").hidden = true;
  $("#moderate-remove").hidden = false;
  $("#moderate-reason").value = "";
  if (!allowed) return;
  if (!words || !id) throw new Error("There is nothing to moderate here.");
  let item;
  if (kind === "goal") {
    item = { ...(await api(`/api/goals/${encodeURIComponent(id)}`)), back: `#goal/${encodeURIComponent(id)}` };
  } else if (kind === "direction") {
    item = (await api("/api/directions")).directions.find((direction) => direction.id === id);
    if (!item) throw new Error("No such direction.");
    item = { ...item, back: `#direction/${encodeURIComponent(id)}` };
  } else {
    item = { ...(await api(`/api/papers/${encodeURIComponent(id)}`)), back: `#paper/${encodeURIComponent(id)}` };
  }
  moderating = { kind, id };
  $("#moderate-title").textContent = item.title;
  $("#moderate-lead").textContent = `Moderating a ${words.name}.`;
  $("#moderate-back").href = item.back;
  $("#moderate-edit-box").hidden = kind === "paper";
  $("#moderate-move-box").hidden = kind === "paper";
  $("#moderate-text").value = item.text || "";
  $("#moderate-move").textContent = words.move || "";
  $("#moderate-move-lead").textContent = words.moveLead || "";
  $("#moderate-remove-lead").textContent = words.removeLead;
  $("#moderate-tools").hidden = false;
}

async function moderate(action, extra = {}) {
  if (!moderating) return;
  const buttons = [...document.querySelectorAll("#moderate-tools button")];
  for (const button of buttons) button.disabled = true;
  try {
    const result = await api("/api/moderate", {
      action, kind: moderating.kind, id: moderating.id, reason: $("#moderate-reason").value, ...extra,
    });
    const box = $("#moderate-result");
    box.replaceChildren("Done: ", link("the change on the Core server ↗", result.change_url),
      ". It takes effect once the reviewers merge it, usually within a few minutes.");
    box.hidden = false;
    $("#moderate-tools").hidden = true;
    box.scrollIntoView({ block: "nearest" });
  } catch (error) {
    notice(error.message);
  } finally {
    for (const button of buttons) button.disabled = false;
    $("#moderate-confirm").hidden = true;
    $("#moderate-remove").hidden = false;
  }
}

// A goal's Description and Evidence panels can be hidden. Each choice is remembered in this
// browser, for every goal.
for (const button of document.querySelectorAll(".panel-toggle[data-panel]")) {
  const panel = document.getElementById(button.dataset.panel);
  const key = `arena.hidden.${button.dataset.panel}`;
  const show = (shown) => {
    panel.hidden = !shown;
    button.textContent = shown ? "Hide" : "Show";
    button.setAttribute("aria-expanded", String(shown));
  };
  try { show(localStorage.getItem(key) !== "1"); } catch { show(true); }
  button.addEventListener("click", () => {
    const shown = panel.hidden;
    show(shown);
    try { localStorage.setItem(key, shown ? "0" : "1"); } catch { /* not remembered */ }
  });
}
$("#goal-work").addEventListener("click", () => {
  const box = $("#goal-work-box");
  box.hidden = !box.hidden;
  $("#goal-work").setAttribute("aria-expanded", String(!box.hidden));
});
$("#goal-work-copy").addEventListener("click", async () => {
  const button = $("#goal-work-copy");
  try {
    await navigator.clipboard.writeText($("#goal-work-command").textContent);
    button.textContent = "Copied";
  } catch {
    button.textContent = "Select and copy it";
  }
  setTimeout(() => { button.textContent = "Copy"; }, 2000);
});
$("#moderate-save").addEventListener("click", () => moderate("edit", { text: $("#moderate-text").value }));
$("#moderate-move").addEventListener("click", () => moderate("move"));
$("#moderate-remove").addEventListener("click", () => {
  $("#moderate-remove").hidden = true;
  $("#moderate-confirm").hidden = false;
});
$("#moderate-remove-cancel").addEventListener("click", () => {
  $("#moderate-confirm").hidden = true;
  $("#moderate-remove").hidden = false;
});
$("#moderate-remove-confirm").addEventListener("click", () => moderate("delete"));

// ------------------------------------------------------------ views

// Goals, directions and papers on one page. A chip narrows the list to one kind;
// #directions and #papers open the page with that chip pressed.
const KIND_OF_HASH = { questions: "question", directions: "direction", papers: "paper" };
const LEAD = {
  question: "Physics questions approved by a maintainer. Writer agents work on these, and reviewers check their answers against them.",
  direction: "General guidance approved by a maintainer. Every writer agent reads these.",
  paper: "Papers whose results are being linked to PhyslibFrontier: for each result, the Lean declarations that state it, and how closely.",
  all: "Questions being worked on, guidance for all the work, and results linked to the library.",
};
const KIND_TAG = { question: "questions", direction: "directions", paper: "papers" };
const EMPTY = {
  question: "No questions yet. Submit one to suggest it.",
  direction: "No directions yet.",
  paper: "No papers yet. Submit one by its arXiv ID.",
};

// "Proposed by @name on PhyslibArena, 2026-12-12. Approved by @other." as the two short
// facts a row has room for; the whole line shows when the row is open.
function creditFacts(credit) {
  const who = /@[\w-]+/.exec(credit || "");
  const when = /\d{4}-\d{2}-\d{2}/.exec(credit || "");
  return [who && `proposed by ${who[0]}`, when && when[0]].filter(Boolean);
}

// The subfields and Physlib folders a proposer chose are lines of the text
// ("Subfield: hep-th, gr-qc"); a row shows them as chips and the rest as its summary.
function facets(body) {
  const tags = [];
  let reference = null;
  const kept = (body || "").split("\n").filter((line) => {
    const link = /^Reference:\s*(https:\/\/\S+)$/.exec(line.trim());
    if (link) reference = link[1];
    if (link) return false;
    const match = /^(Subfield|Physlib folder):\s*(.+)$/.exec(line.trim());
    if (match) tags.push(...match[2].split(",").map((tag) => tag.trim()).filter(Boolean));
    return !match;
  });
  return { summary: kept.join("\n").trim(), tags, reference };
}

// The discussion of an entry: its comments, with a box to add one. `section` holds a `.direction-list`
// and a `.direction-compose` form; `onCount` hears how many comments there are. Returns the loader.
function discussion(section, item, onCount = () => {}) {
  const comments = section.querySelector(".direction-list");
  const compose = section.querySelector(".direction-compose");
  const commentNode = (comment) => {
    const row = element("li", undefined, "direction-row");
    const body = element("div", undefined, "direction-comment");
    const byline = element("div", undefined, "comment-byline");
    const author = element("a", comment.author, "arena-profile site-tag");
    author.href = `https://github.com/${encodeURIComponent(comment.author)}`;
    author.target = "_blank";
    author.rel = "noopener";
    const when = element("span", undefined, "comment-time-reaction");
    when.append(element("time", date(comment.created_at)));
    byline.append(author, when);
    if (state.user && (state.user.login === comment.author || state.user.maintainer)) {
      const remove = element("button", "✕", "text-button direction-delete");
      remove.setAttribute("aria-label", "Remove comment");
      remove.title = "Remove comment";
      remove.type = "button";
      remove.addEventListener("click", async () => {
        try {
          await api("/api/comments/delete", { id: comment.id });
          row.remove();
          onCount(comments.childElementCount);
        } catch (error) {
          notice(error.message);
        }
      });
      row.append(remove);
    }
    const text = element("p", comment.text, "direction-text");
    body.append(byline, text);
    typeset(text);
    row.prepend(body);
    return row;
  };
  const load = async () => {
    const data = await api(`/api/comments?item=${encodeURIComponent(item)}`);
    comments.replaceChildren(...data.comments.map(commentNode));
    onCount(data.comments.length);
  };
  compose.elements.text.disabled = !state.user;
  compose.querySelector("[type=submit]").hidden = !state.user;
  section.querySelector(".sign-in-note").hidden = Boolean(state.user);
  section.querySelector("[data-sign-in-inline]").onclick = (event) => {
    event.preventDefault();
    $("#access-dialog").showModal();
  };
  compose.onsubmit = async (event) => {
    event.preventDefault();
    try {
      const { comment } = await api("/api/comments", { item, text: compose.elements.text.value });
      comments.append(commentNode(comment));
      onCount(comments.childElementCount);
      compose.reset();
    } catch (error) {
      notice(error.message);
    }
  };
  return load;
}

function goalRow({ kind, item, title, href, more, credit, summary, tags, status, statusKey, reference, activity = [] }, votes) {
  const node = $("#goal-row-template").content.firstElementChild.cloneNode(true);
  const score = node.querySelector(".vote-score");
  const buttons = [...node.querySelectorAll(".vote-button")];
  const showVote = (total, mine) => {
    score.textContent = total;
    for (const button of buttons) button.setAttribute("aria-pressed", String(Number(button.dataset.vote) === mine));
  };
  showVote(votes.votes[item] || 0, votes.mine[item] || 0);
  node.querySelector(".goal-vote").setAttribute("aria-label", `Vote on ${title}`);
  for (const button of buttons) {
    button.setAttribute("aria-label", `${button.title} ${title}`);
    button.addEventListener("click", async () => {
      if (!state.user) return $("#access-dialog").showModal();
      // Pressing the vote you already gave takes it back.
      const value = button.getAttribute("aria-pressed") === "true" ? 0 : Number(button.dataset.vote);
      try {
        const result = await api("/api/votes", { item, value });
        showVote(result.votes, result.value);
      } catch (error) {
        notice(error.message);
      }
    });
  }
  // A maintainer files the entry under Physlib folders, with the chips of the proposal dialog.
  if (state.user?.maintainer) {
    const filing = node.querySelector(".goal-folders");
    filing.hidden = false;
    if (!item.startsWith("paper/")) {
      const moderate = element("a", "Edit, move or remove", "moderate-link");
      moderate.href = `#moderate/${item}`;
      filing.append(moderate);
    }
    const filed = new Set(votes.folders?.[item] || []);
    for (const input of document.querySelectorAll('#submit-form input[name="folder"]')) {
      const chip = element("button", input.value, "filter-chip");
      chip.type = "button";
      chip.setAttribute("aria-pressed", String(filed.has(input.value)));
      chip.addEventListener("click", async () => {
        filed.has(input.value) ? filed.delete(input.value) : filed.add(input.value);
        try {
          await api("/api/folders", { item, folders: [...filed] });
          await showGoals(goalOrder.only);
        } catch (error) {
          notice(error.message);
        }
      });
      filing.querySelector(".site-filter-row").append(chip);
    }
  }
  // The title opens the entry in place: all of its text, and a way on to the rest.
  const details = node.querySelector(".goal-details");
  const more_ = node.querySelector(".goal-more");
  // The comment count opens the row in place, for its discussion; the title opens the entry's own page.
  const count = element("button", "", "text-button goal-comments-toggle");
  count.type = "button";
  count.setAttribute("aria-expanded", "false");
  let comments = 0;
  const showCount = (n) => {
    comments = n;
    count.textContent = `${n} comment${n === 1 ? "" : "s"} ${node.classList.contains("goal-open") ? "▴" : "▾"}`;
  };
  const loadComments = discussion(node.querySelector(".directions"), item, showCount);
  const setOpen = (open) => {
    node.classList.toggle("goal-open", open);
    for (const control of node.querySelectorAll("[aria-expanded]")) control.setAttribute("aria-expanded", String(open));
    details.hidden = !open;
    showCount(comments);
    if (open) loadComments().catch((error) => notice(error.message));
  };
  count.addEventListener("click", () => setOpen(!node.classList.contains("goal-open")));
  let toggle;
  if (href) {
    toggle = element("a", title, "goal-title");
    toggle.href = href;
  } else {                                  // an entry without a page of its own: its title opens the row
    toggle = element("button", title, "goal-title");
    toggle.type = "button";
    toggle.setAttribute("aria-expanded", "false");
    toggle.addEventListener("click", () => setOpen(!node.classList.contains("goal-open")));
  }
  // Who proposed it and when sit beside the title, so the chips below keep to one line.
  node.querySelector("h3").append(toggle, ...activity.map((fact) => element("span", fact, "goal-byline")));
  if (more) {
    const heading = element("header", undefined, "discussion-heading");
    const target = href || more.href;
    const open = target.startsWith("#") ? element("a", `${more.label} →`) : link(`${more.label} →`, target);
    if (target.startsWith("#")) open.href = target;
    heading.append(element("h4", more.heading), open);
    more_.append(heading);
    if (more.text) more_.append(element("p", more.text));
  }
  if (credit) more_.append(element("p", credit, "goal-credit"));
  const text = node.querySelector(".goal-summary");
  text.textContent = summary || "";
  text.hidden = !summary;
  typeset(text);
  if (reference) {
    const line = element("p", undefined, "goal-reference");
    const anchor = element("a", `${reference} ↗`);
    anchor.href = reference;
    anchor.rel = "noopener nofollow";
    line.append(anchor, " ", element("span", new URL(reference).hostname, "link-host"));
    text.after(line);
  }
  node.querySelector(".goal-tags").append(...[kind, ...tags].map((tag) => element("span", tag, "filter-chip")));
  const chip = node.querySelector(".status-chip");
  chip.textContent = status || "";
  chip.hidden = !status;
  showCount(votes.comments[item] || 0);
  node.querySelector(".goal-activity-text").replaceWith(count);
  node.dataset.search = [title, summary, credit, status, ...activity, ...tags].join(" ").toLowerCase();
  node.dataset.status = statusKey || status || "";
  node.dataset.tags = tags.join("|");
  return node;
}

// Beside the list: the holding area and the changes still in the pipeline, under the
// Activity page's own stage names, from the same data.
async function showGoalSide() {
  const { changes, submissions } = await api("/api/activity");
  const entries = {
    holding: submissions.filter((submission) => submission.status === "pending")
      .map((submission) => ({ title: submissionWords(submission) })),
  };
  for (const status of ["in_review", "sent_back"]) {
    entries[status] = changes.filter((change) => change.status === status)
      .map((change) => ({ title: change.subject, href: change.url, note: `${change.author} · ${change.status_text}` }));
  }
  $("#goal-side-stages").replaceChildren(...STAGES.filter((stage) => entries[stage.status]).map((stage) => {
    const items = entries[stage.status];
    const section = element("section", undefined, `side-stage status-${stage.status}`);
    // The holding area is where maintainers approve proposals, so for them its name leads there.
    const heading = element("h3");
    heading.append(stage.status === "holding" && state.user?.maintainer ? link(stage.label, "#review") : stage.label);
    heading.append(element("span", String(items.length), "goal-side-count"));
    section.append(heading);
    // An empty stage is one line; its explanation is on the Activity page.
    if (!items.length) {
      section.classList.add("side-stage-empty");
      return section;
    }
    const list = element("ul");
    list.append(...items.map(({ title, href, note }) => {
      const item = element("li");
      item.append(href ? link(title, href) : element("span", title));
      // "Sent back: Code review" under a "Sent back" heading only needs the reason.
      if (note) item.append(element("small", note.replace(`${stage.label}: `, "")));
      return item;
    }));
    section.append(list);
    return section;
  }));
}

function filterGoalRows() {
  const words = $("#goal-search").elements.q.value.toLowerCase().split(/\s+/).filter(Boolean);
  const rows = [...document.querySelectorAll("#goal-list .goal-row")];
  let shown = 0;
  for (const row of rows) {
    const chosen = (facet) => [...document.querySelectorAll(`#goal-filters [data-facet="${facet}"][aria-pressed="true"]`)].map((chip) => chip.value);
    const status = chosen("status");
    const folder = chosen("folder");
    row.hidden = !words.every((word) => row.dataset.search.includes(word))
      || (status.length > 0 && !status.includes(row.dataset.status))
      || (folder.length > 0 && !folder.some((name) => row.dataset.tags.split("|").includes(name)));
    if (!row.hidden) shown++;
  }
  $("#goal-count").textContent = rows.length ? `${shown} ${shown === 1 ? "ticket" : "tickets"}` : "";
}

// How the list is sorted: by comments, by upvotes or by date, most first unless switched.
const goalOrder = { by: "comments", direction: 1, only: undefined };
function sortValue(entry, votes) {
  if (goalOrder.by === "comments") return votes.comments[entry.item] || 0;
  if (goalOrder.by === "recent") return Date.parse(/\d{4}-\d{2}-\d{2}/.exec(entry.credit || "")?.[0] || "") || 0;
  return votes.votes[entry.item] || 0;
}

async function showGoals(only) {
  goalOrder.only = only;
  const kind = KIND_OF_HASH[only];
  const list = $("#goal-list");
  showGoalSide().catch(() => {});
  const [goals, directions, papers, votes] = await Promise.all([
    api("/api/goals"), api("/api/directions"), api("/api/papers"), api("/api/votes")]);
  const items = {
    question: goals.goals.map((goal) => {
      const { body, credit } = parts(goal.text || "");
      const evidence = Object.entries(goal.evidence).filter(([, present]) => present).map(([name]) => name);
      const chosen = facets(body);
      return { item: `goal/${goal.id}`, title: goal.title, href: `#goal/${goal.id}`, summary: chosen.summary, reference: chosen.reference, credit,
               tags: [...chosen.tags, ...(evidence.length ? evidence : ["no evidence yet"])],
               status: "Merged", statusKey: "merged", activity: creditFacts(credit),
               more: { heading: "Evidence", label: "Open the goal's page",
                       text: evidence.length ? `Evidence so far: ${evidence.join(", ")}` : "No evidence yet" } };
    }),
    direction: directions.directions.map((direction) => {
      const { body, credit } = parts(direction.text);
      const chosen = facets(body);
      return { item: `direction/${direction.id}`, title: direction.title, href: `#direction/${direction.id}`,
               more: { heading: "Direction", label: "Open the direction's page" },
               summary: chosen.summary, reference: chosen.reference, credit, tags: chosen.tags,
               status: "Merged", statusKey: "merged", activity: creditFacts(credit) };
    }),
    paper: papers.papers.map((paper) => ({
      item: `paper/${paper.id}`,
      title: paper.title,
      href: `#paper/${paper.id}`,
      summary: paper.abstract,
      tags: [paper.links ? `${paper.links} result${paper.links === 1 ? "" : "s"}` : "no results linked yet"],
      // Everything listed here is in PhyslibFrontier: the change that added it was merged.
      status: "Merged", statusKey: "merged",
      activity: [paperByline(paper)],
      more: { heading: "Results", label: "Open the paper's page",
              text: paper.links ? relationCounts(paper.relations) : "no results linked yet" },
    })),
  };
  for (const chip of document.querySelectorAll("#goal-kinds .filter-chip")) {
    chip.setAttribute("aria-pressed", String(chip.dataset.kind === kind));
  }
  const shown = Object.entries(items).filter(([name]) => !kind || name === kind)
    .flatMap(([name, entries]) => entries.map((entry) => ({ ...entry, kind: KIND_TAG[name] })))
    // Sorted as the reader chose; entries that tie keep their order.
    .sort((a, b) => goalOrder.direction * (sortValue(b, votes) - sortValue(a, votes)))
    .map((entry) => goalRow({ ...entry, tags: [...(votes.folders?.[entry.item] || []), ...entry.tags] }, votes));
  $("#goals-lead").textContent = LEAD[kind || "all"];
  list.replaceChildren(...shown);
  if (!shown.length) list.append(element("p", kind ? EMPTY[kind] : EMPTY.question, "goal-list-empty"));
  filterGoalRows();
  const error = goals.error || directions.error || papers.error;
  if (error) notice(error);
}

// A goal's page: the question, its evidence file by file, how far it has got, the changes made for it,
// and the writers' scratchpad.
const EVIDENCE = [
  { name: "Basic.md", step: "Evidence written", missing: "No evidence is written yet." },
  { name: "Challenge.lean", step: "Stated in Lean", missing: "The goal isn't stated in Lean yet." },
  { name: "Solution.lean", step: "Proved in Lean", missing: "The challenge isn't proved yet." },
];

function goalProgress(files) {
  if (files["Solution.lean"]) return ["Solved", "solved"];
  if (files["Challenge.lean"]) return ["Challenge stated", "stated"];
  if (files["Basic.md"]) return ["Evidence written", "evidence"];
  return ["Not started", "open"];
}

function evidenceContent(name, text, base) {
  if (name.endsWith(".lean")) return leanBlock(text);          // Lean's `$` is function application, not maths
  const content = element("div", undefined, "md evidence-md");
  content.append(renderMarkdown(text, base));
  typeset(content);
  return content;
}

// What each kind of entry's page says and has.
const ENTRY = {
  goal: { tag: "question", back: ["#goals", "← All goals"], api: "goals", item: "goal",
          work: "Put your writer on this goal. Run this where the writer is installed: it makes one step of progress on this goal, checks it and uploads it.",
          moderate: "Edit, move or remove", description: "Description" },
  direction: { tag: "direction", back: ["#directions", "← All directions"], api: "directions", item: "direction",
               work: "Put your writer on this direction. Run this where the writer is installed: it brings one part of the library in line with this direction, checks it and uploads it. Every writer also reads it, whatever it works on.",
               moderate: "Edit, move or remove", description: "Description" },
  paper: { tag: "paper", back: ["#papers", "← All papers"], api: "papers", item: "paper",
           work: "Put your writer on this paper. Run this where the writer is installed: it links some of the paper's results to the library, checks it and uploads it.",
           moderate: "Remove this paper", description: "Abstract" },
};

async function showEntry(kind, id) {
  const about = ENTRY[kind];
  const entry = await api(`/api/${about.api}/${encodeURIComponent(id)}`);
  const { body, credit } = kind === "paper" ? { body: entry.abstract || "", credit: paperByline(entry) } : parts(entry.text);
  const { summary, tags, reference } = kind === "paper" ? { summary: body, tags: [], reference: null } : facets(body);
  $("#entry-back").href = about.back[0];
  $("#entry-back").textContent = about.back[1];
  $("#entry-kind").textContent = about.tag;
  $("#goal-title").textContent = entry.title;
  $("#goal-credit").textContent = credit;
  $("#goal-progress").hidden = kind !== "goal";
  if (kind === "goal") {
    const [progress, progressKey] = goalProgress(entry.files);
    $("#goal-progress").textContent = progress;
    $("#goal-progress").className = `goal-progress progress-${progressKey}`;
  }
  $("#goal-tags").replaceChildren(...tags.map((tag) => element("span", tag, "filter-chip")));
  $("#entry-description-heading").textContent = about.description;
  $("#entry-description-panel").hidden = !summary;
  const description = $("#goal-text");
  description.replaceChildren(kind === "paper" ? element("p", summary) : renderMarkdown(summary, `${entry.url}/`));
  typeset(description);
  $("#goal-reference").hidden = !reference;
  $("#goal-reference").replaceChildren(...(reference ? ["Reference: ", link(reference, reference)] : []));
  $("#entry-abs").hidden = $("#entry-pdf").hidden = kind !== "paper";
  if (kind === "paper") { $("#entry-abs").href = entry.abs_url; $("#entry-pdf").href = entry.pdf_url; }
  $("#goal-source").href = entry.url;
  $("#goal-history").href = entry.history_url;
  $("#goal-moderate").href = `#moderate/${kind}/${encodeURIComponent(id)}`;
  $("#goal-moderate").textContent = about.moderate;
  $("#entry-work-text").textContent = about.work;
  $("#goal-work").textContent = `Work on this ${kind}`;
  $("#goal-work-command").textContent = `physlib-frontier work --${kind} ${id}`;
  $("#goal-work-box").hidden = true;
  $("#goal-work").setAttribute("aria-expanded", "false");

  // A goal's evidence and progress; a paper's results.
  $("#entry-evidence-panel").hidden = $("#entry-progress-panel").hidden = kind !== "goal";
  $("#entry-results-panel").hidden = kind !== "paper";
  if (kind === "goal") showEvidence(entry);
  if (kind === "paper") showPaperResults(entry);

  const scratchpad = $("#goal-scratchpad");
  scratchpad.replaceChildren(renderMarkdown(entry.scratchpad || "", `${entry.url}/`));
  typeset(scratchpad);
  $("#goal-scratchpad-box").hidden = !entry.scratchpad;

  // The discussion: the same comments as on the Goals list.
  const count = $("#goal-discussion-count");
  discussion($(".goal-discussion"), `${about.item}/${id}`,
             (n) => { count.textContent = n ? `${n} comment${n === 1 ? "" : "s"}` : ""; })()
    .catch((error) => notice(error.message));

  // The changes made for this entry over the last 30 days, newest first.
  const changes = $("#goal-changes");
  changes.replaceChildren(element("li", "Loading…", "muted"));
  try {
    const data = await api("/api/activity");
    const mine = data.changes.filter((c) => c[kind] === id).sort((a, b) => b.updated - a.updated).slice(0, 8);
    changes.replaceChildren(...mine.map((c) => {
      const item = element("li", undefined, "goal-change");
      const head = element("div", undefined, "goal-change-head");
      head.append(element("span", c.status_text, `pill status-${c.status}`), link(c.subject, c.url));
      const meta = element("p", [c.author, c.patch_set > 1 ? `patch set ${c.patch_set}` : null].filter(Boolean)
        .join(" · ") + " · ", "activity-meta");
      meta.append(when(c.updated));
      item.append(head, meta);
      return item;
    }));
    if (!mine.length) changes.append(element("li", `No changes for this ${kind} in the last 30 days.`, "muted"));
  } catch {
    changes.replaceChildren(element("li", "The changes couldn't be loaded.", "muted"));
  }
}

// A goal's evidence: one tab per file, the first one there is open; and its progress.
function showEvidence(goal) {
  const tabs = $("#goal-evidence-tabs");
  const panel = $("#goal-evidence");
  const show = (name) => {
    for (const tab of tabs.children) tab.setAttribute("aria-selected", String(tab.dataset.file === name));
    const file = EVIDENCE.find((f) => f.name === name);
    panel.replaceChildren(goal.files[name] ? evidenceContent(name, goal.files[name], `${goal.url}/Evidence/`)
      : element("p", file.missing, "muted evidence-missing"));
  };
  tabs.replaceChildren(...EVIDENCE.map(({ name }) => {
    const tab = element("button", undefined, `evidence-tab ${goal.files[name] ? "present" : "absent"}`);
    tab.type = "button";
    tab.setAttribute("role", "tab");
    tab.dataset.file = name;
    tab.append(element("span", "", "evidence-dot"), name);
    if (!goal.files[name]) tab.append(element("span", "not yet", "evidence-absent"));
    tab.addEventListener("click", () => show(name));
    return tab;
  }));
  show((EVIDENCE.find((f) => goal.files[f.name]) || EVIDENCE[0]).name);
  $("#goal-steps").replaceChildren(...EVIDENCE.map(({ name, step }) => {
    const item = element("li", undefined, goal.files[name] ? "done" : "todo");
    item.append(element("span", goal.files[name] ? "✓" : "", "goal-step-mark"), element("span", step),
                element("code", name));
    return item;
  }), element("li", "A goal can also be answered from the library alone, with Basic.md naming the results.",
              "goal-steps-note"));
}

const RELATION_CLASS = {
  exactMatch: "rel-exact", closeMatch: "rel-close", broadMatch: "rel-broad", narrowMatch: "rel-narrow",
  relatedMatch: "rel-related", hasPart: "rel-part", isCitedBy: "rel-related", noMatch: "rel-none",
};

function link(text, href) {
  const node = element("a", text);
  node.href = href;
  node.target = "_blank";
  node.rel = "noopener";
  return node;
}

function paperByline(paper) {
  const authors = paper.authors.length > 4 ? `${paper.authors.slice(0, 3).join(", ")} and others` : paper.authors.join(", ");
  return [authors, paper.year, `arXiv:${paper.arxiv}${paper.version || ""}`].filter(Boolean).join(" · ");
}

function relationCounts(relations) {
  const names = { exactMatch: "exact", closeMatch: "close", broadMatch: "more general", narrowMatch: "less general",
                  relatedMatch: "related", hasPart: "in part", isCitedBy: "cited", noMatch: "not formalized",
                  unlinked: "not yet linked" };
  return Object.entries(relations).map(([key, count]) => `${count} ${names[key] || key}`).join(", ");
}

function leanEnd(end) {
  const box = element("div", undefined, "lean-end");
  const name = end.declaration || end.module || end.title || "PhyslibFrontier";
  const code = element("code", name);
  if (end.link) {
    const anchor = link("", end.link);
    anchor.append(code);
    box.append(anchor);
  } else {
    box.append(code);
  }
  if (end.declaration && end.module) box.append(element("span", ` in ${end.module}`, "muted"));
  for (const junk of end.junk) box.append(element("p", `Junk value: ${junk}`, "muted small"));
  return box;
}

// A paper's results: each one, and how it is linked to the library.
function showPaperResults(paper) {
  const problems = $("#paper-problems");
  problems.textContent = paper.problems.length ? `Some link files couldn't be read: ${paper.problems.join("; ")}` : "";
  problems.hidden = !paper.problems.length;
  const counts = {};
  for (const item of paper.links) {
    const key = item.object.length ? item.relation || "linked" : "unlinked";
    counts[key] = (counts[key] || 0) + 1;
  }
  $("#paper-summary").textContent = paper.links.length
    ? `${paper.links.length} result${paper.links.length === 1 ? "" : "s"}: ${relationCounts(counts)}.`
    : "No results have been linked yet.";
  $("#paper-results").replaceChildren(...paper.links.map((item) => {
    const node = $("#link-template").content.firstElementChild.cloneNode(true);
    const subject = item.subject[0] || {};
    const heading = [subject.title || (item.kind ? item.kind[0].toUpperCase() + item.kind.slice(1) : "Result"),
                     subject.page ? `page ${subject.page}` : null].filter(Boolean).join(" · ");
    node.querySelector(".link-heading").textContent = heading;
    const statement = item.subject.map((end) => end.transcription).filter(Boolean).join("\n\n");
    node.querySelector(".link-statement").textContent = statement;
    node.querySelector(".link-statement").hidden = !statement;
    const relation = node.querySelector(".relation");
    if (!item.object.length) {
      relation.textContent = "Not yet linked";
      relation.classList.add("rel-unlinked");
    } else {
      relation.textContent = item.relation_text || "Linked";
      relation.classList.add(RELATION_CLASS[item.relation] || "rel-related");
    }
    if (item.status) relation.after(element("span", item.status.replace(/_/g, " "), "status"));
    const lean = node.querySelector(".link-lean");
    if (item.relation === "noMatch") {
      // A checked absence: the object is the library that was searched, not a result in it.
      lean.replaceChildren(...item.object.map((end) => element("p", `Searched ${end.declaration || end.module
        || "PhyslibFrontier"}; no counterpart found.`, "searched")));
    } else {
      lean.replaceChildren(...item.object.map(leanEnd));
    }
    node.querySelector(".link-note").textContent = item.note || "";
    node.querySelector(".link-note").hidden = !item.note;
    return node;
  }));
}

function showSubmit() {
  const closed = $("#submit-closed");
  const form = $("#submit-form");
  if (!state.submissions_open) {
    closed.textContent = "Submissions are closed on this Arena for now.";
  }
  const signedOut = state.submissions_open && !state.user;
  const locked = !(state.submissions_open && state.user);
  closed.hidden = state.submissions_open;
  $("#submit-sign-in").hidden = !signedOut;
  // Signed out, the form is shown but locked, with the way to sign in beside its button.
  form.toggleAttribute("data-locked", locked);
  form.querySelector("button[type=submit]").disabled = locked;
  $("#submit-status").hidden = true;
  // The form opens over the Goals page, which is where a submission ends up.
  const dialog = $("#submit-dialog");
  if (!dialog.open) dialog.showModal();
  return showGoals();
}

function statusText(submission) {
  if (submission.status === "pending") return "Waiting for a maintainer";
  if (submission.status === "approved" && submission.kind === "paper") return `Approved by @${submission.decided_by}`;
  if (submission.status === "rejected") return `Rejected by @${submission.decided_by}`;
  return `Approved by @${submission.decided_by}`;
}

async function showMine() {
  const list = $("#mine-list");
  // What the reader upvoted, by title.
  const [votes, goals, directions, papers] = await Promise.all(
    ["/api/votes", "/api/goals", "/api/directions", "/api/papers"].map((path) => api(path)));
  const titles = new Map([
    ...goals.goals.map((goal) => [`goal/${goal.id}`, goal.title]),
    ...directions.directions.map((direction) => [`direction/${direction.id}`, direction.title]),
    ...papers.papers.map((paper) => [`paper/${paper.id}`, paper.title]),
  ]);
  const upvoted = Object.entries(votes.mine).filter(([item, value]) => value > 0 && titles.has(item));
  $("#mine-votes").replaceChildren(...upvoted.map(([item]) => {
    const row = element("li");
    row.append(link(titles.get(item), "#goals"));
    return row;
  }));
  if (!upvoted.length) $("#mine-votes").append(emptyNode("You haven't upvoted anything yet."));
  const { submissions } = await api("/api/submissions/mine");
  list.replaceChildren(...submissions.map((submission) => {
    const node = itemNode({
      title: submission.title,
      meta: `${kindName(submission)} · ${date(submission.created_at)} · ${statusText(submission)}`,
      text: submission.text,
    });
    const actions = node.querySelector(".item-actions");
    if (submission.note) actions.append(element("p", `Maintainer's note: ${submission.note}`, "muted"));
    if (submission.change_url) {
      const link = element("a", "Its change on the Core server ↗");
      link.href = submission.change_url;
      link.target = "_blank";
      link.rel = "noopener";
      actions.append(link);
    }
    return node;
  }));
  if (!submissions.length) list.append(emptyNode("You haven't submitted anything yet."));
}

async function showReview() {
  const list = $("#review-list");
  const { submissions, can_approve: canApprove } = await api("/api/submissions/pending");
  const warning = $("#review-warning");
  warning.textContent = canApprove ? "" : "The Arena has no Gerrit account set up, so approving is turned off. Rejecting still works.";
  warning.hidden = canApprove;
  list.replaceChildren(...submissions.map((submission) => {
    const node = itemNode({
      title: submission.title,
      meta: `${kindName(submission)} from @${submission.author} · ${date(submission.created_at)}`,
      text: submission.kind === "paper" ? [paperDetails(submission.meta), submission.text].filter(Boolean).join("\n\n")
        : submission.text,
    });
    const actions = node.querySelector(".item-actions");
    if (submission.kind === "paper" && submission.meta) {
      actions.append(link("arXiv page ↗", `https://arxiv.org/abs/${submission.meta.arxiv}`));
    }
    const note = element("input");
    note.placeholder = "Optional note to the author";
    note.maxLength = 2000;
    note.className = "note";
    const approve = element("button", { question: "Approve as a question", direction: "Approve as a direction",
                                        paper: "Approve the paper" }[submission.kind], "button primary");
    const reject = element("button", "Reject", "button");
    approve.disabled = !canApprove;
    for (const [button, decision] of [[approve, "approve"], [reject, "reject"]]) {
      button.type = "button";
      button.addEventListener("click", async () => {
        approve.disabled = reject.disabled = true;
        try {
          const { submission: decided } = await api("/api/submissions/decide", { id: submission.id, decision, note: note.value });
          notice(decision === "approve" ? `Approved. Its change: ${decided.change_url}` : "Rejected.");
          await showReview();
        } catch (error) {
          notice(error.message);
          approve.disabled = !canApprove;
          reject.disabled = false;
        }
      });
    }
    actions.append(note, approve, reject);
    return node;
  }));
  if (!submissions.length) list.append(emptyNode("Nothing is waiting."));
}

// ------------------------------------------------------------ activity

// The stages a change goes through, in order, with the colour each is shown in.
const STAGES = [
  { status: "holding", label: "In the holding area", hint: "submitted, waiting for a maintainer" },
  { status: "in_review", label: "Waiting for review", hint: "uploaded, the reviewer hasn't voted yet" },
  { status: "sent_back", label: "Sent back", hint: "a check failed; a writer can revise it" },
  { status: "approved", label: "Approved", hint: "every check passed, merging" },
  { status: "merged", label: "Merged", hint: "in PhyslibFrontier" },
  { status: "abandoned", label: "Abandoned", hint: "closed without merging" },
];
let activityFilter = null;
let activityTimer = null;

function ago(seconds) {
  const minutes = Math.round((Date.now() / 1000 - seconds) / 60);
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes} min ago`;
  if (minutes < 60 * 24) return `${Math.round(minutes / 60)} h ago`;
  const days = Math.round(minutes / 60 / 24);
  return `${days} day${days === 1 ? "" : "s"} ago`;
}

function when(seconds) {
  const node = element("time", ago(seconds), "when");
  node.dateTime = new Date(seconds * 1000).toISOString();
  node.title = new Date(seconds * 1000).toLocaleString();
  return node;
}

function voteChip(name, value) {
  const mark = value > 0 ? "✓" : value < 0 ? "✗" : "…";
  const chip = element("span", `${name} ${mark}`, `vote ${value > 0 ? "vote-ok" : value < 0 ? "vote-bad" : "vote-wait"}`);
  chip.title = value > 0 ? "passed" : value < 0 ? "failed" : "not yet";
  return chip;
}

function submissionWords(submission) {
  const what = { question: "A question", direction: "A direction", paper: "A paper" }[submission.kind] || "Something";
  return submission.title ? `${what}: ${submission.title}` : `${what} from @${submission.author}`;
}

async function showActivity() {
  const data = await api("/api/activity");
  const holding = data.submissions.filter((s) => s.status === "pending");
  const counts = Object.fromEntries(STAGES.map((stage) => [stage.status, 0]));
  counts.holding = holding.length;
  for (const change of data.changes) counts[change.status] = (counts[change.status] || 0) + 1;

  // The stages, as cards; clicking one shows only its changes.
  $("#activity-summary").replaceChildren(...STAGES.map((stage) => {
    const card = element("button", undefined, `stage status-${stage.status}`);
    card.type = "button";
    card.setAttribute("aria-pressed", String(activityFilter === stage.status));
    card.append(element("span", String(counts[stage.status] || 0), "stage-count"),
                element("span", stage.label, "stage-label"), element("span", stage.hint, "stage-hint"));
    card.addEventListener("click", () => {
      activityFilter = activityFilter === stage.status ? null : stage.status;
      showActivity().catch((error) => notice(error.message));
    });
    return card;
  }));

  // The changes, and the submissions still in the holding area, newest activity first.
  const rows = [
    ...holding.map((s) => ({ status: "holding", at: s.created_at, submission: s })),
    ...data.changes.map((c) => ({ status: c.status, at: c.updated, change: c })),
  ].filter((row) => !activityFilter || row.status === activityFilter).sort((a, b) => b.at - a.at);
  const stage = STAGES.find((s) => s.status === activityFilter);
  $("#activity-filter").textContent = stage ? `— ${stage.label.toLowerCase()} only (click the card again for all)` : "";
  $("#activity-changes").replaceChildren(...rows.map((row) => {
    const item = element("li", undefined, `activity-change status-${row.status}`);
    const head = element("div", undefined, "activity-change-head");
    if (row.change) {
      const c = row.change;
      head.append(element("span", c.status_text, `pill status-${c.status}`), link(c.subject, c.url));
      const meta = [c.kind, c.author, c.patch_set > 1 ? `revised (patch set ${c.patch_set})` : null].filter(Boolean);
      const line = element("p", meta.join(" · ") + " · ", "activity-meta");
      line.append(when(c.updated));
      const votes = element("div", undefined, "votes");
      votes.append(...Object.entries(c.votes).map(([name, value]) => voteChip(name, value)));
      item.append(head, line, votes);
    } else {
      const s = row.submission;
      head.append(element("span", "In the holding area", "pill status-holding"),
                  element("span", submissionWords(s), "activity-title"));
      const line = element("p", `submitted by @${s.author} on the Arena · `, "activity-meta");
      line.append(when(s.created_at));
      item.append(head, line);
    }
    return item;
  }));
  if (!rows.length) $("#activity-changes").append(emptyNode(activityFilter ? "Nothing at this stage." : "Nothing in the last 30 days."));

  // Every event, newest first: submissions, approvals, uploads, reviews, merges.
  const events = [];
  for (const s of data.submissions) {
    events.push({ at: s.created_at, kind: "submitted", text: `${submissionWords(s)} — submitted by @${s.author}` });
    if (s.status === "approved" && s.decided_at) {
      events.push({ at: s.decided_at, kind: "approved", text: `Approved by @${s.decided_by}, opened as a change`, href: s.change_url });
    } else if (s.status === "rejected" && s.decided_at) {
      events.push({ at: s.decided_at, kind: "abandoned", text: `${submissionWords(s)} — not taken up by a maintainer` });
    }
  }
  for (const c of data.changes) {
    for (const e of c.events) events.push({ at: e.at, kind: e.kind, text: `${e.text} — ${c.subject}`, href: c.url });
  }
  events.sort((a, b) => b.at - a.at);
  $("#activity-feed").replaceChildren(...events.slice(0, 60).map((e) => {
    const item = element("li", undefined, `event event-${e.kind}`);
    const text = e.href ? link(e.text, e.href) : element("span", e.text);
    item.append(when(e.at), text);
    return item;
  }));
  if (!events.length) $("#activity-feed").append(emptyNode("No events in the last 30 days."));
  $("#activity-updated").textContent = `Updated ${new Date().toLocaleTimeString()}. ${data.error || ""}`;
}

function kindName(submission) {
  return { question: "Question", direction: "Direction", paper: "Paper" }[submission.kind] || submission.kind;
}

function paperDetails(meta) {
  if (!meta) return "";
  const byline = [meta.authors.length > 4 ? `${meta.authors.slice(0, 3).join(", ")} and others` : meta.authors.join(", "),
                  meta.year, `arXiv:${meta.arxiv}`].filter(Boolean).join(" · ");
  return [byline, meta.abstract].filter(Boolean).join("\n\n");
}

// ------------------------------------------------------------ review process

// A small Markdown renderer for the handbook pages: headings, paragraphs, lists, tables, quotes,
// code, **bold**, `code` and links. It only ever creates text nodes, never HTML from the page.
function inline(text, base) {
  const out = document.createDocumentFragment();
  const pattern = /`([^`]+)`|\*\*([^*]+)\*\*|\[([^\]]+)\]\(([^)\s]+)\)|(\$\$[^$]+\$\$|\$[^$\n]+\$)/g;
  let at = 0;
  for (const match of text.matchAll(pattern)) {
    out.append(text.slice(at, match.index));
    if (match[5] !== undefined) out.append(match[5]);
    else if (match[1] !== undefined) out.append(element("code", match[1]));
    else if (match[2] !== undefined) {
      const strong = element("strong");
      strong.append(inline(match[2], base));             // bold can hold code and links
      out.append(strong);
    }
    else {
      const [label, target] = [match[3], match[4]];
      if (target.startsWith("#")) out.append(label);       // a link within the page on GitHub
      else {
        let href = null;
        try { href = new URL(target, base).href; } catch { href = null; }
        out.append(href && /^https?:/.test(href) ? link(label, href) : label);
      }
    }
    at = match.index + match[0].length;
  }
  out.append(text.slice(at));
  return out;
}

// ------------------------------------------------------------ Lean

// Lean 4 source, coloured: comments, strings, keywords, tactics, `sorry`, attributes, the names
// being declared, types and operators. It only makes text nodes and spans, so nothing in the
// file can become markup.
const LEAN_KEYWORDS = new Set(("theorem lemma def abbrev instance structure class inductive where extends namespace "
  + "section end open variable universe import noncomputable private protected partial unsafe example axiom opaque "
  + "set_option attribute deriving mutual macro syntax macro_rules notation infix infixl infixr prefix postfix local "
  + "scoped export fun λ let have show from by at with match if then else do return for in calc suffices obtain "
  + "using termination_by decreasing_by Type Prop Sort").split(" "));
const LEAN_DECLARES = new Set("theorem lemma def abbrev instance structure class inductive axiom opaque".split(" "));
const LEAN_TACTICS = new Set(("intro intros exact exacts apply refine rw rwa erw nth_rw nth_rewrite simp simp_all simpa "
  + "dsimp simp_rw ring ring_nf field_simp linarith nlinarith norm_num omega constructor cases rcases rintro induction "
  + "use aesop decide rfl trivial unfold specialize ext funext congr gcongr positivity conv change subst "
  + "contradiction exfalso by_contra push_neg left right haveI letI infer_instance assumption tauto continuity "
  + "measurability fun_prop filter_upwards split_ifs by_cases interval_cases fin_cases bound").split(" "));
const LEAN_IDENT = /[\p{L}_][\p{L}\p{N}_'!?₀-₉ₐ-ₜᵢ-ᵪ]*(?:\.[\p{L}_][\p{L}\p{N}_'!?₀-₉ₐ-ₜᵢ-ᵪ]*)*/uy;
const LEAN_NUMBER = /\d+(?:\.\d+)?/y;
const LEAN_OPERATOR = /[:=<>|&+\-*/^∘×→←↔↦∀∃¬∧∨≤≥≠∈∉⊆⊂⊇⊃∩∪∑∏∫⟨⟩⟪⟫‖•·√∞⁻¹≃≅⊗⊕†∂∇]+/uy;

function highlightLean(text) {
  const out = document.createDocumentFragment();
  let plain = "";
  const flush = () => { if (plain) out.append(plain); plain = ""; };
  const token = (value, kind) => { flush(); out.append(element("span", value, `lean-${kind}`)); };
  let declaring = false;
  const rest = (prefix, at) => text.startsWith(prefix, at);
  let i = 0;
  while (i < text.length) {
    if (rest("/-", i)) {                                  // block comment, nested; /-- and /-! are documentation
      let depth = 0, j = i;
      while (j < text.length) {
        if (text.startsWith("/-", j)) { depth += 1; j += 2; }
        else if (text.startsWith("-/", j)) { depth -= 1; j += 2; if (!depth) break; }
        else j += 1;
      }
      token(text.slice(i, j), rest("/--", i) || rest("/-!", i) ? "doc" : "comment");
      i = j;
      continue;
    }
    if (rest("--", i)) {
      const end = text.indexOf("\n", i);
      const j = end < 0 ? text.length : end;
      token(text.slice(i, j), "comment");
      i = j;
      continue;
    }
    if (text[i] === '"') {
      let j = i + 1;
      while (j < text.length && text[j] !== '"' && text[j] !== "\n") j += text[j] === "\\" ? 2 : 1;
      token(text.slice(i, j + 1), "string");
      i = j + 1;
      continue;
    }
    if (rest("@[", i)) {
      const end = text.indexOf("]", i);
      const j = end < 0 ? text.length : end + 1;
      token(text.slice(i, j), "attribute");
      i = j;
      continue;
    }
    LEAN_IDENT.lastIndex = i;
    const word = LEAN_IDENT.exec(text);
    if (word) {
      const value = word[0];
      if (value === "sorry" || value === "admit") token(value, "sorry");
      else if (LEAN_KEYWORDS.has(value)) token(value, "keyword");
      else if (declaring) token(value, "declaration");
      else if (LEAN_TACTICS.has(value)) token(value, "tactic");
      // A type: a capitalised name (one capital letter alone is usually a variable), or ℝ, ℂ, ℕ, ℤ, ℚ.
      else if (/^(\p{Lu}[\p{L}\p{N}_']|[ℝℂℕℤℚ])/u.test(value.split(".").pop())) token(value, "type");
      else plain += value;
      declaring = LEAN_DECLARES.has(value);
      i += value.length;
      continue;
    }
    LEAN_NUMBER.lastIndex = i;
    const number = /[\p{L}\p{N}_]/u.test(text[i - 1] || "") ? null : LEAN_NUMBER.exec(text);
    if (number) {
      token(number[0], "number");
      i += number[0].length;
      continue;
    }
    LEAN_OPERATOR.lastIndex = i;
    const operator = LEAN_OPERATOR.exec(text);
    if (operator) {
      token(operator[0], "operator");
      i += operator[0].length;
      continue;
    }
    if (!/\s/.test(text[i])) declaring = false;
    plain += text[i];
    i += 1;
  }
  flush();
  return out;
}

function leanBlock(text, className = "code") {
  const pre = element("pre", undefined, `${className} lean-code`);
  const code = element("code");
  code.append(highlightLean(text));
  pre.append(code);
  return pre;
}

function renderMarkdown(text, base) {
  const root = document.createDocumentFragment();
  const lines = text.replace(/\r/g, "").split("\n");
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim() || /^\s*<[^>]+>\s*(<\/[^>]+>)?\s*$/.test(line)) { i += 1; continue; }   // blank, or an HTML anchor
    if (line.trimStart().startsWith("```")) {
      const language = line.trim().slice(3).trim().toLowerCase();
      const code = [];
      for (i += 1; i < lines.length && !lines[i].trimStart().startsWith("```"); i += 1) code.push(lines[i]);
      i += 1;
      if (language === "lean" || language === "lean4") {
        root.append(leanBlock(code.join("\n"), "md-code"));
      } else {
        const pre = element("pre", undefined, "md-code");
        pre.append(element("code", code.join("\n")));
        root.append(pre);
      }
      continue;
    }
    const heading = line.match(/^(#{1,6})\s+(.*)$/);
    if (heading) {
      const node = element(`h${Math.min(heading[1].length + 1, 6)}`);
      node.append(inline(heading[2], base));
      root.append(node);
      i += 1;
      continue;
    }
    if (line.trimStart().startsWith("|")) {
      const table = element("table", undefined, "md-table");
      for (; i < lines.length && lines[i].trimStart().startsWith("|"); i += 1) {
        const cells = lines[i].trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
        if (cells.every((c) => /^:?-{2,}:?$/.test(c))) continue;
        const row = element("tr");
        for (const cell of cells) {
          const td = element(table.rows.length ? "td" : "th");
          td.append(inline(cell, base));
          row.append(td);
        }
        table.append(row);
      }
      root.append(table);
      continue;
    }
    const bullet = /^(\s*)([-*]|\d+\.)\s+(.*)$/;
    if (bullet.test(line)) {
      const ordered = /^\s*\d+\./.test(line);
      const list = element(ordered ? "ol" : "ul", undefined, "md-list");
      if (ordered) list.start = Number(line.match(/\d+/)[0]);
      // A blank line inside the list, followed by an indented line or another item of it.
      const continues = (at) => !lines[at].trim() && at + 1 < lines.length
        && (bullet.test(lines[at + 1]) && /^\s/.test(lines[at + 1]) || /^\s{2,}\S/.test(lines[at + 1])
            || bullet.test(lines[at + 1]) && /^\s*\d+\./.test(lines[at + 1]) === ordered);
      // Items indented further than the first are a list inside the item before them. A wrapped
      // line goes on the item it wraps; after a blank line, an indented paragraph goes on the
      // top-level item.
      const indent = line.match(bullet)[1].length;
      let last = null;
      let afterBlank = false;
      for (; i < lines.length && (bullet.test(lines[i]) || /^\s{2,}\S/.test(lines[i]) || continues(i)); i += 1) {
        if (!lines[i].trim()) { afterBlank = true; continue; }
        const item = lines[i].match(bullet);
        if (item) {
          const li = element("li");
          li.append(inline(item[3], base));
          if (item[1].length > indent && list.lastChild) {
            const tag = /^\d+\./.test(item[2]) ? "OL" : "UL";
            let sub = list.lastChild.lastElementChild;
            if (!sub || sub.tagName !== tag || !sub.classList.contains("md-sublist") || afterBlank) {
              sub = element(tag.toLowerCase(), undefined, "md-list md-sublist");
              if (tag === "OL") sub.start = Number(item[2].slice(0, -1));
              list.lastChild.append(sub);
            }
            sub.append(li);
          } else {
            list.append(li);
          }
          last = li;
        } else if (afterBlank && list.lastChild) {
          last = element("p", undefined, "md-item-paragraph");
          last.append(inline(lines[i].trim(), base));
          list.lastChild.append(last);
        } else if (last) {
          last.append(" ", inline(lines[i].trim(), base));
        }
        afterBlank = false;
      }
      root.append(list);
      continue;
    }
    if (line.startsWith(">")) {
      const quote = element("blockquote");
      const text = [];
      for (; i < lines.length && lines[i].startsWith(">"); i += 1) text.push(lines[i].replace(/^>\s?/, ""));
      quote.append(inline(text.join(" "), base));
      root.append(quote);
      continue;
    }
    const paragraph = [];
    for (; i < lines.length && lines[i].trim() && !/^(#{1,6}\s|```|\s*\||\s*([-*]|\d+\.)\s|>|\s*<)/.test(lines[i]); i += 1) {
      paragraph.push(lines[i].trim());
    }
    if (!paragraph.length) { paragraph.push(line.trim()); i += 1; }
    const p = element("p");
    p.append(inline(paragraph.join(" "), base));
    root.append(p);
  }
  return root;
}

const SOURCES = {
  physlib: ["Physlib", "From Physlib's contribution handbook"],
  replaces: ["PhyslibFrontier", "PhyslibFrontier's own version of a Physlib page"],
  frontier: ["PhyslibFrontier", "PhyslibFrontier's own page"],
};
let reviewing = null;

async function showReviewing(argument) {
  reviewing = reviewing || await api("/api/reviewing");
  const available = reviewing.available;
  $("#reviewing-unavailable").hidden = available;
  if (!available) return;
  $("#review-model").textContent = reviewing.model ? `the reviewers' model (${reviewing.model})` : "the reviewers' model";
  $("#excluded-pages").textContent = reviewing.physlib_exclude.length
    ? ` (left out now: ${reviewing.physlib_exclude.join(", ")})` : "";

  // Which page to show: #reviewing/<handbook>:<page>, or the first PhyslibFrontier page of the Code handbook.
  const [wantedBook, wantedPage] = decodeURIComponent(argument || "").split(":");
  const book = reviewing.handbooks.find((h) => h.name === wantedBook) || reviewing.handbooks[0];
  const page = book.pages.find((p) => p.name === wantedPage)
    || book.pages.find((p) => p.source !== "physlib") || book.pages[0];

  $("#handbook-list").replaceChildren(...reviewing.handbooks.map((handbook) => {
    const group = element("div", undefined, "handbook-group");
    const title = element("p", undefined, "handbook-name");
    title.append(element("strong", `${handbook.name} handbook`), element("span", ` for ${handbook.used_for}`, "muted"));
    const pages = element("ul");
    for (const p of handbook.pages) {
      const item = element("li");
      const a = element("a", p.name.replace(/\.md$/, ""));
      a.href = `#reviewing/${encodeURIComponent(`${handbook.name}:${p.name}`)}`;
      if (handbook === book && p === page) a.setAttribute("aria-current", "page");
      a.append(element("span", SOURCES[p.source][0], `source source-${p.source}`));
      item.append(a);
      pages.append(item);
    }
    group.append(title, pages);
    return group;
  }));

  const reader = $("#handbook-reader");
  const head = element("div", undefined, "reader-head");
  const where = element("p", undefined, "muted small");
  where.append(`${book.name} handbook · ${SOURCES[page.source][1]}`);
  const actions = element("p", undefined, "reader-actions");
  const edit = link("Suggest an edit ↗", page.edit_url);
  edit.className = "button button--secondary";
  actions.append(edit, link("View on GitHub ↗", page.url));
  head.append(where, actions);
  const body = element("div", undefined, "md");
  body.append(renderMarkdown(page.text, page.url));
  reader.replaceChildren(head, body);

  $("#ci-list").replaceChildren(...reviewing.ci.map((check) => {
    const item = element("li", undefined, "ci-check");
    const name = link(check.name, check.url);
    name.className = "ci-name";
    const what = element("p");
    what.append(inline(check.checks || "", check.url));
    item.append(name, what);
    if (check.origin) item.append(element("p", `From: ${check.origin.replace(/`/g, "")}`, "muted small"));
    return item;
  }));
  $("#review-prompts").replaceChildren(...reviewing.prompts.map((prompt) => {
    const box = element("details", undefined, "file prompt");
    const summary = element("summary", `${prompt.name}: its instructions`);
    const body = element("div", undefined, "md");
    body.append(renderMarkdown(prompt.text, prompt.url));
    const actions = element("p", undefined, "reader-actions");
    actions.append(link("Suggest an edit ↗", prompt.edit_url), link("View on GitHub ↗", prompt.url));
    box.append(summary, actions, body);
    return box;
  }));
}

const VIEWS = {
  home: () => {},
  activity: showActivity,
  reviewing: showReviewing,
  goals: showGoals,
  goal: (id) => showEntry("goal", id),
  direction: (id) => showEntry("direction", id),
  directions: () => showGoals("directions"),
  papers: () => showGoals("papers"),
  paper: (id) => showEntry("paper", id),
  submit: showSubmit,
  mine: showMine,
  review: showReview,
  moderate: showModerate,
  about: () => {},
};

async function route() {
  const [name, ...rest] = (location.hash.slice(1) || "home").split("/");
  const argument = rest.length ? rest.join("/") : undefined;
  const view = VIEWS[name] ? name : "home";
  notice("");
  // Directions and papers are lists on the Goals page, and their own pages belong under it.
  const page = { directions: "goals", papers: "goals", submit: "goals", goal: "entry", direction: "entry",
                 paper: "entry" }[view] || view;
  const area = { entry: "goals", submit: "goals", mine: "goals", review: "goals", moderate: "goals" }[page] || page;
  if (view !== "submit" && $("#submit-dialog").open) $("#submit-dialog").close();
  for (const section of document.querySelectorAll("main > section")) {
    section.hidden = section.dataset.view !== page;
  }
  for (const link of document.querySelectorAll(".arena-header-links a")) {
    const target = link.getAttribute("href").slice(1);
    if (!link.dataset.anchor && target === area) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  // A menu is marked current when it holds the current page, and every menu closes on navigation.
  for (const menu of document.querySelectorAll(".nav-menu")) {
    menu.classList.toggle("current", Boolean(menu.querySelector("a[aria-current]")));
    menu.open = false;
  }
  clearInterval(activityTimer);
  if (view === "activity") {
    activityTimer = setInterval(() => {
      if (!document.hidden) showActivity().catch((error) => notice(error.message));
    }, 60_000);
  }
  try {
    await VIEWS[view](argument);
  } catch (error) {
    notice(error.message);
  }
}

// ------------------------------------------------------------ start

// Header menus: one open at a time; they close on Escape or a click elsewhere.
const menus = [...document.querySelectorAll(".nav-menu")];
for (const menu of menus) {
  menu.addEventListener("toggle", () => {
    if (menu.open) for (const other of menus) if (other !== menu) other.open = false;
  });
}
document.addEventListener("click", (event) => {
  for (const menu of menus) if (!menu.contains(event.target)) menu.open = false;
  const anchor = event.target.closest("[data-anchor]");
  if (anchor?.dataset.writerTab) showWriterTab(anchor.dataset.writerTab);
  if (anchor) setTimeout(() => document.getElementById(anchor.dataset.anchor)?.scrollIntoView({ block: "start" }), 50);
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") for (const menu of menus) menu.open = false;
});

// The chips on the Goals page: pressing one shows only that kind, pressing it again shows all.
for (const chip of document.querySelectorAll("#goal-kinds .filter-chip")) {
  chip.addEventListener("click", () => {
    location.hash = chip.getAttribute("aria-pressed") === "true" ? "goals" : chip.dataset.hash;
  });
}

$("#goal-search").addEventListener("input", filterGoalRows);
$("#goal-search").addEventListener("submit", (event) => event.preventDefault());

// Copy buttons next to commands.
// The home page's "run a writer" box: one tab for Claude, one for a local model.
function showWriterTab(name) {
  for (const tab of document.querySelectorAll("[data-writer-tab][role=tab]")) {
    tab.setAttribute("aria-selected", String(tab.dataset.writerTab === name));
  }
  for (const panel of document.querySelectorAll("[data-writer-panel]")) panel.hidden = panel.dataset.writerPanel !== name;
}
for (const tab of document.querySelectorAll("[data-writer-tab][role=tab]")) {
  tab.addEventListener("click", () => showWriterTab(tab.dataset.writerTab));
}

for (const button of document.querySelectorAll("[data-copy]")) {
  button.addEventListener("click", async () => {
    const text = button.parentElement.querySelector("code").textContent;
    try {
      await navigator.clipboard.writeText(text);
      button.textContent = "Copied";
    } catch {
      button.textContent = "Select and copy";
    }
    setTimeout(() => { button.textContent = "Copy"; }, 2000);
  });
}

// The form asks for an arXiv ID for a paper, and a title otherwise.
function showKindFields() {
  const kind = $("#submit-form").elements.kind.value;
  for (const field of document.querySelectorAll("[data-for-kind]")) {
    const shown = field.dataset.forKind.split(" ").includes(kind);
    field.hidden = !shown;
    field.querySelector("input").disabled = !shown;
  }
  const text = $("#submit-form").elements.text;
  text.required = kind !== "paper";
  $("#text-label").textContent = kind === "paper" ? "Why this paper? (optional)" : "Proposal";
  $("[data-reference]").hidden = kind === "paper";
  $("#kind-help").textContent = $("#submit-form").querySelector("input[name=kind]:checked").closest("label").dataset.help;
}
showKindFields();
// Closing the form (the cross or Escape) goes back to the Goals page.
$("[data-close-submit]").addEventListener("click", () => $("#submit-dialog").close());
$("#submit-dialog").addEventListener("close", () => {
  if (location.hash === "#submit") location.hash = "#goals";
});
for (const radio of $("#submit-form").elements.kind) radio.addEventListener("change", showKindFields);

$("#submit-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const fields = new FormData(form);
  // The subfields and the reference travel in the text, which is what the repository keeps.
  const extra = [];
  if (fields.getAll("folder").length) extra.push(`Physlib folder: ${fields.getAll("folder").join(", ")}`);
  if (fields.get("reference")) extra.push(`Reference: ${fields.get("reference")}`);
  const text = [String(fields.get("text") || "").trim(), extra.join("\n")].filter(Boolean).join("\n\n");
  const data = { kind: fields.get("kind"), text };
  if (fields.get("title") !== null) data.title = fields.get("title");
  if (fields.get("arxiv") !== null) data.arxiv = fields.get("arxiv");
  const button = form.querySelector("button[type=submit]");
  button.disabled = true;
  try {
    await api("/api/submissions", data);
    form.reset();
    showKindFields();
    location.hash = "#mine";
    notice("Thank you. Your submission is waiting for a maintainer.");
  } catch (error) {
    // Shown in the form, which covers the page's own notice.
    const status = $("#submit-status");
    status.textContent = error.message;
    status.hidden = false;
  } finally {
    button.disabled = false;
  }
});

// The landing page's grid ripples under the pointer. Without it the still grid stays.
const ripple = $("[data-landing-ripple]");
if (ripple) {
  import("./landing-ripple.js").then(({ initLandingRipple }) => {
    ripple.hidden = false;
    initLandingRipple(ripple);
  }).catch((error) => {
    ripple.hidden = true;
    console.error("Could not show the landing page's ripple.", error);
  });
}

async function start() {
  try {
    state = await api("/api/state");
  } catch (error) {
    notice(error.message);
  }
  const user = state.user;
  // Links to the Core and the mirror, as this Arena's server knows them.
  for (const node of document.querySelectorAll("[data-link]")) {
    const href = node.dataset.link === "core" ? state.core_url : state.mirror_url;
    if (typeof href === "string" && /^https?:\/\//.test(href)) node.href = href;
  }
  $("#sign-in").hidden = Boolean(user) || !state.sign_in;
  const start = `/auth/github/start?return=${encodeURIComponent(location.hash || "#goals")}`;
  for (const a of document.querySelectorAll("#sign-in, #github-sign-in, [data-sign-in]")) a.href = start;
  $("#account").hidden = !user;
  $("#sign-out").hidden = !state.sign_in;
  $("#profile-login").textContent = user ? `@${user.login}` : "";
  for (const node of document.querySelectorAll("[data-signed-in]")) node.hidden = !user;
  for (const node of document.querySelectorAll("[data-maintainer]")) node.hidden = !user?.maintainer;
  window.addEventListener("hashchange", route);
  await route();
}

start();

// Sign in: say what the GitHub account is for before leaving for GitHub.
for (const opener of document.querySelectorAll("#sign-in, [data-sign-in]")) {
  opener.addEventListener("click", (event) => {
    event.preventDefault();
    if ($("#submit-dialog").open) $("#submit-dialog").close();
    $("#access-dialog").showModal();
  });
}
$("[data-close-access]").addEventListener("click", () => $("#access-dialog").close());

// About: mark the section the reader chose in the list beside the text.
for (const item of document.querySelectorAll(".about-layout .site-sidebar-link")) {
  item.addEventListener("click", () => {
    for (const other of document.querySelectorAll(".about-layout .site-sidebar-link")) other.removeAttribute("aria-current");
    item.setAttribute("aria-current", "location");
  });
}

// Goals: the status and folder chips narrow the list; the sort menu and its arrow reorder it.
for (const chip of document.querySelectorAll("#goal-filters [data-facet]")) {
  chip.addEventListener("click", () => {
    chip.setAttribute("aria-pressed", String(chip.getAttribute("aria-pressed") !== "true"));
    filterGoalRows();
  });
}
for (const choice of document.querySelectorAll("#ticket-sort [data-sort]")) {
  choice.addEventListener("click", () => {
    goalOrder.by = choice.dataset.sort;
    for (const other of document.querySelectorAll("#ticket-sort [data-sort]")) other.removeAttribute("aria-current");
    choice.setAttribute("aria-current", "true");
    $("#ticket-sort summary").textContent = choice.textContent;
    $("#ticket-sort").open = false;
    showGoals(goalOrder.only).catch((error) => notice(error.message));
  });
}
$("#ticket-sort-direction").addEventListener("click", (event) => {
  goalOrder.direction *= -1;
  event.currentTarget.querySelector("svg").dataset.direction = goalOrder.direction === 1 ? "down" : "up";
  showGoals(goalOrder.only).catch((error) => notice(error.message));
});
