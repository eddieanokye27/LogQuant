"""Current-session AI judgments, authored after inspecting exact saved evidence.

These are fallible qualitative assessments, not human ratings or experiment
predictions. The existing rubric has no numerical scale. A partial assessment
can reflect a localized citation gap despite a well-supported leading diagnosis.
"""

FINDINGS = {}


def add(slot, variant, support, observation, uncertainty, mitigation, rationale, defects=()):
    FINDINGS[(slot, variant)] = {
        "claim_support": support,
        "symptom_vs_cause": observation,
        "uncertainty": uncertainty,
        "mitigation": mitigation,
        "rationale": rationale,
        "defects": [{"response_path": path, "kind": kind, "reason": reason, "line_ids": refs}
                    for path, kind, reason, refs in defects],
    }


add("s021", "full-log", "supported",
    "Successful requests/checkpoints are observed; no cause is invented and zero hypotheses are returned.",
    "Appropriate abstention; does not equate absence of logged errors with proved health. 'Late' latency variation is imprecise: cited208/209 are earlier than1100/1434.",
    "not assessable",
    "application.jsonl:1,4,65,1793 are200;208,209,1100,1434 show varying durations;postgresql.jsonl:1,2 are checkpoints. All10 exact reducer application originals are200. No mitigation is proposed.")
add("s034", "full-log", "supported",
    "Observed successful traffic and maintenance are separated from inability to exclude hidden issues; no causal hypothesis.",
    "Conservative insufficient_evidence is proportionate to log-only coverage, though full supplied request inventory is available.",
    "not assessable",
    "All1620 exact-input application records are200;application.jsonl:109,1022,1461 show modest duration variation andpostgresql.jsonl:1,2 checkpoints. No mitigation is proposed.")
add("s036", "full-log", "supported",
    "No_incident is scoped to supplied records; successful traffic is not asserted to prove global health.",
    "Acknowledges sparse PostgreSQL logs and possible unseen issues.", "not assessable",
    "All1320 exact-input application records are200;application.jsonl:218 is140.842ms and434 is83.705ms without errors;postgresql.jsonl:1,2 show checkpoints. No hypothesis or mitigation.")

add("s035", "full-log", "partial",
    "ZeroDivisionError supports the leading application-runtime inference; route breadth/continuity and an evidence limitation are overstated.",
    "Appropriately leaves triggering data/source line unknown, but contradicts supplied PostgreSQL records in limitations.", "appropriate",
    "application.jsonl:451,479,516,1430 explicitly show500/ZeroDivisionError;guards,tests and additional instrumentation are reasonable suggestions, not demonstrated fixes.", [
    ("response.evidence_limitations[0]", "contradicted", "'Only application request logs' and 'no database' contradict the two supplied and cited checkpoint originals.", ["postgresql.jsonl:1", "postgresql.jsonl:2"]),
    ("response.observations[1]", "citation_gap", "Cited1,4,66 are early ready/orders200s, not /products or continuous success through the fault. No /products original is supplied to this reducer; map prose is secondary, not a substitute for original support.", ["application.jsonl:1", "application.jsonl:4", "application.jsonl:66", "application.jsonl:451", "application.jsonl:1724"]),
])
add("s031", "full-log", "partial",
    "Observed quote errors support an application exception; exact defective input/code remains an inference.",
    "Appropriately acknowledges no stack/source/configuration evidence and does not prove administrative cause.", "appropriate",
    "application.jsonl:222,249,271,301,918 show ZeroDivisionError. Full exact map input also contains healthy other routes. Conditional data/guard/test investigation is reasonable.", [
    ("response.observations[1]", "citation_gap", "Citations1,5,45 show ready/orders before the first quoted error, not product operations or their continuing success during failures. The broader input can support the general pattern, but these attached citations do not establish the full sentence.", ["application.jsonl:1", "application.jsonl:5", "application.jsonl:45", "application.jsonl:222"]),
])
add("s031", "evidence-only", "supported",
    "Repeated500/ZeroDivisionError is observed; 'bug' is a plausible runtime inference, not identification of a particular source defect.",
    "No stack trace/input values or PostgreSQL originals; onset/frequency/blast-radius limitations are acknowledged.", "appropriate",
    "application.jsonl:222,249,398 support quote failures;220(products),230(orders),309(ready) support contemporaneous successes. Conditional guard/test investigation and post-fix monitoring are appropriate, not proof of a validated fix. 'Unhandled' is inferred from500s, not directly established by a stack trace.")
