// PhyslibArena: goals, directions and papers from the repository, a form to
// submit a question, a direction or a paper, and the maintainers' holding area.
// User text is only ever set with textContent, never as HTML.

import { observeTicketMath } from "./ticket-math.js";

const $ = (selector) => document.querySelector(selector);

// LaTeX between dollar signs in ticket text is typeset, as on physlib-arena.com.
observeTicketMath(document.querySelector("main"));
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
  return node;
}

function emptyNode(text) {
  return element("li", text, "item empty muted");
}

// The repository files start with "# Title" and end with a credit line
// after "---". Split them into the description and the credit, with the
// credit's Markdown links reduced to their text.
function parts(text) {
  const withoutTitle = text.replace(/^# .*\n+/, "");
  const cut = withoutTitle.lastIndexOf("\n---\n");
  if (cut < 0) return { body: withoutTitle.trim(), credit: "" };
  const credit = withoutTitle.slice(cut + 5).trim().replace(/\[([^\]]*)\]\([^)]*\)/g, "$1");
  return { body: withoutTitle.slice(0, cut).trim(), credit };
}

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
const KIND_TAG = { question: "goals", direction: "directions", paper: "papers" };
const EMPTY = {
  question: "No goals yet. Submit a question to suggest one.",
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
  // The title opens the entry in place: all of its text, and a way on to the rest.
  const details = node.querySelector(".goal-details");
  const comments = node.querySelector(".direction-list");
  const compose = node.querySelector(".direction-compose");
  const count = element("span", "");
  const showCount = (n) => { count.textContent = `${n} comment${n === 1 ? "" : "s"}`; };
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
    const actions = element("div", undefined, "comment-actions");
    if (state.user && (state.user.login === comment.author || state.user.maintainer)) {
      const remove = element("button", "Delete", "text-button direction-delete");
      remove.setAttribute("aria-label", "Delete comment");
      remove.type = "button";
      remove.addEventListener("click", async () => {
        try {
          await api("/api/comments/delete", { id: comment.id });
          row.remove();
          showCount(comments.childElementCount);
        } catch (error) {
          notice(error.message);
        }
      });
      actions.append(remove);
    }
    // A maintainer can send a goal's comment to the agents: a change on the Core adds it to the goal's discussion.
    const sent = (url) => {
      const mark = link("Sent to agents ↗", url);
      mark.className = "comment-sent";
      mark.target = "_blank";
      mark.rel = "noopener";
      return mark;
    };
    if (comment.sent) {
      actions.prepend(sent(comment.sent));
    } else if (state.user && state.user.maintainer && item.startsWith("goal/")) {
      const send = element("button", "Send to agents", "text-button comment-send");
      send.type = "button";
      send.title = "Add this comment to the goal's discussion, which the writers and reviewers read";
      send.addEventListener("click", async () => {
        send.disabled = true;
        try {
          const data = await api("/api/comments/send", { id: comment.id });
          send.replaceWith(sent(data.comment.sent));
        } catch (error) {
          send.disabled = false;
          notice(error.message);
        }
      });
      actions.prepend(send);
    }
    body.append(byline, element("p", comment.text, "direction-text"));
    if (actions.childElementCount) body.append(actions);
    row.prepend(body);
    return row;
  };
  const loadComments = async () => {
    const data = await api(`/api/comments?item=${encodeURIComponent(item)}`);
    comments.replaceChildren(...data.comments.map(commentNode));
    showCount(data.comments.length);
  };
  compose.elements.text.disabled = !state.user;
  compose.querySelector("[type=submit]").hidden = !state.user;
  node.querySelector(".sign-in-note").hidden = Boolean(state.user);
  node.querySelector("[data-sign-in-inline]").addEventListener("click", (event) => {
    event.preventDefault();
    $("#access-dialog").showModal();
  });
  compose.addEventListener("submit", async (event) => {
    event.preventDefault();
    try {
      const { comment } = await api("/api/comments", { item, text: compose.elements.text.value });
      comments.append(commentNode(comment));
      showCount(comments.childElementCount);
      compose.reset();
    } catch (error) {
      notice(error.message);
    }
  });
  const toggle = element("button", title, "goal-title");
  toggle.type = "button";
  toggle.setAttribute("aria-expanded", "false");
  toggle.addEventListener("click", () => {
    const open = node.classList.toggle("goal-open");
    toggle.setAttribute("aria-expanded", String(open));
    details.hidden = !open;
    if (open) loadComments().catch((error) => notice(error.message));
  });
  // Who proposed it and when sit beside the title, so the chips below keep to one line.
  node.querySelector("h3").append(toggle, ...activity.map((fact) => element("span", fact, "goal-byline")));
  const onward = node.querySelector(".discussion-heading a");
  if (more && (href || more.href)) {
    onward.textContent = `${more.label} →`;
    onward.href = href || more.href;
    onward.hidden = false;
  }
  const text = node.querySelector(".goal-summary");
  text.textContent = summary || "";
  text.hidden = !summary;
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
               more: { heading: "Evidence", label: "View Prompt and Evidence",
                       text: evidence.length ? `Evidence so far: ${evidence.join(", ")}` : "No evidence yet" } };
    }),
    direction: directions.directions.map((direction) => {
      const { body, credit } = parts(direction.text);
      const chosen = facets(body);
      return { item: `direction/${direction.id}`, title: direction.title, summary: chosen.summary, reference: chosen.reference, credit, tags: chosen.tags,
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
      more: { heading: "Results", label: "View Paper and Results",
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

async function showGoal(id) {
  const [goal, votes] = await Promise.all([api(`/api/goals/${encodeURIComponent(id)}`), api("/api/votes")]);
  const { body, credit } = parts(goal.text);
  const { summary, reference } = facets(body);
  $("#goal-title").textContent = goal.title;
  $("#goal-credit").textContent = credit;
  // A new element each time, so its LaTeX is typeset when it goes into the page.
  const text = element("p", summary);
  text.id = "goal-text";
  $("#goal-text").replaceWith(text);
  const source = $("#goal-reference");
  source.hidden = !reference;
  if (reference) source.replaceChildren(link(`${reference} ↗`, reference));
  $("#goal-source").href = goal.url;
  // Where the writers have got to, from the goal's evidence files: its statement in Lean, then its proof.
  const reached = [true, goal.evidence["Challenge.lean"], goal.evidence["Solution.lean"]];
  const last = reached.lastIndexOf(true);
  $("#goal-stages").replaceChildren(...["approved", "stated in Lean", "proved"].map((label, index) => {
    const stage = element("li", label);
    if (index === last) stage.setAttribute("aria-current", "step");
    else if (reached[index]) stage.className = "stage-passed";
    return stage;
  }));
  // The writers' account for physicists, with its status and next steps, once there is one.
  const account = $("#goal-evidence-link");
  account.hidden = !goal.evidence["Basic.md"];
  if (goal.evidence["Basic.md"]) {
    account.replaceChildren(link("Evidence and status for physicists ↗", `${goal.url}/Evidence/Basic.md`));
  }
  // The discussion is the one an open ticket shows on Goals, with its own heading here.
  const row = goalRow({ kind: "goals", item: `goal/${goal.id}`, title: goal.title, tags: [] }, votes);
  row.querySelector(".goal-title").click();
  const details = row.querySelector(".goal-details");
  const heading = element("h2", "Discussion");
  details.querySelector(".discussion-heading").replaceChildren(heading);
  $("#goal-discussion").replaceChildren(details);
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

async function showPaper(id) {
  const paper = await api(`/api/papers/${encodeURIComponent(id)}`);
  $("#paper-title").textContent = paper.title;
  $("#paper-meta").textContent = paperByline(paper);
  $("#paper-abs").href = paper.abs_url;
  $("#paper-pdf").href = paper.pdf_url;
  $("#paper-source").href = paper.url;
  $("#paper-abstract").textContent = paper.abstract || "";
  $("#paper-abstract-box").hidden = !paper.abstract;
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
    const approve = element("button", { question: "Approve as a goal", direction: "Approve as a direction",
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

const VIEWS = {
  home: () => {},
  activity: showActivity,
  goals: showGoals,
  goal: showGoal,
  directions: () => showGoals("directions"),
  papers: () => showGoals("papers"),
  paper: showPaper,
  submit: showSubmit,
  mine: showMine,
  review: showReview,
  about: () => {},
};

async function route() {
  const [name, argument] = (location.hash.slice(1) || "home").split("/");
  const view = VIEWS[name] ? name : "home";
  notice("");
  // Directions and papers are lists on the Goals page, and their own pages belong under it.
  const page = { directions: "goals", papers: "goals", submit: "goals" }[view] || view;
  const area = { goal: "goals", paper: "goals", submit: "goals", mine: "goals", review: "goals" }[page] || page;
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

// On a ticket's page, "On this page" scrolls to a section; the address stays the ticket's.
document.addEventListener("click", (event) => {
  const jump = event.target.closest("[data-ticket-section]");
  if (!jump) return;
  event.preventDefault();
  document.getElementById(jump.dataset.ticketSection)?.scrollIntoView({ behavior: "smooth", block: "start" });
});
