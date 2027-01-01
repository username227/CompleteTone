# CompleteTone — Part I: Engine development roadmap

**Date:** December 24, 2026; revised December 29, 2026  
**Status:** Planning roadmap with approved checkpoints 0.3–0.10 API, toolchain, dependency-shortlist, module architecture, public-contract, common track/metadata/identity, portable playback-group and benchmark/qualification decisions; targeted 0.11.1–0.11.9 feasibility work completed on the feasibility branch (SDL3 intended output backend, consolidated adoption pending); further high-risk qualification pending; not blanket authorization to implement.  
**Scope:** Engine only. Parts II (Linux application) and III (Android application) remain pending separate review.

Read alongside `Music_Player_Project_Specification.md` and `TonePoem_API_Design_and_Validation.md` (original filename; pre-rename API supplement). This document supersedes the provisional engine checkpoint schedule where they differ, not the underlying requirements. Repository: `username227/CompleteTone`; engine license: MIT. C++20 and initial toolchain policy are selected at 0.4; public API conventions are agreed at 0.7, the common track/metadata/identity model at 0.8, the portable playback-group convention at 0.9, and qualification methodology/refined architecture policies at 0.10. Production backend dependencies and concrete module API signatures/implementations remain undecided.

## Agreed revisions

- [Checkpoint 0.4](checkpoints/0.4-language-and-toolchain-evaluation.md) records the approved C++20 toolchain, version targets, build/dependency and runtime distribution policies, testing strategy, ownership/concurrency and real-time audio safety requirements, and Phase 1 implementation handoff. Minimum toolchains and platform targets remain subject to actual dependency/feasibility qualification. Backend selection is still pending; 0.5 establishes candidate viability, 0.11 qualifies and selects the metadata, database, decoder and output backends, and 0.12 determines additional tagging scope. The schedule and quality gates are unchanged.
- [Checkpoint 0.5](checkpoints/0.5-dependency-evaluation.md) records the candidate preferences, exclusions, platform and licensing constraints, standalone qualification strategy, and source-first engine distribution policy. Official precompiled engine binaries are not required; detailed build and independent integration instructions are required. Critical small functional libraries may be controlled pinned source builds with version-specific patches maintained in CompleteTone (TagLib preferred, not approved yet); FFmpeg should support qualified system and pinned builds, SQLite preferably pinned amalgamation. Use system runtimes and assess other dependencies individually; no silent unqualified substitution.
- [Checkpoint 0.6](checkpoints/0.6-module-architecture.md) records the twelve public modules in five tiers, their dependency boundaries, neutral Foundation, shared private database/track-data/backend components, direct inter-module public APIs and event subscriptions, individual/selected-combined/full engine consumption, common track/identity and artwork-reference architecture, optional multiple album memberships and weighted/dynamic shuffle. It supersedes earlier tentative module inventories and mandatory artwork-caching assumptions; exact contracts and implementations remain for subsequent checkpoints.
- [Checkpoint 0.7](checkpoints/0.7-public-api-conventions-and-versioning.md) records agreed public API conventions, optional capability discovery/disablement, caller-supplied collection adapters, live/fixed dynamic shuffle, ownership, safe concurrent editing and incremental scanning/reconciliation, asynchronous work and event dispatch, errors/defaults, semantic versioning, user-data protection, component consumption and documentation. It clarifies that fixed shuffle membership does not freeze metadata, absent optional weights use equal weighting when none are valid, and ordinary empty vs nonexistent metadata are equivalent (KEEP preserves, REMOVE/empty SET remove). One engine repository with selective CMake builds; no separate module repositories. Exact public types, signatures, implementation and qualification remain for the assigned checkpoints.

- [Checkpoint 0.8](checkpoints/0.8-track-metadata-identity-model.md) records the common neutral track representation, interpreted (not enforced storage-typed) custom metadata, native and configurable separator-based multi-values, portable embedded multiple-album contexts (provisional ALBUM_2_NAME and related fields), effective inheritance and configurable album equality, stable library identities and relocatable roots, unavailable-entry retention and conservative explicit reassociation/merging with durable ID redirects, reference-only artwork, forced rereads and repetition restrictions by selection unit. It supersedes the earlier Library-only/nonportable album-membership policy and separate recording-equivalence mechanisms; album associations are derived from current file metadata, not independently persistent identities. Exact encoding/format feasibility, backend choices and detailed contracts remain with assigned checkpoints.

- [Checkpoint 0.9](checkpoints/0.9-portable-playback-group-metadata.md) records the portable, single literal PLAYBACK_GROUP and optional numerical PLAYBACK_GROUP_ORDER convention; complete-coverage explicit ordering, primary disc/track fallback and independent mode ordering; current available members, no completeness inference; collection boundaries separate from whole-group Any/All (Any default) qualification; and finite random samples specified by selection unit without group truncation. Physical folder shuffle, arbitrary metadata grouping, multiple album contexts, independent collection/provider access, live/fixed semantics and Queue ownership remain intact. No additional module or recording-equivalence entity. Actual tag-format mapping, weighting formulas and precise API/algorithm contracts remain for the assigned checkpoints.

- [Checkpoint 0.10](checkpoints/0.10-benchmark-methodology-and-qualification.md) records representative benchmark conditions and workloads, strict audio/metadata integrity, evidence-based performance targets (not arbitrary Phase 0 limits), read-priority and proportionate testing, controlled large-QNAP-write exception, persistent bounded scan progress/resumption, optional best-effort native change monitoring with owner approval before timer-based mechanisms, same-path/name restoration even with changed metadata, explicit strict/best-effort shuffle results, multi-source playback recovery, resource stability/concurrency and staged qualification. These final decisions supersede the prior all-tags matching requirement after unavailability, any strict-only shuffle-result interpretation, all-disposable benchmark wording for specifically authorized ordinary large write tests, and pre-baseline numeric target requirement. Earlier checkpoint records are historical decisions where superseded; no new public module, mandatory platform dependency or numbered checkpoint.

- [Checkpoint 0.3](checkpoints/0.3-established-api-design-review.md) establishes binding public API design principles and independent engineering and API qualification gates. The underlying music engine, particularly reliable and faithful audio playback, remains the primary objective; API design must not displace engineering work or weaken performance, reliability or integrity. The development sequence is unchanged.

