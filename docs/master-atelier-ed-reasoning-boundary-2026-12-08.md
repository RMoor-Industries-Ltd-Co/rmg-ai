# Master Atelier — Ed reasoning boundary

**Status:** Founder-directed cross-GNUVERSE architecture, 2026-12-08.

## Decision

`rmg-ai` may provide model-backed reasoning for Master Atelier's reusable Assistant Editor
role ("Ed"), under ALLIE operational management and ALLEN executive coordination.

It is **not** the durable system of record for Ed's media classifications, selects, scores,
paper edits, revisions, brand rules, or Founder decisions. Those belong to Master Atelier /
`rmg-creator-os`.

## Management relationship

```text
Rahm — Founder / authority
  -> ALLEN — executive coordination
     -> ALLIE — operations / workload / blockers / escalation
        -> Ed — Assistant Editor / editorial execution
```

This hierarchy governs delegation and reporting. It does not transfer approval authority from
the Founder or durable production ownership from Creator OS.

## Model independence

Ed is a role, not a model identity.

A reasoning provider (Claude, GPT, or another approved model) may:

- interpret a brand evaluation profile;
- inspect supplied media-analysis evidence;
- propose timecoded selects;
- construct story alternatives / paper edits;
- map approved narration;
- explain scoring evidence;
- propose editorial/profile changes.
- classify music by genre, mood, energy, timing utility, brand fit, and scene/format fit when evidence exists;
- propose music-to-story and story-to-music matches;
- discover still-first and media-first story opportunities before voiceover exists;
- turn future voice/transcript beats into retrieval queries over the reusable visual/music corpus;

The model provider may not become the canonical owner of brand doctrine, evaluation profiles,
approval, or production state.

Changing the model must not erase or reinterpret already-recorded Creator OS evidence.

## Mathematical evaluator boundary

Creator OS supplies the versioned evaluation profile and persists the result.

The reasoning layer may compute or recommend:

```text
BrandScore = sum(weight_i * dimension_i)
```

plus format/production fit, confidence, evidence, and proposed disposition.

Hard-gate truth (privacy, rights, provenance, consent, minimum technical usability, prohibited
conditions) is explicit input/output state. A high weighted score never converts a failed or
unresolved gate into PASS.

Ed and an independent evaluator must be separately attributable. When independent judgment is
intended, the evaluator should not be anchored with Ed's final numerical score or disposition.

## Learning and calibration

Founder feedback may be analyzed for patterns and used to propose:

- weight changes;
- threshold changes;
- dimension-definition changes;
- editing-preset changes;
- new brand-specific rules.

The reasoning layer may produce a proposed diff and supporting evidence. It may not activate the
new rule/profile itself.

Brand-specific learning remains scoped. ORR observations do not become HVN, Connection Circle,
Master Rahm, The Rahm Council, or global Ed rules without governed promotion.

## Tool boundary

When Ed needs Drive, CapCut, Creator OS, or other external actions, use the governed capability
fabric / approved connectors. Do not create provider-specific private control paths merely
because a particular LLM client can reach a tool.


Epidemic Music is an approved editorial catalog source for planning where available, but the
reasoning layer must not infer rights clearance from account ownership or track availability.
Rights/subscription/channel provenance is authoritative external/domain evidence and must be
preserved by Creator OS before outward use. No Epidemic connector is implied by this document.

## Success criterion

A production can swap the reasoning model while preserving the same Creator OS assignment,
profile revision, evidence, scores, review state, and Founder calibration history.
