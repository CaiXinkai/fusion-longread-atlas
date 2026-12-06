# Coordinator-only instructions

Send reviewer_A_packet.md with reviewer_A_responses.tsv to reviewer A and reviewer_B_packet.md with reviewer_B_responses.tsv to reviewer B. Do not send this coordinator file, the frozen gold JSONL, EviGate labels, model outputs, or prior adjudication notes.

After receiving both TSV files, preserve originals and compute agreement before reconciliation. For primary status, map DIRECT to 1 and every non-DIRECT status to 0. For cancer labels, compare normalized labels only among cases both reviewers marked DIRECT. Resolve disagreements in a third documented adjudication record.

This packet contains nine independently sourced primary-evidence candidates. It is a validation stage, not the final high-noise experiment pack.