- Separate essential metadata foundations from advanced tagging. Develop the core music engine first; advanced editing follows playback and persistence in Phase 8A. Mp3tag functional parity is aspirational, not a release requirement. Safety, API usability and competitive metadata reading speed take priority over feature completeness; writing must be practically acceptable but competitive writing speed is secondary.
- Portable embedded playback-group metadata is a central objective, not merely a folder-shuffle enhancement. Generic ordered groups use one single literal PLAYBACK_GROUP value (exact matching, no separator splitting, one explicit membership per track) and optional PLAYBACK_GROUP_ORDER. Distinguish recorded performances by user-defined values, independent of album/folder. Order explicitly only if all available in-scope members have valid values (zero, duplicate and nonconsecutive keys permitted; secondary sort resolves ties); otherwise use configurable order, default numerical primary disc then track. Folder shuffle retains its separate album/disc/track default; album shuffle uses effective release context. Missing/ambiguous group values produce singletons; unavailable members are excluded, no completeness inference or historical-count rule. Publish the convention independently of the engine; qualify native format mapping and preservation.
- Support optional multi-album logical memberships of a single physical file, preferably using portable embedded context fields and associated artwork wherever qualified formats permit, without overwriting conventional primary tags. Album contexts derive from current file metadata; no separately persistent membership IDs or compulsory ID tags. Use context-specific release values without inheriting unspecified primary release fields, normally inherit track-descriptive values (e.g. genre), and group by complete equality of all user-selected parameters (album name mandatory, complete order-independent sets for multi-values). Preserve raw arbitrary metadata and support native plus configurable separator interpretation; custom field definitions guide interpretation, not enforce storage types. Test actual round-trip interoperability and document third-party limitations.
- Store artwork references only in the catalog; retrieve embedded and same-folder image sources on demand. Optional thumbnail caching and internet artwork searches belong to consumer applications, not a mandatory engine cache/service.
- Shuffle supports configurable weighting (including ratings or supplied weights), configurable minimum-repetition separation (mandatory when selected as strict) by the unit selected (track, album, recorded composition, folder or other group), without managed recording-equivalence identity, finite generated sequences for Queue and continuous dynamic direct playback from Shuffle without Queue. Playback preselects/prepares the next track before the current one ends; actual playback history is distinct from advance selection. Continuous sessions offer live or fixed collection membership, with current metadata/weights, source locations and availability in both; live additions become eligible without resetting history. Our applications expose both modes. A finite sequence delivered to Queue is not regenerated by metadata/library changes. An already selected group is not reconstructed mid-playback by ordinary metadata changes, while current sources/availability and future selections remain current. Track shuffle selects each eligible track once per normal cycle irrespective of album memberships; album shuffle plays that track in each eligible album context and applies repetition rules to albums, not their component tracks. Support simple caller collections and adapters without a mandatory Library; documented sensible defaults for missing metadata, including equal weights if no valid weights are available, without silently relaxing constraints. Permit conforming/partial results and developer-authorized best-effort results with explicit unmet-constraint and actual-violation reporting; no universal strict-refusal default for every constraint (Phase 5 designs defaults/controls); hard eligibility, group integrity and mandatory constraints remain enforced. Form groups within the explicitly supplied collection scope (never implicitly pull tracks from outside it); group predicates qualify whole available groups via Any member matches (default) or All members match, evaluating the complete compound predicate per member rather than excising individual movements/tracks. No average-based filter requirement. Support finite random samples from larger candidate collections, with requested counts in selected units (e.g. 20 albums or playback groups, not exactly 20 component tracks); do not truncate groups to fit a length. Exact group weighting (highest member rating favored but not finalized) and bound/constraint handling remain Phase 5 details.
- No arbitrary engine-level queue count or size limit. Applications may impose their own policies; our applications should have no arbitrary limit by default. Resource limits and failures must be handled gracefully.
- Library management and playback coexist: suspend, release conflicting access, edit and resume from the saved position for coordinated tag writing of the currently played file; do not unnecessarily pause for unrelated files. Use incremental (default), targeted and full scans; commit in bounded durable batches with progress, allow querying committed records even during initial indexing, and resume interrupted scans incrementally (re-enumerate if needed, not needless parsing of completed unchanged files). Prefer optional event-driven native detection of external file/storage changes through portable Library contracts and isolated platform-specific engine integrations; automatic monitoring best effort, manual reconciliation authoritative for detectable changes, forced file/folder/library metadata reread irrespective of timestamps/sizes. Reconcile only affected work where practical, protect revisions and never infer deletion from incomplete scan or inaccessible source. Obtain owner approval before implementing proposed timer-based mechanisms, especially polling/reconciliation/retry timers; no universal polling fallback. Ordinary external retagging preserves identity at the same location and filename, including after unavailability. User data, media and non-reconstructible associations must be protected even during early API/schema development.
- Retain last-known metadata/references and user state for unavailable tracks; restore/update automatically at the same source/location and filename even with different tags after unavailability (0.10 supersedes the earlier all-tags equality rule). Accept that a replacement at precisely the same path may inherit that record; no compulsory fingerprint mechanism. Never speculatively reassociate a changed filename or location, even when tags match; known explicit moves and explicitly relocated persistent storage roots preserve identity. Provide explicit reassociation/merge into a chosen survivor, using the replacement file's actual metadata, preserving compatible user state and occurrences, and durable flattened retired-ID redirects across independent consumers; no automatic file deduplication or managed recording equivalence.
- Preserve playback fidelity and continuity across all genres and sources; exact sample equivalence when possible, narrow justified reference tolerances otherwise, independently validate decoder, PCM path, delivery timing/underruns and actual output where measurable. Distinguish rip/source/codec/device limitations from engine defects. Seek accuracy separate from location-dependent latency. On an unavailable item, support skip-and-continue with reported failure, preserve queue entries and track each source's availability independently; avoid redundant attempts for confirmed unavailable sources, allow restored sources to become eligible, avoid indefinite retries and false listening history. Exact recovery defaults/options remain in Phase 7; timer-based mechanisms require owner approval.
- Keep the core platform-independent. Linux and Android audio/storage integrations must remain outside the portable algorithm/foundation dependency boundary. Prefer one shared portable output integration using the selected library rather than separate native implementations; platform-specific reference tests and justified optional capabilities may be included. No mandatory PipeWire, PulseAudio, ALSA or Android-specific dependency in the portable foundation and unrelated modules.

- Tagging development follows three ordered steps: document Mp3tag without selecting features; test and select an established tagging backend; only then compare its capabilities with Mp3tag and approve additional features. Do not implement a custom low-level tagging engine. CompleteTone provides an independent public metadata API above the selected backend.

## Schedule overview

| Phase | Objective |
|---|---|
| 0 | Research, specification and architecture |
| 1 | Infrastructure and common foundations |
| 2 | Core metadata engine |
| 3 | Library and indexing |
| 4 | Search, filtering, sorting and grouping |
| 5 | Advanced shuffle and portable playback groups |
| 6 | Unlimited independent queues and playlists |
| 7 | Platform-independent playback |
| 8 | History, statistics and persistent state |
| 8A | Advanced metadata editing |
| 9 | Complete engine qualification |

## Phase 0 — Research, specification and architecture

| Checkpoint | Objective |
|---|---|
| 0.1 | Complete Musicolet functional and behavior inventory |
| 0.2 | Complete Mp3tag documentation review and functional inventory only; defer feature classification and backend selection |
| 0.3 | Study established library APIs and developer integration practices |
| 0.4 | Evaluate programming languages and toolchains, including viable tagging backends |
| 0.5 | Evaluate established tagging backend candidates, database and portable audio dependencies, licensing and platform compatibility |
| 0.6 | Define twelve public module boundaries, shared internal components, common data/audio/identity and API relationships, and optional dependency/combined-library architecture |
| 0.7 | Establish public API conventions, capability discovery/optional disablement, consumer-supplied collections and providers, ownership/notifications, sync/async/result contracts, live/fixed shuffle and concurrent edit/scan requirements, compatibility/versioning and independent user-data protection |
| 0.8 | Define common track/source/occurrence/reference model, arbitrary raw metadata and optional text/numeric/date interpretation, native/separator multi-values, portable embedded multi-album context and inheritance, configurable complete album equality, stable IDs/relocatable roots, missing/reassociation/merge redirects, forced metadata rereads and selection-unit repetition policy |
| 0.9 | Define portable PLAYBACK_GROUP and optional PLAYBACK_GROUP_ORDER, literal single membership, explicit/fallback ordering across folders/discs/albums, available members/no completeness inference, bounded collection scope and whole-group Any/All, finite random samples by selection unit; no recording-equivalence entity |
| 0.10 | Establish reproducible benchmark methodology and mandatory correctness/integrity/fidelity/reliability criteria; evidence-based performance targets after baselines, proportionate testing, durable scan progress, optional event-driven monitoring, same-path identity update, strict/best-effort shuffle results and multi-source recovery |
| 0.11 | Prototype high-risk requirements: Android compilation, storage access, safe tagging, gapless playback and native signal-path feasibility, audio recovery and independent module consumption; test and select established metadata, database, decoding and portable output backends based on results |
| 0.12 | Compare selected tagging backend against Mp3tag inventory, classify additional features and intentional omissions, and obtain consolidated architecture and scope approval |

**Completion criteria:** Agreed technical stack, module boundaries, public API principles and validated high-risk feasibility; unresolved fundamental risks explicitly addressed.