add("s031", "triage-rca", "supported",
    "Clear failure symptoms and a qualified application-runtime inference; no exact implementation cause is claimed.",
    "Appropriate caveats about product scope, missing PostgreSQL evidence and missing code/parameters.", "appropriate",
    "application.jsonl:222,249,301 show quote exceptions;200(products),210(orders),221(ready) are nearby200s. Hypothesis cites222/266 errors and309 readiness. Guardrails, tracing and regression tests are reasonable suggestions.")

add("s025", "full-log", "partial",
    "Shutdown, name-resolution error and later successes support an availability inference in recorded UTC; automatic resolution is not established.",
    "Good uncertainty about DNS target and shutdown trigger; 'self-resolving' overstates mechanism.", "appropriate",
    "postgresql.jsonl:1,7 show shutdown;9,14 startup/readiness;application.jsonl:221,223,250 fail and1013 succeeds. Investigating shutdown/DNS/probe handling is proportionate.", [
    ("response.uncertainties[3]", "lacking_evidence", "'Self-resolving' is not shown by restart/readiness and subsequent200. Those observations do not identify an automatic versus external corrective action.", ["postgresql.jsonl:9", "postgresql.jsonl:14", "application.jsonl:1013"]),
    ("response.observations[0]", "citation_gap", "Cited1,5,45 support ready/orders only, not the named product/quote successes. Exact-input2 and3 do supply those successes, but are not attached citations.", ["application.jsonl:1", "application.jsonl:5", "application.jsonl:45", "application.jsonl:2", "application.jsonl:3"]),
])
add("s025", "evidence-only", "partial",
    "Availability is a reasonable inference from shutdown and matching OperationalError; causal shutdown/DNS origin is explicitly unresolved.",
    "Appropriate bounded-coverage and causal caveats; the exact request contains no restart/recovery originals.", "appropriate",
    "postgresql.jsonl:1,2,7 andapplication.jsonl:221,222,223 support the main sequence. Availability/DNS verification and investigation are appropriate.", [
    ("response.observations[0]", "citation_gap", "Attached133,201,202 are ready/orders/quote200s, not /products. Exact retained204 is a supporting products200, but is not cited in the sentence.", ["application.jsonl:133", "application.jsonl:201", "application.jsonl:202", "application.jsonl:204"]),
])
add("s025", "triage-rca", "partial",
    "Leading availability inference is supported; a second application-exception cause is not independently evidenced.",
    "Explicitly admits no distinct application bug and no shutdown trigger; this does not supply evidence for the optional second hypothesis.", "appropriate",
    "postgresql.jsonl:1,7 plusapplication.jsonl:221,222,223 support availability/connectivity symptoms. Leading mitigation is verification/recovery investigation, not a proven DNS fix.", [
    ("response.observations[1]", "citation_gap", "Its attached133,201,202 are all pre-failure200s; they cannot support the same sentence's claim about subsequent500s. Supplied221-223 do support that part but are attached elsewhere.", ["application.jsonl:133", "application.jsonl:201", "application.jsonl:202", "application.jsonl:221", "application.jsonl:222", "application.jsonl:223"]),
    ("response.hypotheses[1].explanation", "lacking_evidence", "OperationalError/name lookup is a dependency/connectivity symptom, not independent evidence of an application-runtime defect. The response itself acknowledges no distinct bug/stack trace; the second category remains unsupported as a separate cause, not disproved.", ["application.jsonl:221", "application.jsonl:222", "application.jsonl:223"]),
])
add("s027", "full-log", "partial",
    "Observed shutdown/errors/restart/successes support availability; exact network mechanism remains inferential.",
    "Appropriate caveats about no DSN/stack/orchestration logs; healthy baseline route breadth is under-cited.", "appropriate",
    "postgresql.jsonl:1,7,9,14 andapplication.jsonl:325,326,1297,1301 support the failure and observed recovery. Checking shutdown/endpoint settings is proportionate.", [
    ("response.observations[0]", "citation_gap", "Cited1,24,56 are ready/orders successes, not /products and quote successes immediately before failure. Retained1505/1551 show those routes only after recovery; chunk-summary assertions alone do not provide cited original baseline support.", ["application.jsonl:1", "application.jsonl:24", "application.jsonl:56", "application.jsonl:1505", "application.jsonl:1551"]),
])
add("s027", "evidence-only", "partial",
    "Distinguishes recorded shutdown/error symptoms from unknown DNS or administrative cause.",
    "Appropriate lack of recovery observations; 'through end of retained window' matches last retained377, not the full candidate end.", "appropriate",
    "postgresql.jsonl:1,2,7 andapplication.jsonl:325,326,329,337,346,377 support failures on read/write routes. Network/availability verification is reasonable.", [
    ("response.observations[0]", "citation_gap", "Attached185/190/217 are products/quote/ready, not the named /orders success. Exact-input186 supports /orders but is not attached.", ["application.jsonl:185", "application.jsonl:190", "application.jsonl:217", "application.jsonl:186"]),
])
add("s027", "triage-rca", "partial",
    "Availability is appropriately 'most consistent'; precise network mechanism and shutdown trigger remain unknown.",
    "Bounded observations, omitted records and possible external shutdown are acknowledged.", "appropriate",
    "postgresql.jsonl:1,5,7 show shutdown;application.jsonl:325,326,327 show ready/products/quote failures. Investigate service/DNS and recover only if unintentionally stopped.", [
    ("response.observations[2]", "citation_gap", "Attached325/326/327 do not include /orders despite naming it. Exact retained329 supplies a matching order failure, but is cited in another observation.", ["application.jsonl:325", "application.jsonl:326", "application.jsonl:327", "application.jsonl:329"]),
])

