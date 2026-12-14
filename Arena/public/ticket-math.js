// Typesets LaTeX between dollar signs in ticket text with the bundled MathJax, and again when that text changes.
// Owns the list of selectors that may hold mathematics. It must not change the text it reads.
const mathText = [
  ".goal-title", ".goal-summary", ".ticket-heading h1", ".prompt-body > p",
  ".roadmap-prose", ".direction-text", ".revision-fields dd", ".result-summary",
].join(", ");

let engine;

function loadMathJax() {
  window.MathJax = {
    startup: { typeset: false },
    loader: { load: ["ui/safe", "a11y/assistive-mml", "[tex]/boldsymbol", "[tex]/braket"] },
    tex: {
      inlineMath: [["$", "$"], ["\\(", "\\)"]],
      displayMath: [["$$", "$$"], ["\\[", "\\]"]],
      processEscapes: true,
      packages: { "[-]": ["autoload", "require", "newcommand"], "[+]": ["boldsymbol", "braket"] },
    },
    options: {
      enableMenu: false,
      // The combined build takes its accessibility defaults from the menu settings.
      menuOptions: { settings: { enrich: false, speech: false, braille: false, assistiveMml: true, inTabOrder: false } },
      safeOptions: { allow: { URLs: "none", classes: "none", cssIDs: "none", styles: "none" } },
    },
    svg: { fontCache: "local" },
  };
  return new Promise((resolve, reject) => {
    const script = document.createElement("script");
    script.src = new URL("./vendor/mathjax/tex-mml-svg-mathjax-tex.js", import.meta.url);
    script.onload = () => {
      const mathJax = window.MathJax;
      mathJax.startup.promise.then(() => resolve(mathJax), reject);
    };
    script.onerror = () => reject(new Error("MathJax could not load."));
    document.head.append(script);
  });
}

function mathElements(node) {
  if (node.nodeType !== Node.ELEMENT_NODE) return [];
  const elements = [...node.querySelectorAll(mathText)];
  if (node.matches(mathText)) elements.unshift(node);
  return elements;
}

function containsTeX(element) {
  return /\$|\\(?:\(|\[|begin\{)/.test(element.textContent);
}

export function observeTicketMath(...roots) {
  const added = new Set();
  const removed = new Set();
  let rendering = false;

  async function typeset() {
    rendering = true;
    try {
      const mathJax = await (engine ??= loadMathJax());
      while (added.size || removed.size) {
        const discarded = [...removed].filter(node => !node.isConnected);
        const elements = [...added].filter(node => node.isConnected);
        removed.clear();
        added.clear();
        if (discarded.length) mathJax.typesetClear(discarded);
        if (elements.length) await mathJax.typesetPromise(elements);
      }
    } catch (error) {
      console.error("Could not typeset ticket equations.", error);
      added.clear();
      removed.clear();
    } finally {
      rendering = false;
    }
  }

  const observer = new MutationObserver(records => {
    for (const record of records) {
      for (const node of record.addedNodes) {
        for (const element of mathElements(node)) {
          if (containsTeX(element)) added.add(element);
        }
      }
      if (!engine) continue;
      for (const node of record.removedNodes) {
        if (mathElements(node).length || node.nodeName === "MJX-CONTAINER") removed.add(node);
      }
    }
    if (!rendering && (added.size || removed.size)) typeset();
  });
  for (const root of roots) observer.observe(root, { childList: true, subtree: true });
}