**0.10 acceptance (methodology, not performance claims):** Establish reproducible fixtures, baseline procedures, measurement units, environments, appropriate repetitions, reporting conventions and exact correctness/integrity requirements. Establish justified numerical performance goals/tolerances from measured baselines or technical evidence before evaluating the corresponding formal qualification, not invent thresholds during Phase 0. In addition to the existing metadata benchmarks, define independent tests for decoded PCM/reference comparison and signal integrity; native sample rate, bit depth and channel handling and unavoidable output adaptation; exact gapless boundaries (including encoder delay/padding where applicable), discontinuities, missing/duplicated frames and timing; ReplayGain and clipping policy; seek accuracy, state transitions and failure recovery; startup/transition latency, underruns, sustained CPU/memory/I/O and NAS buffering. Distinguish strict unprocessed/bit-perfect paths from intentionally sample-altering options, decoded PCM correctness from hardware-output capabilities, and deterministic test-backend measurements from real-device measurements. Include 0.6 qualification cases: independent/combined dependency boundaries, metadata/artwork reference storage cost, conservative missing-file reassociation and false positives, multi-album context and preservation, weighted-selection correctness/statistics and repetition constraints for dynamic versus finite sequences, prefetch and actual-playback reporting. Include 0.7 acceptance cases: representative direct and adapted collection consumption, live/fixed membership and fresh metadata/source updates, missing-weight defaults, incremental scan/reconciliation and conflict scenarios, safe current-file edit coordination, missing/empty metadata semantics, cancellation, preservation of user data and concurrency/dispatch lifecycle. Include 0.8 acceptance cases: preserved arbitrary/inconsistent tag values and per-field interpretation, native/separator multi-values, embedded secondary album context/cover references and actual third-party round-trips, derived context updates and complete set equality, unavailable/same-source-location-and-filename restoration/update including changed tags (0.10 supersedes all-tags equality), explicit changed-name/location reassociation/relocatable roots, durable ID merges/redirects across inactive consumers, forced rereads with unchanged attributes, track vs album selection-unit repetition, and efficient occurrence/metadata/art references. Include 0.9 acceptance cases: portable playback-group metadata/native mapping, literal identifier and singleton/conflicting values, full-group explicit/fallback order (zero, ties, gaps, multiple album contexts), separate per-mode ordering, availability without completeness inference, bounded scope and whole-group Any/All compound qualification, finite random sample counts by selection unit, live/fixed updates and finite handoff without truncation/reconstruction; deterministic correctness, statistical results and representative independent-consumer workloads. Include final 0.10 cases: comparable access-method-specific read/write performance (read priority; black-box Mp3tag), synthetic record vs physical-file workloads, bounded durable scan batch interruption/restart and querying committed progress, optional monitored/simulated events vs manual incremental/forced reconciliation, no timer implementation without owner approval; explicit strict/best-effort shuffle diagnostics and applicable statistical analysis (recurring independent/constrained vs no-replacement ordering); independent reference PCM vs real output/timing/underruns and gapless source-vs-engine integrity, accuracy vs seek latency, multi-source skip/recovery and resource/concurrency/lifecycle stability. Define targeted methodology proportionate to the implementation stage and owner discretion. Specify original/generated or authorized fixture provenance, test settings, devices, versions, storage/access/cache conditions, actual metrics and limitations; no invented results or hard numerical targets without evidence. Listening supplements objective reproducible signal analysis. Preserve original audio and unrelated metadata; destructive/failure-injection tests use disposable copies, ordinary specifically authorized large QNAP writing only under the controlled backup/integrity policy below.

**0.11 acceptance (feasibility, not production implementation):** Use small, reproducible prototypes and the 0.10 methodology to demonstrate supported decoding and native-format signal-path feasibility, gapless sequencing, representative seek/transition and error/recovery behavior, and headless independent module consumption. Exercise representative formats, mixed sample rates/channel configurations, local storage and network/NAS conditions as relevant; compile for intended platforms and validate actual reference audio output where practical. Identify decoder delay/padding, device-format negotiation, buffering, platform adaptation and external DSP coexistence restrictions; do not claim bit-perfect output on unsupported hardware or with sample-altering processing active. Report observed output, failures, resource and latency measurements, test environment, untested conditions and risks. Fundamental playback or integrity risks require a documented resolution or explicitly approved scope change before architecture approval; a clean example API or successful build alone does not establish feasibility. Backend selection remains based on the agreed 0.5 candidate scope and 0.10 methodology, not on API preference alone. Use standalone equivalent metadata and database workloads, FFmpeg decoder qualification, and comparable SDL3/miniaudio PCM output prototypes; investigate reserve candidates only if justified by results. Demonstrate representative independent modules and selected combinations with the same underlying implementations, direct API/subscription/provider integration without the full Engine, and selected qualified system/pinned dependency and static/shared linkage feasibility; no need to implement the entire engine or test every possible combination during 0.11. Exercise 0.8 high-risk format/backend requirements: qualified native and delimiter multi-value handling and raw-value integrity, provisional embedded album fields and multi-picture references, conventional primary-tag compatibility, representative FLAC and MP3 (ID3v2.3/v2.4) round-trips and relevant third-party tagger/settings preservation, documenting unsupported cases without making universal third-party compatibility a prerequisite. Qualify 0.9 PLAYBACK_GROUP / PLAYBACK_GROUP_ORDER native custom-field mappings and raw preservation, representative round-trip/third-party behavior; exercise representative independent record/provider grouping and ordering as appropriate to feasibility, not the full later Shuffle implementation. Exercise high-risk 0.7 contracts where relevant to these prototypes (safe writes during playback, caller-owned collection/provider interoperability and representative independent/combined builds), not the complete later implementation. Apply 0.10 integrity/fidelity gates, exact canonical PCM where possible and narrow evidence-based tolerances otherwise, independently assess signal accuracy vs output continuity; compare metadata reads (priority) and writes via equivalent access methods, with disposable fixtures and controlled safety exception only if authorized. Obtain representative preliminary baseline measurements for later performance targets. Exercise narrow DB commit/recovery and relevant source/monitoring contract feasibility as warranted, not full resumable scanner or native integrations on every platform. Owner may limit/defer disproportionately costly tests; document missing evidence/limitations and obtain explicit scope decisions for unresolved mandatory risks. Do not implement timer-based mechanisms without prior owner approval.

**Tagging decision sequence:** Checkpoint 0.2 records capabilities only. Checkpoints 0.4–0.5 establish candidate viability; 0.10 defines equivalent test fixtures and methodology; 0.11 tests candidates (including local SSD and NAS performance, format coverage, custom and multi-value tags, Unicode, artwork, metadata/audio preservation, memory, portability, licensing and API quality) and selects an existing backend. Integrity is mandatory. At 0.12, distinguish useful capabilities already supported by the backend, inexpensive additions, substantial additions requiring individual justification, and out-of-scope features. Approve only those additions justified by CompleteTone’s primary playback and library-management purpose.

## Phase 1 — Development infrastructure and common foundations

| Checkpoint | Objective |
|---|---|
| 1.1 | Repository structure and build system |
| 1.2 | Automated Linux and Android builds |
| 1.3 | Unit, integration, regression, memory/resource/race diagnostics and reproducible benchmark infrastructure; separate optimized timing builds from diagnostic builds |
| 1.4 | Foundation scoped track/source/root/context/occurrence and audio/reference definitions, caller collection/provider contracts and controlled shared track-data infrastructure; no separate recording-equivalence or persistent album-membership identity |
| 1.5 | Common metadata representation preserving native/raw arbitrary and multiple values, optional text/numeric/date interpretation definitions (not mandatory tag storage typing), ordinary missing/empty and typed technical data |
| 1.6 | Structured results/errors including partial results and unsatisfied constraints, capability discovery and optional integration/disablement, source availability/status, diagnostic logging and actual-operation state conventions |
| 1.7 | Threading, synchronous/asynchronous operations where practical, progress/completion/safe cancellation, ownership/revisions/snapshots and observer/event/dispatcher contracts (ordering, resync, lifetime); portable change-event interfaces and no timer-based mechanisms without owner approval |
| 1.8 | Single-repository selective CMake builds and independent module/selected-combined/full-engine installation/linking, centralized conditional dependencies and source/qualified-system/offline build paths; controlled pinned critical-library source and repository-local patches where needed |
| 1.9 | Public API documentation infrastructure, common readable typed conventions and version/capability contract documentation |
| 1.10 | Initial CLI and benchmark application |
| 1.11 | External consumer test infrastructure |
| 1.12 | Foundation audit, including portable dependency boundaries |

**Completion criteria:** Compilable cross-platform foundation with consistent public conventions and standalone consumer testing.

## Phase 2 — Core metadata engine

Implement separate **Media Recognition** (technical format/properties and read-only metadata/artwork access) and **Metadata Editor** (basic safe writing, dependent on Recognition), using the established backends selected in Phase 0. Share backend integration; no custom low-level tag parser/writer. Build read-only recognition independently without Editor or playback modules. Advanced editing remains Phase 8A.