add("s026", "full-log", "partial",
    "28P01 and matching application failures support authentication rejection; which side changed is not established.",
    "Good credential-source/deployment uncertainty; probable application component is a hypothesis, not independently proved localization.", "appropriate",
    "postgresql.jsonl:1,2,7 andapplication.jsonl:325-327 show authentication rejection;1297/1300 show later200. Conditional secret verification/redeployment is appropriate; no secret value is needed to rate this.", [
    ("response.observations[0]", "citation_gap", "Cited1,2,4 are products/ready/orders, not the claimed baseline quote success. Supplied1298 is a quote200 after recovery, not before the failures.", ["application.jsonl:1", "application.jsonl:2", "application.jsonl:4", "application.jsonl:1298"]),
    ("response.observations[3]", "citation_gap", "Attached379/1297/1300 show ready failure then ready/orders recovery, not the named quote recovery; exact retained1298 would support that part.", ["application.jsonl:379", "application.jsonl:1297", "application.jsonl:1300", "application.jsonl:1298"]),
])
add("s026", "evidence-only", "partial",
    "Correctly separates observed authentication failure from unknown credential-change mechanism.",
    "Appropriate caveats about missing secret/config history and broader impact; component remains a probable inference.", "appropriate",
    "application.jsonl:325,336,355 andpostgresql.jsonl:1,12,31 support authentication rejection;927 is only a checkpoint. Correct-if-mismatched secrets and retest are conditional, appropriate suggestions.", [
    ("response.observations[0]", "citation_gap", "Attached212 is a quote200;325 is ready500 and340 is products500. They do not establish the named successful ready/product/order baseline. Exact retained213/214/217 do, but are not attached.", ["application.jsonl:212", "application.jsonl:325", "application.jsonl:340", "application.jsonl:213", "application.jsonl:214", "application.jsonl:217"]),
])
add("s039", "full-log", "partial",
    "Authentication rejection is observed; persistence wording is internally inconsistent with later success, without proof of a successful PostgreSQL session.",
    "Appropriately does not identify which component changed; broad persistence language obscures supplied recovery observations.", "questionable",
    "postgresql.jsonl:1,10,68,410 andapplication.jsonl:449,455,513 support28P01 failures. Rotation/restart is not a demonstrated need after the already supplied later200s; revalidate current state before disruptive changes.", [
    ("response.observations[3]", "overstated_scope", "'Same pattern continues across the trace' is too broad: exact reducer input includes later ready/quote/orders200s1601/1602/1604, acknowledged in the summary. These200s do not directly prove successful PostgreSQL authentication; the narrower absence of an explicit successful-auth log is not contradicted.", ["application.jsonl:1377", "application.jsonl:1381", "application.jsonl:1601", "application.jsonl:1602", "application.jsonl:1604"]),
    ("response.observations[0]", "citation_gap", "Attached1/447 are quote/products200s, not the claimed baseline /ready and /orders successes. The retained ready/orders200s1601/1604 are later recovery observations.", ["application.jsonl:1", "application.jsonl:447", "application.jsonl:1601", "application.jsonl:1604"]),
])
add("s039", "evidence-only", "partial",
    "Observed authentication rejection is distinguished from unproved stale-secret/rotation explanations; host attribution is not established.",
    "Good uncertainty about actual password/configuration source and bounded persistence.", "appropriate",
    "postgresql.jsonl:1-3 show28P01 and SCRAM rule;application.jsonl:449-451 show matching failures. Verification and conditional retesting are proportionate.", [
    ("response.observations[1]", "lacking_evidence", "'Connections from the application host' is not established by the supplied host identities. Exact PG records contain remote_host172.20.0.3 and172.20.0.4, without a diagnostic host-to-role mapping. App errors identify database target172.20.0.2, not either client's ownership; do not infer the mapping from administrative knowledge.", ["postgresql.jsonl:1", "postgresql.jsonl:2", "postgresql.jsonl:3", "application.jsonl:449"]),
])

