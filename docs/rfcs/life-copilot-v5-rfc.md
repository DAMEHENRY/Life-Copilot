# Life Copilot v5 — daily recall

Implemented 2026-12-20. Previous design in [[life-copilot-v4.11-rfc]].

## Why

A diary entry may mention a familiar person by a different name from the one in a message export. A short reply may refer to an image several messages earlier. A text search alone can miss both connections. Full Diary Mode now checks for relevant history before drafting a response, including on days when no older material belongs in the final prose.

## Retrieval and evidence

1. Read the day's evidence. Use concrete details for paired Chinese and English queries. The target date is inclusive. Check dates on the original records before drawing historical conclusions.
2. Keep the primary top k results in `hits`. The local v5 profile adds `pilot.cards`. Queries containing Chinese characters also use lexical and vector candidates with source caps. Other queries reuse the original ranking. Explicit engine or source filters bypass the supplement.
3. For a single unambiguous person, look for matching terms on distinct days. Require a confirmation available by the cutoff and a matching message fingerprint. Attach nearby messages as context. A possible delayed link requires a choice following a photo question in a shared export with matching participants on the same day. The gap must exceed ten minutes and be at most three hours. This cannot establish who replied to whom.
4. For explicit image requests, rank reviewed scene tags and verify the original image hash. Free-form descriptions and OCR stay outside the scene index. OCR remains available through the existing text backend. Check the original image before citing it.
5. If the supplement fails, use the primary results. If semantic search fails, locate originals by keyword and report the limitation. Diary write permissions and evidence rules are unchanged.

## Verification and rollback

Run the synthetic tests described in [[tools/recall/00-readme]]. Check primary result equality with the supplement disabled, date and identity boundaries, false links, and privacy filtering. Deployment checks used a private replay of 12 diary questions and 16 image queries. These are regression checks on selected examples. They do not estimate recall for daily use.

The repository carries code and workflow instructions. Model files, indexes, confirmations, review manifests and host scheduling stay local. Removing the profile's optional `pilot` field preserves the 4B backend. The parent of the v5 release commit contains that backend before supplemental recall.