| Checkpoint | Objective |
|---|---|
| 2.1 | Media Recognition API: technical-only or complete metadata reading, no editor or decoder requirement |
| 2.2 | Audio format and tag-standard support |
| 2.3 | Metadata normalization and native/repeated plus configurable per-field separator multi-values; raw preservation, explicit conversion, ordinary missing/empty equivalence and valid zero |
| 2.4 | Arbitrary custom metadata reading and safe writing, preserve inconsistent values; recognition/writing of qualified embedded secondary album context fields and virtual inheritance without writing empty tags |
| 2.5 | Separate Metadata Editor: safe basic writes, explicit KEEP/REMOVE/SET (empty SET removes; KEEP preserves), preserve unrelated fields/audio and applicable file attributes; padding-aware in-place writes or conditional validated single-pass replacement (never delete original before validation); update confirmed track state and emit change events; report partial/failure outcomes and support coordinated writes without a mandatory playback dependency |
| 2.6 | Batch metadata reading and basic batch field assignment; progress and safe cancellation with actual per-item outcomes |
| 2.7 | Artwork reference discovery, embedded/external on-demand access and extraction, context-specific cover association by qualified reference rather than image ordinal; no mandatory image cache/resizer |
| 2.8 | Portable PLAYBACK_GROUP and optional PLAYBACK_GROUP_ORDER reading/writing across qualified formats; single literal group interpretation, preserve malformed/native values and document format limitations |
| 2.9 | Cross-format and third-party interoperability tests using disposable fixtures, including custom/native/delimited multi-values and multiple album fields/associated images; document actual preservation limitations/warnings |
| 2.10 | Core metadata integrity and public API audit; basic/complete read, technical property, artwork-reference vs extraction, batch and safe write benchmarks separately by format/access method; prioritize read performance, competitive writing secondary |

**Completion criteria:** Fast, independently reusable metadata foundations sufficient for library indexing and portable grouping; safe basic writing and preservation verified. Advanced editing is deferred to Phase 8A.

## Phase 3 — Music library and indexing

| Checkpoint | Objective |
|---|---|
| 3.1 | Independent Library API, shared private database infrastructure and catalog schema; index optional derived logical multi-album contexts from file metadata distinct from physical files |
| 3.2 | Music directory discovery and portable storage-access/change-notification boundary; optional replaceable platform-specific native monitoring integrations, best effort, no mandatory OS/GUI dependency or polling/timer implementation without owner approval |
| 3.3 | Recursive filesystem scanning, persistent bounded batch progress and restart/resumption as incremental reconciliation of committed records plus unfinished work; no deletion inference from incomplete enumeration |
| 3.4 | Metadata extraction and indexing in bounded durable batches with consistent progress, query committed records during initial indexing, avoid unnecessary metadata/artwork copies and unbounded temporary memory |
| 3.5 | Incremental (default), targeted and full scanning; file attributes, structural changes, optional best-effort native external change discovery and reliable event processing, manual reconciliation/forced metadata reread for file/folder/library irrespective of attributes; resume as incremental scan without unnecessary rereads/restarts or stale overwrites; no unapproved polling |
| 3.6 | Stable IDs, unavailable records/last-known tags/references; restore/update at same registered source/location and filename even with changed tags or after unavailability, no speculative changed-name/location reassociation; explicit moves/reassociation/merge into survivor with durable lightweight flattened ID redirects; no destructive deduplication or compulsory fingerprinting |
| 3.7 | Multiple library locations and independent source availability, persistent relocatable storage roots with relative source references and explicit relocation preserving IDs, distinguish file failure from confirmed source-root outage/restoration |
| 3.8 | Artwork references and on-demand resolution (embedded and external, including optional membership-specific artwork); no mandatory engine cache/blob storage |
| 3.9 | Safe database migrations, recovery and index rebuild preserving durable scan progress/committed results, identities, redirects, non-reconstructible user data/configuration and unavailable entries; reconstruct album contexts from authoritative metadata without discarding last-known information |
| 3.10 | Asynchronous scanning, durable progress and committed record access during initial/incremental scanning, safe cancellation/process-termination recovery and concurrent library operations; synchronous access where practical |
| 3.11 | Direct QNAP benchmark with actual music collection, representative remote/Android access as feasible; initial/incremental/resumed scan correctness and speed, database and bounded working memory; owner-proportionate coverage |
| 3.12 | Library API and performance audit |

**Completion criteria:** Reliable resumable indexing with bounded durable batches and access to committed data, manual incremental/forced reconciliation plus optional best-effort event monitoring, measured real-world QNAP performance prioritizing reliability and memory; stable same-path/name identity restoration/update and explicit changed-name/location reassociation with durable redirects and relocatable roots, derived portable multi-album contexts wherever qualified without changing conventional primary metadata, efficient reference-only artwork and catalog storage.

## Phase 4 — Search, filtering, sorting and grouping

| Checkpoint | Objective |
|---|---|
| 4.1 | Independent sorting API |
| 4.2 | Multi-level sorting |
| 4.3 | Text/numeric/date-aware sorting as applicable using field interpretation, function-specific inconsistent/missing values, no forced rewriting or type enforcement; exact date semantics to be designed |
| 4.4 | Independent grouping API |
| 4.5 | Metadata-based grouping; configurable album criteria (album name always, selected additional fields), complete order-independent value-set equality across all selected effective context parameters; missing/empty equivalence |
| 4.6 | Full-path folder grouping, including duplicate folder basenames |
| 4.7 | Custom-tag and explicit recorded-composition/playback-group grouping across physical locations; exact literal identifier grouping/singletons, logical album-context sorting/filtering and generic per-mode ordering |
| 4.8 | General search engine |
| 4.9 | Configurable multi-field filtering |
| 4.10 | Multiple selections and compound filter expressions |
| 4.11 | Saved filter configurations |
| 4.12 | Large-library interactive query/sort/filter/group and localized update benchmarks on Library/caller records; result-size/temporary memory and response distributions, evidence-based targets instead of arbitrary milliseconds |
| 4.13 | External consumer validation of direct/adapted collections, missing/empty fields and API audit |

**Completion criteria:** Expressive organization for ordinary and classical libraries, using generic metadata mechanisms.

## Phase 5 — Advanced shuffle and portable playback groups

| Checkpoint | Objective |
|---|---|
| 5.1 | Independent shuffle API accepting direct consumer-supplied scope and straightforward external collection adapters/providers, weights and optional history; full cycles, bounded finite samples/recurring sequences and continuous sessions without Queue/Library/database or recording-equivalence entity |
| 5.2 | Standard track shuffle; one eligible track per normal cycle irrespective of multiple album contexts, effective context when filtering by album |
| 5.3 | Album shuffle with effective release fields/cover and shared tracks appearing within each appropriate album; album-level repetition restriction, not track-level restrictions across albums |
| 5.4 | Artist and album-artist shuffle |
| 5.5 | Composer and genre shuffle |
| 5.6 | Full-path folder shuffle with independent album → numeric disc → numeric track default ordering |
| 5.7 | Arbitrary metadata and explicit PLAYBACK_GROUP shuffle; one literal group per track, no implicit expansion or recording-equivalence inference |
| 5.8 | Configurable multi-level within-group sorting per mode; explicit numerical PLAYBACK_GROUP_ORDER only if valid for every available in-scope member (zero, ties, gaps valid), otherwise default primary numerical disc → track or configured fallback; deterministic ties |
| 5.9 | Nested grouping and shuffle |
| 5.10 | Shuffle collection scope vs group qualification; form only available in-scope groups, Any member matches (default) or All members match entire compound predicate per member; include/exclude groups whole, no average filter or silent subset/expansion |
| 5.11 | Full shuffle cycles, finite random samples by selected-unit count, weighted ordering/weighted recurring selection; configurable weights (ratings, supplied values, other criteria), group weighting policy separate from filtering, equal weighting when no valid weights are available, minimum repetition separation by count/time for the unit being shuffled (track, album, composition, folder or other group), not component tracks; never truncate groups to fit a track-count bound; strict and explicitly authorized best-effort/partial results with machine-readable unmet-constraint/violation details; mandatory constraints, hard eligibility and group integrity remain, defaults by operation/constraint to be designed |
| 5.12 | Live/fixed-membership dynamic unqueued sessions with current metadata/weights/availability/source updates and live additions without reset, preserve selected group sequence during ordinary changes, plus finite sequence generation using shared algorithms; reservation versus actual playback, session state serialization/restoration |
| 5.13 | Cross-folder, cross-disc and cross-album recorded-composition grouping; distinguish user-assigned performance groups and singletons, separate album context/order, play remaining available members without completeness inference |
| 5.14 | Edge cases, deterministic and statistical correctness (separate unrestricted recurring, constrained recurring and without-replacement/order/sample distributions; justified test samples/tolerances), strict zero-violation tests and explicit best-effort unmet-constraint reporting, selection-unit repetition/grouping and shared-track album contexts, exact literal/invalid identifiers and explicit/fallback ordering, bounded scope/Any/All, finite sample counts by unit, incomplete availability and impossible requests, live additions vs fixed membership, current metadata, relocation/availability and prepared-but-unplayed selections |
| 5.15 | QNAP and synthetic shuffle samples/selection/update performance, extended dynamic history/resource stability, proportionate evidence-based targets |
| 5.16 | Publish standalone PLAYBACK_GROUP / PLAYBACK_GROUP_ORDER convention, ordering/scope semantics and tested metadata interoperability documentation |
| 5.17 | Independent consumer application and API audit |