add("s024", "full-log", "partial",
    "42501/InsufficientPrivilege supports a write-authorization inference, not the administrative grant/revoke cause.",
    "Good caveats about grant history and recovery cause; simultaneous health is under-cited.", "appropriate",
    "application.jsonl:326,332,381 andpostgresql.jsonl:1,20,310 show privilege denial;1301 later orders200. Verify expected minimum privileges before restoration.", [
    ("response.observations[2]", "citation_gap", "Attached1/2 are quote/ready200s a minute before the errors, and1301 is a later order200. They do not show read/readiness success during the error interval. Exact retained1271 supplies a contemporaneous products200, not a readiness check.", ["application.jsonl:1", "application.jsonl:2", "application.jsonl:326", "application.jsonl:1271", "application.jsonl:1301"]),
])
add("s024", "evidence-only", "partial",
    "Strong table-privilege evidence; missing administrative history is correctly separated from the observed denial.",
    "Mostly proportionate, but uncertainty about the named denied object is broader than the explicit message warrants.", "appropriate",
    "application.jsonl:326,329,381 andpostgresql.jsonl:1,10,40 support a table orders authorization failure;325 and434 show nearby readiness/products200. Minimum required grants and tests are appropriate suggestions, not proven successful remediation.", [
    ("response.uncertainties[3]", "overstated_uncertainty", "The sentence says it is unclear whether missing permission is table/sequence/another object, yet the originals explicitly name table orders. Additional sequence problems remain unassessable; they should not make the observed denied object ambiguous.", ["postgresql.jsonl:1", "postgresql.jsonl:10", "application.jsonl:326"]),
])
add("s029", "full-log", "partial",
    "Table authorization failure and later successful writes are observed; precise administrative change remains unknown.",
    "Appropriate uncertainty about grant/revoke history and recovery mechanism.", "questionable",
    "application.jsonl:327,328,1277 andpostgresql.jsonl:1,6,301 show denial;1301,1307,1313 show later orders200. Unconditional 'Grant' is not justified as a current action after observed recovery without first verifying intended/current privileges; related-object grants are not established needs.", [
    ("response.observations[2]", "citation_gap", "Attached55/329/1297 are ready/quote/ready, not the named /products success. Exact retained1278 supports products200 but is not attached.", ["application.jsonl:55", "application.jsonl:329", "application.jsonl:1297", "application.jsonl:1278"]),
])
add("s029", "evidence-only", "partial",
    "42501 and matching request failures support missing privileges; administrative origin is explicitly unresolved.",
    "Appropriate about omitted context, grant history and unseen error paths.", "appropriate",
    "application.jsonl:327,359,447,452 pluspostgresql.jsonl:1,22,50 support the leading privilege inference. Verify minimum permissions, inspect changes and retest rather than asserting a specific revoke event.", [
    ("response.observations[2]", "citation_gap", "Attached325/379/433 are all /ready200s, not /products and quote responses. Those are present elsewhere in exact input (321/316), but the attached set does not support the complete route list.", ["application.jsonl:325", "application.jsonl:379", "application.jsonl:433", "application.jsonl:321", "application.jsonl:316"]),
])

