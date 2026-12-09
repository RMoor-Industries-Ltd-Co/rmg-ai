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

## Operating editorial behavior

For the first ORR operating phase, Ed reasoning treats Norwegian Aqua as one controlled corpus
unit while simultaneously generating production opportunities from sufficiently understood
material.

The reasoning loop is not merely "is this asset good?" It should ask:

- what is the asset / segment?
- what does it mean editorially?
- what can it become?
- what other assets can it combine with?
- which short-form, Story, carousel, long-form, VO-bed, comparison, or retrospective roles fit?
- what music character supports the work?
- does the work need VO now, later, or not at all?
- which long-form chapter does it support?
- what evidence/gate blocks production?

The first still-first reasoning target is *A Quiet First Dinner*: classify the Sukhothai still
pool, select a coherent 6-8 image progression, propose restrained motion/transitions and an
evidence-based music brief, and return a Founder-reviewable paper candidate without requiring
voiceover.

Reasoning should continue corpus registration while production opportunities advance. It should
not recurse broadly into Day 2/Day 3 until Day 1 has reached sufficient registration and
migration-planning stability, except for targeted evidence needed by a specific active work.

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