**Completion criteria:** Standalone shuffle library with Musicolet baseline modes, portable recorded-composition grouping with separate per-mode ordering, bounded scope/whole-group Any/All qualification, weighted and selection-unit-constrained shuffle (strict or authorized best-effort with actual diagnostics; no managed recording equivalence), finite samples/predetermined sequences counted in selection units and continuous dynamic selection, independently usable without database, scanner, Queue, audio or GUI. Distinguish selection from actual play, and static planned order/time from actual elapsed listening after user edits/skips. Both live and fixed dynamic modes use current metadata/references; live mode admits new eligible tracks without losing previous shuffle state. Playback integration/preparation/continuity tested in Phase 7; queue ingestion tested in Phase 6. Our applications expose both dynamic collection modes in Parts II/III.

## Phase 6 — Unlimited independent queues and playlists

| Checkpoint | Objective |
|---|---|
| 6.1 | Queue data model and public API |
| 6.2 | Queue creation, duplication, renaming and deletion |
| 6.3 | Multiple independent queues with no arbitrary numerical limit |
| 6.4 | Queue editing and track insertion, including obtaining finite random samples or weighted sequences directly from Shuffle with group-count semantics when selected |
| 6.5 | Independent playback positions |
| 6.6 | Independent queue shuffle configurations and state; distinguish playback shuffle mode from deliberate stored-order randomization; Shuffle integration optional |
| 6.7 | Queue switching and restoration |
| 6.8 | Playlist management |
| 6.9 | Playlist import and export |
| 6.10 | Dynamic playlists based on saved filters (provisional) |
| 6.11 | Queue and playlist state serialization and optional Persistence integration; no mandatory Library or database for in-memory queues |
| 6.12 | Library-change handling and queue change notifications for subscribed consumers, active vs inactive queues, resolve retired-ID redirects/reconcile explicit merges, update metadata/source/context while preserving stored finite sequence unless explicitly changed |
| 6.13 | Efficient track/context/occurrence and multi-source references rather than duplicated metadata or persistent membership identities; permit deliberate repeated entries, retain unavailable/skipped entries and playable tracks with removed album context, preserve original queue sequence |
| 6.14 | Lazy loading of inactive queues and bounded resource use |
| 6.15 | Stress tests for large individual queues and many saved queues, including persistence and graceful resource exhaustion |
| 6.16 | Public API and integration audit |

**Completion criteria:** Persistent independent queues with no arbitrary engine-level count or size cap, retaining positions, ordering and shuffle state efficiently.

## Phase 7 — Platform-independent playback engine

| Checkpoint | Objective |
|---|---|
| 7.1 | Abstract decoding and output contracts, independently usable Decoder and Audio Output, Foundation PCM representation and explicit dependency boundaries |
| 7.2 | Portable audio decoding and format support, exact lossless sample/audio properties and narrow justified reference tolerances otherwise |
| 7.3 | Playback state management |
| 7.4 | Play, pause, stop and seek; independent objective seek accuracy vs access/device-dependent latency, invalidate obsolete buffers |
| 7.5 | Single-source, Queue-based and direct continuous unqueued Shuffle playback; Playback obtains sequences/next tracks from the selected provider through public APIs |
| 7.6 | Previous, next and repeat behavior |
| 7.7 | Objective gapless reproduction across genres (preserve source samples/silence, distinguish rip/codec/device limits), advance selection/decoder preparation and bounded adaptable buffering for queued and live/fixed dynamic sources; skips, invalidated advance selections, actual-play notifications |
| 7.8 | ReplayGain support |
| 7.9 | Volume and balance controls |
| 7.10 | Playback speed and other supported audio options (provisional) |
| 7.11 | Playback events and progress reporting |
| 7.12 | Audio error handling, source-specific availability in mixed-source queues, skip/report/continue and other approved recovery policies, avoid redundant attempts/indefinite retries, preserve skipped references and reconsider restored sources without unapproved polling; coordinated current-file metadata edits (suspend/release, edit, reopen/resume saved position when appropriate), unaffected unrelated playback |
| 7.13 | Platform-independent test backend for objective PCM/reference comparison, delivery timing/underruns, sequencing, transitions, sustained playback and error/recovery; independent reference where practical |
| 7.14 | Qualify the shared portable output integration on Linux; validate system audio and ViPER4Linux coexistence |
| 7.15 | Qualify the same portable output integration on Android; validate device, routing and native-format feasibility |
| 7.16 | Objective playback continuity, signal fidelity, gapless, seek, gain, resource and recovery qualification against the agreed 0.10 methodology |
| 7.17 | Public API, backend and portable dependency audit |

**Completion criteria:** Functional headless player with reliable playback, gapless transitions, single-file/direct dynamic Shuffle and Queue playback, advanced shuffle and multiple queues when selected; portable core builds without platform audio dependencies. No mandatory queue/catalog/tag editor for ordinary playback.

**Independent engineering gate:** Demonstrate correct decoding, source-preserving native playback (no file transcoding or modification), correct negotiated output and documented necessary adaptation, gapless continuity, ReplayGain/clipping behavior, seek and queue/repeat transitions, interruption/decoder/device/storage failure handling, and recovery using reproducible fixtures, 0.10 mandatory correctness/reliability criteria and evidence-based targets established as appropriate. Distinguish canonical sample equivalence from raw bytes, source/rip defects from engine-introduced gaps, internal signal accuracy from actual device delivery/timing; tightly justified tolerances only where exact is not possible. Validate sustained playback, underruns, seek accuracy vs source-dependent latency, CPU, memory and I/O on the deterministic backend and applicable reference adapters, including mixed-source skip/continue recovery, playback priority during concurrent scan/edit and no unapproved timers; test local/NAS workloads and platform boundaries without pretending all devices support identical output. Test unprocessed fidelity separately from optional sample-altering modes; verify measured behavior and disclose limitations. Failures against approved core playback requirements block qualification unless scope is explicitly revised. Separately review the public playback API, documented contracts, external consumer tests and compatibility. Neither result substitutes for the other.

## Phase 8 — History, statistics and persistent state

| Checkpoint | Objective |
|---|---|
| 8.1 | Playback history based on actual playback outcomes, not merely advance selections, with Persistence independent of Library |
| 8.2 | Play counts and listening statistics; preserve combined compatible history during explicit track-ID merges, without double-counting identical events or managed recording equivalence |
| 8.3 | Recently played and recently added collections |
| 8.4 | Favorites and engine-managed ratings (provisional scope); weighted Shuffle accepts supplied ratings/weights independently |
| 8.5 | Bookmarks and saved playback positions |
| 8.6 | Complete session serialization including optional independent queue and direct dynamic shuffle state (live/fixed membership mode and applicable identities/history), source references and restoration |
| 8.7 | Application shutdown and restart restoration |
| 8.8 | Unexpected termination recovery, persisted user state and applicable session/scan progress and bounded reconciliation on restart |
| 8.9 | Persistent configuration management including metadata interpretation, separators, album criteria and storage-root configuration where applicable |
| 8.10 | Data versioning, safe migration, recovery and compatibility testing; protect irreplaceable user data, durable retired-ID redirects and reconciliation of dormant consumers independently of early API maturity |
| 8.11 | State management API audit |

**Completion criteria:** Core listening sessions, queues, history and playback state survive application restart and recover appropriately after unexpected termination.

## Phase 8A — Advanced metadata editing and tagging

The operations below are provisional candidates, not commitments. Implement only features approved following backend selection and gap analysis in 0.12; omit or defer unapproved candidates.

| Checkpoint | Objective |
|---|---|
| 8A.1 | Reconfirm the backend gap analysis and approved scope from 0.12 before implementation |
| 8A.2 | Advanced batch editing and safe failure/partial-write handling |
| 8A.3 | Automatic track and disc numbering |
| 8A.4 | Filename-to-tag conversion |
| 8A.5 | Tag-to-filename conversion and safe file renaming |
| 8A.6 | String transformations and regular expressions |
| 8A.7 | Reusable batch actions and action groups |
| 8A.8 | Advanced artwork management, including explicit optional fit-within resizing/recompression (800×800 preset, configurable dimensions/quality); no silent optimization and no mandatory image-processing dependency for basic tagging |
| 8A.9 | Evaluate remaining desirable features: metadata copying, import/export and directory organization; defer costly or UI-only features as appropriate |
| 8A.10 | Proportionate comparable Mp3tag black-box read/write performance benchmarks on equivalent files/access methods (disposable by default; authorized large QNAP ordinary write exception per 0.10), read performance priority |
| 8A.11 | Public API, metadata integrity and interoperability audit |

