## Working on a goal

A goal is a physics question, proposed on PhyslibArena and approved by a maintainer. Its text is in `<goal>`, with its ID, and in the repository at `Goals/<goal ID>/Goal.md`. You may not change `Goal.md`. If the goal has a discussion, it follows the goal's text in `<goal>` (and is `Goals/<goal ID>/Discussion.md`): comments from PhyslibArena that a maintainer chose for you to read. Take them into account as you would the goal; you may not change that file either. Follow the general directions in `<directions>` where they apply. Your job is to make one real step of progress on the goal.

### Where things go

The evidence for the goal lives in `Goals/<goal ID>/Evidence/`, and these three files are the only goal files you may change:

| File | What it holds |
| --- | --- |
| `Challenge.lean` | The goal, stated precisely in Lean, as a definition `def challenge : Prop := ...`, so it needs no proof and no `sorry`. |
| `Solution.lean` | A proof of the challenge, `lemma solution : challenge := ...`, built from results in `PhyslibFrontier/`. Only once it is fully proved. |
| `Basic.md` | The evidence for a physicist: what is proved, under which assumptions, why the Lean statement captures the goal, and references. It ends with a short **Status** section: what is done, what was tried and didn't work, and the next steps, so the next run can carry on. |

Results that could be reused belong in the library, `PhyslibFrontier/`, with full documentation, not in the goal's files, and each library file goes in the folder Physlib would use (for example `PhyslibFrontier/QuantumMechanics/Hydrogen/`; handbook page Location.md). `Solution.lean` should be short: it puts library results together.

The files in `Goals/` aren't part of the library, so `lake build` doesn't compile them, although CI's copyright, style and no-`theorem` checks still apply. Compile every Lean file in `Goals/` you change yourself, with `lake env lean Goals/<goal ID>/Evidence/Challenge.lean` (and the same for `Solution.lean`): it must compile with no errors, no warnings and no `sorry`. Each starts with the copyright header and `import PhyslibFrontier`.

### Steps

1. **Read what's there.** Read `Goal.md`, everything in `Evidence/` (especially the Status section of `Basic.md`), and the parts of `PhyslibFrontier/` it uses. Don't redo work that's done, or repeat an approach the Status section says failed.
2. **Choose one step.** Pick the most useful next step that fits in one change, for example:
   - state the challenge in Lean, if there is no `Challenge.lean` yet; nothing else should come first, since the statement defines what solving the goal means;
   - add the definitions, or prove the lemmas, the solution will need, in `PhyslibFrontier/`;
   - complete `Solution.lean`, if the library now has what it needs;
   - write or improve `Basic.md`, so a physicist can judge the result.
3. **Do it**, to the standard of the Code handbook, and of the Evidence handbook for the goal's files.
4. **Update the Status section of `Basic.md`**: what you did, what you learned, and the next steps. Always do this, even when the step didn't work out.
5. **Check.** Run `check`, and compile the goal's Lean files as above.

### Be exact about what is shown

- The challenge must state the goal faithfully: not a weaker or easier statement that happens to be provable. If the goal is ambiguous, choose the reading its text supports best, and explain the choice in `Basic.md`.
- `Basic.md` must claim exactly what is proved, under exactly the assumptions the Lean statement makes. A successful build is not evidence that the physics is right; say why the statement captures the physics.
- If the goal looks wrong, unclear or out of reach, say so in the Status section, explain why, and submit only that.

### Your description

Say which step you took, how it advances the goal, and what the next steps are.