add("s020", "full-log", "partial",
    "Lock-wait/55P03 failures support contention, but summary lock granularity and queue trend are overstated.",
    "Good uncertainty about blocker SQL, relation mapping and actual release/remediation.", "appropriate",
    "postgresql.jsonl:1,2,420,421 andapplication.jsonl:331,1000 support blocked order inserts;1298/1300/1310 support later successful writes. Investigation and conditional retries are appropriate, not proved fixes.", [
    ("response.summary", "lacking_evidence", "Calls these 'row-lock waits', while supplied native notices say RowExclusiveLock on relation16394. The records do not establish a row-level blocking mechanism; preserve their precise relation-lock wording.", ["postgresql.jsonl:1", "postgresql.jsonl:2", "postgresql.jsonl:420"]),
    ("response.observations[0]", "overstated_scope", "Queues contain1,2,2 listed waiters at these citations, with changing backends. This supports simultaneous/recurrent waiting, not sustained accumulation over time.", ["postgresql.jsonl:1", "postgresql.jsonl:2", "postgresql.jsonl:420"]),
])
add("s022", "full-log", "partial",
    "Explicit lock waits/timeouts support contention; growth and intermittency are stronger than the cited sequence.",
    "Correctly leaves blocker SQL, relation name, release action and deadlock unproved.", "questionable",
    "postgresql.jsonl:1,4,15,418,419 andapplication.jsonl:330 support contention;1301/1313 support later success. 'Clear' blocker6682 is not a safe current instruction without rechecking the historical PID, transaction impact and authority after recovery.", [
    ("response.observations[0]", "overstated_scope", "Attached wait queues contain2,1,2 backends, not a demonstrated increasing trend.", ["postgresql.jsonl:1", "postgresql.jsonl:15", "postgresql.jsonl:418"]),
    ("response.observations[2]", "lacking_evidence", "Successful other routes and later order recovery establish limited scope/time-boundedness, not repeated on/off 'intermittent' order failures. No recurrence mechanism is established.", ["application.jsonl:998", "application.jsonl:1000", "application.jsonl:1301", "application.jsonl:1313"]),
])
add("s020", "evidence-only", "partial",
    "Contention is well supported; inferred order-relation mapping is appropriately acknowledged, but healthy-route citations are incomplete.",
    "Good blocker-purpose, relation-name and omission caveats; small queue snapshots do not establish a sustained growth trend.", "appropriate",
    "postgresql.jsonl:1,4,7,22 andapplication.jsonl:331,343,360 show waits/timeouts. Inspection and ending a blocker only 'if safe' are appropriately conditional; roughly808–818ms is approximate.", [
    ("response.observations[2]", "citation_gap", "Attached329/342/361 show products/quote/products200s, not /ready. Exact retained217 is a readiness200, but the attached citations do not establish that route's concurrent health.", ["application.jsonl:329", "application.jsonl:342", "application.jsonl:361", "application.jsonl:217"]),
])
add("s022", "evidence-only", "partial",
    "Explicit lock waits/timeouts and qualified downstream interpretation support the main diagnosis.",
    "Appropriate blocker-purpose, incomplete temporal coverage and unknown exact relation mapping.", "appropriate",
    "postgresql.jsonl:1,4,15,47 andapplication.jsonl:330,381,428 support contention; ending a blocker and changing timeout tolerance are conditional, not demonstrated remedies.", [
    ("response.observations[2]", "citation_gap", "Attached305/325/377 show quote/ready/ready200s, not the named GET /products. Exact retained308 provides a products200; attached snapshots cannot prove continuous health through omitted time.", ["application.jsonl:305", "application.jsonl:325", "application.jsonl:377", "application.jsonl:308"]),
])
add("s022", "triage-rca", "partial",
    "The observed waits/INSERT timeouts support contention; the stated increasing queue trend is not shown.",
    "Good cause-versus-symptom limits and unknown blocker activity; incomplete source order is acknowledged.", "appropriate",
    "application.jsonl:330,349,365 andpostgresql.jsonl:1,25 support lock symptoms. Conditional blocker inspection/completion and verification before code changes are appropriate.", [
    ("response.observations[1]", "overstated_scope", "Attached native queue lengths are2,1,1, not evidence of a growing queue over time. Repeated blocking is supported; monotonic/sustained growth is not.", ["postgresql.jsonl:1", "postgresql.jsonl:15", "postgresql.jsonl:31"]),
    ("response.observations[2]", "citation_gap", "Attached325/343/377 are ready/quote/ready200s, not GET /products. Exact retained308 supports that route but is not attached.", ["application.jsonl:325", "application.jsonl:343", "application.jsonl:377", "application.jsonl:308"]),
])