**Completion criteria:** A fast, reliable standalone tagging API covering approved high-value operations. Mp3tag is an aspirational reference, not a parity goal or release gate; optional features may be deferred with documented reasons.

## Phase 9 — Complete engine qualification

| Checkpoint | Objective |
|---|---|
| 9.1 | Complete Engine integration and selected-combined/separate module consumption, direct inter-module APIs and optional dependency closure |
| 9.2 | Musicolet functional coverage audit |
| 9.3 | Mp3tag coverage and performance audit; document intentional omissions |
| 9.4 | Comprehensive CLI usability review |
| 9.5 | Independent public API usability review |
| 9.6 | Representative QNAP library benchmarks with actual collection, direct vs remote access separated; owner may limit scope/duration, disclose limitations |
| 9.7 | Synthetic 100,000-track scalability testing |
| 9.8 | Memory/resource and idle CPU/I/O/wakeup optimization, bounded working allocations, diagnostics/leak stability over repeated and extended concurrent operations |
| 9.9 | Thread safety, ownership, persistent scan progress/resumption and incremental/forced/stale-update reconciliation, optional best-effort native detection/no unapproved polling, subscription/dispatcher/cancellation lifecycle, safe concurrent tagging and prioritized playback; resource leaks/races/deadlocks |
| 9.10 | Metadata/database integrity, raw/inconsistent/multi-value preservation, track identity/reappearance/merge redirects/relocatable roots, derived embedded multi-album context and artwork-reference storage/third-party compatibility audit |
| 9.11 | Dependency and licensing audit |
| 9.12 | Android portability and platform-independent core qualification |
| 9.13 | External developer documentation and compiled examples |
| 9.14 | Installation and packaging validation |
| 9.15 | Public API/source/ABI/behavior compatibility and semantic versioning review, documented support limits; user-data compatibility and migration validation independent of API stability |
| 9.16 | Engine release qualification, including independent engineering and API gates and final playback/audio fidelity and reliability audit |

**Completion criteria:** Documented, independently installable engine suitable for public release and third-party consumption; approved core requirements satisfied and optional omissions disclosed.

**Independent engineering and API release gates:** Consolidate and rerun the applicable 0.10 qualification suite, including Phase 7 signal integrity and playback continuity, decoder/output adaptation, seek/gain/error recovery, sustained playback and resource budgets, with integrated library, queue, shuffle and persistent-state workloads. Validate real QNAP and synthetic scalability, relevant device/adapter behavior and reproducible failures, regression protection and documented hardware/platform limitations. Review actual performance against applicable evidence-based agreed targets, including deviations; use proportionate owner-approved test coverage, disclose omissions without claiming untested functionality qualified; do not substitute an API example, clean CI run or subjective listening for objective engine tests. Independently qualify module integration, public API ergonomics, documented defaults/diagnostics/state/compatibility, standalone examples and consumer build/link paths. Require both gates to pass before release; unresolved mandatory defects require resolution or explicitly approved scope change. External developer feedback when available is valuable but no claim of demonstrated adoption or human usability validation is made without evidence.

## Mandatory checkpoint procedure

Apply the API design and validation supplement throughout development, not only at final qualification:

1. Agree on developer use cases, behavior and edge cases.
2. Draft public API usage examples before implementing the contract; explain setup, defaults, outputs, errors and side effects in plain language.
3. Conduct a distinct, judgment-based design review against established conventions, the supplement and checkpoint 0.3; do not equate automated test success with intuitive design.
4. Implement the approved contract with functional and regression tests.
5. Validate standalone external consumers, module dependencies, applicable performance and cross-platform builds using 0.10 methodology, evidence-based targets and proportionate owner-approved test coverage. Independently qualify engine correctness, fidelity (where applicable), reliability and resource use against agreed engineering criteria, as well as public API quality; neither compensates for the other.
6. Document public interfaces and compile examples in CI.
7. Commit validated changes and verify applicable automated builds.
8. Report results, limitations, deviations and unapproved decisions. Revisit approval if substantive API changes are needed.

The CLI and eventual GUI applications must consume the same documented public interfaces as outside developers. Separate AI review is useful but does not substitute for actual independent developer feedback.

## Performance and safety policy

| Environment | Purpose |
|---|---|
| GitHub CI | Correctness, regression, cross-platform compilation and independent consumer tests |
| QNAP TS-464, direct execution | Real-world library benchmarks on approximately 40,000 tracks; avoid conflating network latency with engine speed |
| Synthetic 100,000-track collection | Scalability and resource headroom |
| Arch Linux desktop | Optional reference audio integration and CLI usability |
| Moto g84 | Android portability and resource validation where practical |
| Mp3tag | Comparative tagging speed on equivalent test data; Wine and native Windows where practical |

Measure cold/warm caches, initial/incremental/resumed scanning, search/sort/group, weighted/dynamic/finite shuffle deterministic and statistical correctness and performance, persistence, identity/relocation, artwork references, CPU/wakeups, working memory, database size, signal/continuity/recovery and concurrent resources as applicable. Distinguish native/direct SSD, QNAP, Android SD from remote network/MTP/SSH access; compare Mp3tag black-box observable equivalent operations only where feasible, no mandatory Wine on NAS. Use optimized builds for measurements, diagnostic builds for correctness; shared CI timing not a rigid wall-clock gate. Establish exact correctness/integrity now, evidence-based numerical performance targets after baseline measurements; record conditions, variance, limitations, untested cases. Owner may limit/abbreviate/defer time-consuming tests; do not imply omitted tests passed. Real NAS/phone music read-only by default; separate writable database/temp files. Small destructive writes/renames/deletions, corruption and failure-injection tests use disposable copies. Large-scale ordinary QNAP metadata-writing benchmarks may use the actual NAS collection only after relevant safety tests pass on disposable copies, independently verify intact phone backup and protect against sync propagation, and obtain explicit authorization for scope. Metadata/audio integrity, scanner reliability/recovery and uninterrupted playback take precedence over speed; refer to 0.10 for full policy.

## Feature priorities and milestones

- Musicolet is the core playback and organization functional baseline, subject to the detailed inventory and approved release scope.
- Mp3tag is the aspirational tagging baseline. Competitive metadata reading is a primary priority; writing speed should be practically acceptable but specialist parity is secondary. Advanced features may be deferred or omitted for implementation complexity, maintenance cost or API usability. Tagging must not unnecessarily delay core music functionality.
- Phase 2: independently reusable core metadata library.
- Phase 5: independently reusable advanced shuffle library; potential early public component release.
- Phase 7: functional headless/CLI music player using optional reference audio integration.
- Phase 8: persistent core music engine.
- Phase 8A: approved advanced tagging capabilities.
- Phase 9: complete public engine qualification.

## Outstanding decisions and limitations

