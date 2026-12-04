# P3-F2.3b.2b.2 — Dependency-aware continuing guidance

Baseline main 116b3c8b0d1dcfc489e645b4cc8550a474024754; PR #194 merged with [Phase 0](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46986841199) and [Phase 1](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46986841321) passed. US-046, US-047, US-054, US-055, US-057, US-098, US-099.

## Scope and behavior

Revalidate inherited root prerequisites for continuing canonical step instructions and instruction-bearing review, including Task/variant bindings. For a blocked active run render a status explanation instead of the next instruction, repetition, review or skip/clarify guidance. Do not pause, cancel or rewrite run/step state automatically. Existing adjacent authenticated reports, obstacle evidence and user confirmations remain admissible under their original owner contracts; if a report would normally repeat an instruction or advance to the next step, record the evidence and withhold that instruction. A report-only confirmation challenge is not a new instruction grant. Existing source/adjacency checks remain authoritative, including loss of conversational binding after unrelated turns or source withdrawal; typed report/correction paths remain available.

Both generated response and delivered text are separate from accepted Procedure instruction evidence. Acquire current Goal dependency fences before generating instructions and again at delivery. If a previously generated GUIDE/REVIEW is delivered after a prerequisite becomes unfinished, preserve actual Conversation delivery, but leave the guidance binding unbound and do not append instruction progress. Existing response-lineage invalidation may separately reject delivery. Replayed callbacks do not revive the binding. Typed acknowledgment also checks current prerequisites; a denial rolls back the receipt and step event. This cannot retract text already played or authorize work; a fresh guide is the normal recovery route.

## Transaction

Conversation generation already owns selected persona, conversation and shared Task graph/run fences; acquire relationship graph and sorted union of bound Goal ancestries/prerequisite rows before other Goal locks. Evaluate readiness only before rendering new instruction, after factual owner writes, under late Memory fence. Confirmed resumption retains its existing shared union and late owner check. Delivery callback pre-fences Task graph, run and applicable Goal union before response-lineage Memory locks. Bind-only/report/status delivery keeps existing semantics. Typed instruction admission uses the same lock order; guided admission reuses the fenced context and final check, with savepoint rollback for a late dependency denial. No model/tool call or new schema.

## Validation and limits

Tests cover continuing instruction/review, Task-child and variant-only inheritance, report/confirmation and obstacle preservation, reopening between generation and delivery, already-instructed repeat, unbound delivery, typed acknowledgment denial and recovery after explicit relationship retirement. Prior unbound procedure behavior is unchanged by design. Local PostgreSQL unavailable; fresh CI required. Operation claim/dispatch and ALIGN integration remain separate. This does not prevent already-sent output or automatically cancel external work. No formal phase/gate promotion.