The checkpoint sequencing and granularity are proposed, not individually approved technical contracts. The language, toolchain, source-first build/distribution policy, twelve-module architecture, public API conventions/compatibility strategy, common track/metadata/identity model, portable playback-group convention and benchmark/integrity/qualification methodology are recorded in 0.4–0.10. Checkpoint 0.10 is complete in [its decision record](checkpoints/0.10-benchmark-methodology-and-qualification.md); 0.11 is in progress and the targeted 0.11.3 scope is complete in [its completion record](checkpoints/0.11.3-completion-and-mp3tag-interoperability.md). Checkpoint 0.11.4 targeted SQLite feasibility is recorded in [its evidence and decision handoff](checkpoints/0.11.4-sqlite-feasibility.md); checkpoint 0.11.5 targeted decoder feasibility is recorded in [its evidence and decision handoff](checkpoints/0.11.5-ffmpeg-decoding-feasibility.md). PLAYBACK_GROUP and optional PLAYBACK_GROUP_ORDER, primary fallback ordering, bounded scope, Any/All qualification, available members and finite group-count samples are approved; precise native mapping, numeric/missing-key and tie policies, group weighting and other selection algorithm/API details, final embedded album field/cover reference encoding, supported format and third-party preservation matrix, selected dependency versions and backend choices, date/operation-specific interpretation, detailed storage and reconciliation contracts, API signatures, optional platform monitoring/recovery implementation scope and evidence-based numerical performance thresholds after baseline measurements remain open for their assigned checkpoints. Same-path/name identity update even with changed tags, durable incremental scan resumption, event-driven best-effort automatic detection and manual reconciliation, prior approval for timer-based mechanisms, strict/best-effort result policies with per-operation defaults, mixed-source playback recovery and proportionate benchmarking are approved refinements; no universal strict-refusal default or arbitrary timing/CPU/RAM targets approved. Dynamic playlists, full engine-managed ratings/favorites and playback speed remain provisional pending their scope reviews; weighted shuffle using supplied ratings/weights and metadata-derived portable multi-album contexts wherever technically supported are approved capabilities, with concrete implementations and format qualification still pending. Separate managed recording equivalence and independently persistent album-membership IDs are not approved features. The Musicolet inventory (0.1) is complete and documented in `docs/checkpoints/0.1-musicolet-functional-audit.md`. The Mp3tag inventory (0.2) is complete in [its checkpoint](checkpoints/0.2-mp3tag-functional-inventory.md); backend benchmarks, selection and subsequent gap analysis remain pending. Checkpoint 0.3 is complete in [its design review](checkpoints/0.3-established-api-design-review.md). No production engine implementation is claimed; the linked feasibility records document actual experimental implementations and tests. No calendar deadlines are assigned. Parts II and III are unchanged and are not approved by this document.

### 0.11.3 follow-up — targeted advanced metadata feasibility complete

The [0.11.3 completion and Mp3tag interoperability record](checkpoints/0.11.3-completion-and-mp3tag-interoperability.md) closes the agreed targeted advanced-metadata work as of December 29, 2026 on the feasibility branch. The [advanced metadata feasibility](checkpoints/0.11.3-advanced-metadata-feasibility.md), [write-safety follow-up](checkpoints/0.11.3-write-safety-followup.md), [interim methodology](checkpoints/0.11.3-interim-tagging-methodology-and-comparative-evidence.md), [checked write-policy qualification](checkpoints/0.11.3-write-policy-qualification.md) and [artwork follow-up](checkpoints/0.11.3-artwork-color-and-compaction-qualification.md) remain the detailed evidence.

The approved interim approach preserves existing padding, uses checked metadata-only writes with proportionate in-memory protection, and conditionally constructs a validated private replacement in one pass, before original removal; no routine full-file backup or mandatory persistent journal. Keep same-path library identities despite inode replacement and coordinate Editor/Library/Playback in later implementation. Optional private stb + static Little CMS artwork optimization handles supported profiles/orientation, configured geometry/quality/byte caps and explicit padding reclamation (retaining reasonable reserves). Its format/security and production defaults remain qualified as documented; do not force additional image libraries or FFmpeg into the Editor.

Owner-run Mp3tag 3.37.1/Wine tests preserve the checked nonempty custom metadata, album-picture associations, playback-group fields and exact encoded/decoded audio in FLAC and MP3; native v2.4 retest passed. Initial settings caused conversion to v2.3 and extra ID3v1, and FLAC empty values were removed. Reaffirm the existing rule: empty/nonexistent values are equivalent in semantic interpretation; preserve unrelated raw empty occurrences in CompleteTone and remove fields on explicit empty SET. No change to portable metadata architecture. Other applications/settings and nonpriority formats remain unqualified; document limitations. Reuse appropriate qualified code and patches for the production Editor subject to integration/qualification; retain independent fixtures, oracles and failure/benchmark harnesses as test infrastructure only.

**Subsequent checkpoint: 0.11.4 SQLite feasibility** is complete in its targeted experimental scope. Musicolet schema/scan observations are context, not a design to copy. The broader 0.11 remains open: final backend adoption/maintenance, production security and resource/format qualification, NAS/Android/Flatpak storage and interruption/concurrency specifics, and other assigned high-risk requirements remain explicit. No change to checkpoint numbering, twelve public modules, safety gates, system dependency policy, or prior approval requirement for timer-based monitoring.

### 0.11.4 follow-up — targeted SQLite database feasibility complete

The [0.11.4 SQLite evidence and decision handoff](checkpoints/0.11.4-sqlite-feasibility.md) records the standalone pinned SQLite prototype, synthetic 10k/40k/100k/250k scale tests, comparative DuckDB query experiment, index, transaction, identity, concurrency and interrupted-scan evidence. SQLite remains the preferred database candidate on this evidence. Preserve raw metadata and operation-specific interpretations, derive album contexts without persistent independent album IDs, reference track identities from queues and history, and separate persisted scan progress from actual file enumeration. WAL on application-local storage is the candidate concurrency approach; rollback journaling remains a qualified experimental comparison, not a universal fallback or network-database recommendation.

Do not treat benchmark figures as performance requirements, synthetic import as music scanning throughput, or a Linux process-kill test as Android/provider/power-loss qualification. Production schema/migrations, source observation and race handling, library adapters, platform-specific storage and resource tests, complete backend adoption, decoder and output feasibility and other 0.11 gates remain open. No changes to module count, sequencing, production implementation authorization, filesystem monitoring policy or 0.10 acceptance criteria.

### 0.11.5 follow-up — targeted FFmpeg decoder feasibility

The [FFmpeg decoding evidence and decision handoff](checkpoints/0.11.5-ffmpeg-decoding-feasibility.md) records the pinned LGPL 7.1.6 native standalone build, explicit system-library comparison, exact lossless sample/precision/layout checks, separate lossy reference observations, presentation count and split tests, repeated seeking, errors, resource and timing evidence. FFmpeg remains the preferred decoder candidate; this does not establish final backend adoption or complete codec conformance. Keep native decoded precision/rate/channel context; no redundant numerical conversion, gain, resampling or intermediate audio files. Honor qualified explicit codec/container trim information, not inferred silence or unknown original duration. Seek from the origin establishes an exact oracle/fallback on tested presentations; native fast seek is not qualified for MP3, AAC and longer Opus cases. AAC MP4 sample-unit presentation extent is a qualified narrow prototype, not universal gapless reconstruction; missing or rounded delay/padding metadata remains a source limitation.

Formal codec-specific reference tolerances, broader format coverage, efficient exact seeking, actual output continuity and DAC/device negotiation, platform-specific builds, storage/provider recovery, security, longer stress and final license/build configuration remain open. Proceed with the planned portable output candidate qualification under unchanged 0.10 and 0.11 gates; no new checkpoint numbering, module, timer, performance target or production implementation authorization is introduced.

### 0.11.6 follow-up — portable output backend feasibility

The [portable output evidence and decision handoff](checkpoints/0.11.6-portable-output-feasibility.md) records standalone pinned SDL3 3.4.0 and miniaudio 0.11.23 experiments, using identical synthetic PCM and an independent virtual ALSA file/null capture oracle, simulated callback timing, dependency footprint, explicit device refusal and lifecycle observations. Both preserved native stereo PCM including full signed 32-bit 192 kHz samples in the tested virtual path. SDL3 duplicated mono into negotiated stereo exactly; miniaudio delivered native mono, but its default six-channel map mixed the back-surround fixture and even a correctly declared library channel permutation changed integer container LSBs. A pure byte permutation with explicitly verified ALSA channel positions restored exact equivalence for that case. Distinguish reversible channel ordering/layout adaptation from unintended processing; do not generalize virtual results to physical DAC or speaker delivery. Packed S24 is supported by the miniaudio probe; SDL uses the exact effective-24-bit S32 representation in the common test. No sample tolerance or fidelity rule is relaxed.

Both candidates remain viable, neither finally selected. The CI plan preserves all four existing configurations, adds virtual PCM verification, a private PulseAudio real-time monitor/reference comparison and an Android API26 cross-build smoke when the runner provides an NDK. Local Unix socket restrictions blocked PulseAudio capture; CI #14 recorded a nonexact common monitor reference so it does not isolate library fidelity. The first r30/API26 SDL Android link exposed its platform JNI event/window dependencies; the follow-up retains required SDL Android platform support while disabling graphics rendering/GPU/OpenGL ES/Vulkan. The local environment has no physical device or Android NDK; real PipeWire/ViPER4Linux, native device format, actual timing/underruns and routing/recovery, Android app integration and broader platforms remain explicit gates. Simulated null/dummy clocks are not comparable DAC clocks; no performance target or output guarantee is introduced.

As agreed, the next audio checkpoint **0.11.7** covers gapless playback and integrated FFmpeg-to-output signal-path validation, including remaining exact-seek limitations, explicit necessary adaptation and real delivery evidence, before formal backend adoption. Broader 0.11 and 0.12 requirements remain open. No new public modules, production implementation authorization or timer-based monitoring approval.


### 0.11.7 follow-up — integrated signal path and gapless feasibility

The [integrated feasibility report](checkpoints/0.11.7-integrated-signal-path-feasibility.md) reuses the existing FFmpeg decoder and both portable output candidates in independent combined probes with bounded in-memory PCM buffering, exact independent virtual ALSA capture, explicit lossless adaptation, origin-seek suffixes, targeted pre-roll experiments, mixed-format refusal/new-session transitions and controlled failure/recovery. Local exact lossless and sequential lossy PCM captures include odd split boundaries and intentional silence. MP3 and Opus pre-roll are promising but not universally approved; AAC exact fast seek remains unresolved and the integrated probe retains exact restart seeking. A newly observed short Ogg Vorbis EOS presentation-count discrepancy is refused and documented, not silently cropped. Actual mixed-rate device-switch gaplessness, real device/NAS recovery, hardware/Android runtime, PipeWire and ViPER coexistence, and final backend selection remain open. No new production dependency or automatic sample-altering conversion is approved. CI #15 closed the previous targeted 0.11.6 build gate including Android r30 linking, but its common monitor missed source prefixes. The new monitor uses an explicit test-owned zero guard before the unchanged comparison payload, preserving the full exactness gate. See current CI and checkpoint evidence for qualification limits.

### 0.11.8 follow-up — remaining decoder qualification

The [remaining-decoder feasibility report](checkpoints/0.11.8-remaining-decoder-qualification.md) records a narrow verified first-and-EOS Ogg Vorbis correction (explicit terminal granule, physical page/CRC and FFmpeg packet-overlap geometry, independent libsndfile/libvorbisfile reference, exact original-native PCM prefix and exact downstream SDL3/miniaudio whole and seek-suffix captures). It supersedes the 0.11.7 short-Vorbis refusal only for the validated scope; unusual origins, chained/multiplexed files and unqualified geometry are not inferred or silently trimmed. Test-only independent oracles are not engine dependencies. Expanded 60-second native seek studies cover MP3 CBR/VBR/ABR, MPEG-2 mono, missing Xing/alternate encoder, multiple Opus frame modes, and AAC PNS-on/off. All tested origin/restart and sequential forward-advance seeks are sample-exact; 250 ms pre-roll shows strong MP3/Opus evidence, but arbitrary AAC PNS-enabled timestamp seeking remains nonexact even with much longer pre-roll. Retain exact references/fallback and explicitly qualify future fast strategies; do not disable codec features or alter source media. Very short MP3 sources sometimes have longer *declared* Xing/Info presentations (independently confirmed by mpg123); AAC movie timescale rounding and ADTS missing trim remain source metadata limitations, not license to infer original duration. CI #16 closed 0.11.7's targeted test gate including exact independent real-time virtual PulseAudio captures. Both portable output candidates remain viable; the proposed next comparative device/output qualification and remaining storage/recovery, independent consumption and consolidated backend selection work remain within broader 0.11 before architecture approval. No production implementation, blanket codec qualification, new dependency, unapproved numerical target or final SDL3/miniaudio selection is claimed.

### 0.11.9 follow-up — comparative device/output qualification and decoder gates

Owner agreement after CI #17 (all four configurations green): FFmpeg
remains recommended for conditional consolidated adoption at the end
of 0.11; correctness of seeking and practical responsiveness are
mandatory, not optional future enhancements. The
[deferred decoder production register](checkpoints/0.11-deferred-decoder-production-gates.md)
assigns explicit outstanding issues, safe interim treatment, production
checkpoints (7.2/7.4/7.7/7.13–7.17, 9.16 and relevant audits), evidence
and mandatory closure criteria. Retain exact origin/forward fallback,
no arbitrary sample modification or inferred trim. Measure long
continuous recordings including late/backward/random seeks and agree
evidence-based performance targets before acceptance, particularly
relevant to classical collections. A scope exception or fundamental
backend incompatibility needs explicit owner review.

The [0.11.9 comparative evidence and decision handoff](checkpoints/0.11.9-comparative-device-output-qualification.md)
adds strict native geometry checks, explicit direct ALSA PCM and
exclusive-request diagnostics, ordinary device enumeration, independently
captured rate/precision/reopen and converting-path negative controls,
private native PipeWire vs PulseAudio compatibility/monitor and virtual
device-removal/recovery comparison, and an opt-in reference owner
hardware procedure. The pinned source review distinguishes SDL3's
Android SDK31+ I32 AAudio request from miniaudio's I16/float path,
and miniaudio's exclusive request from actual granted mode. Neither
establishes real device behavior. No production routing, polling,
automatic resampling or DSP default approved. Real Linux device
negotiation/loopback, native PipeWire/ViPER4Linux coexistence, physical
hotplug, Android app/runtime/route/actual sharing, mixed-rate seamless
transitions and final backend selection remain explicit gates.
Use CI evidence and owner reference tests separately; do not treat
a discovery harness passing as qualification of every observed mode.
No change to the remaining 0.11 storage/recovery/independent-consumer
requirements, main branch, or original media.

### 0.11.9 completion — comparative output recommendation

The [completion record](checkpoints/0.11.9-comparative-device-output-qualification.md#completion-record--december-30-2026)
closes the targeted comparison on December 30, 2026. CI #24 passed all
four configurations including Android cross-link and verified APK.
Owner-host Linux virtual captures passed after isolation of distro ALSA
configuration; physical/direct 48 kHz and ViPER4Linux tests supported both
candidates. Android r2 strict boundary tests favored SDL3's S32 support
and miniaudio's native mono/exclusive capability. Both low-latency MMAP
paths bypassed the observed conventional ViPER chain; conventional
shared AAudio restored ViPER coexistence. SDL3 fixed 256/1024-frame
tests timed out/stuttered; r4 automatic and 8192-frame settings resolved
audible stuttering on the owner phone. Two complete automatic trials
and one 8192 trial delivered all source frames, with zero native AAudio
xruns at pre-close and logged SDL internal underruns confined to startup
or shutdown. Preserve the cancelled trial, refusals and source hashes in
the evidence; external effects and hardware fidelity are not equivalent.

Owner-approved recommendation: SDL3 3.4.0 is the intended portable output
backend for consolidated adoption; miniaudio 0.11.23 remains the reference/
reserve, not a required second production dependency. Default conventional
Android buffering should be device-selected, not a universal fixed size;
no general low-latency/exclusive or non-root equalizer compatibility
claim. Non-root equalizer testing is deferred to relevant Android
integration, not a backend-selection blocker. No automatic resampling,
DSP, loss of precision or implicit adaptation approved. Native hardware
PCM, startup/EOF and mixed-format gapless delivery, physical hotplug,
Android lifecycle/background, routing and other devices/platforms,
resource/stress and release qualification remain mandatory as applicable;
the completion record assigns explicit gates. No production diagnostic
SDL fork requirement. The decoder production gate register is unchanged.

Remaining agreed 0.11 scope, with proposed subcheckpoint numbering to be
confirmed in sequence:

| Proposed checkpoint | Targeted remaining scope |
|---|---|
| 0.11.10 | Storage/access feasibility: local, QNAP/NAS, Android storage/provider, metadata access/write safety and representative buffering |
| 0.11.11 | Playback interruption, source failure, device/format transitions and recovery feasibility |
| 0.11.12 | Independent and selected-combined module consumer/dependency integration feasibility |
| 0.11.13 | Consolidated backend selection, outstanding mandatory risk register and feasibility audit |

Thereafter 0.12 remains the Mp3tag selected-backend gap analysis and
consolidated architecture/scope approval. Phase 1 is not yet authorized.
This closes only the targeted comparative 0.11.9 scope and does not
authorize starting the next prototype or merging to main.

### 0.11.10 initial storage/access feasibility

The [storage/access record](checkpoints/0.11.10-storage-access-feasibility.md) records the initial synthetic portable filesystem, optional native descriptor/metadata/decoder, and Android non-root storage transport infrastructure. Owner local/NAS/Android evidence, CI and native Android/provider metadata qualification remain open. Do not infer physical device performance or transactional durability from cached runner reads and accepted sync/rename calls. No original media, production core, output backend or main branch changes. The checkpoint remains in progress.
