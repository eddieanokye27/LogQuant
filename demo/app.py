"""LogQuant: one local page, saved JSON only. Launch from the repository root."""
from pathlib import Path
import sys

import altair as alt
import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from demo.artifacts import MODES, Store, Unavailable, utc
from demo.study import study_summary
from demo.final_results import saved_summary

ERRORS = (ValueError, KeyError, OSError, TypeError, IndexError)
st.set_page_config(page_title="LogQuant · Evidence lab", page_icon="◈", layout="wide")
st.markdown("""
<style>
:root { color-scheme: light; }
.stApp { background:#f5f6f2; color:#243a32; }
.stMainBlockContainer { max-width:1360px; padding:2.5rem 3rem 3rem; }
header[data-testid="stHeader"] { background:transparent; }
[data-testid="stToolbar"] { display:none!important; }
h1,h2,h3 { color:#183e32; letter-spacing:-.035em; }
h1 { font-family:Georgia,serif!important; font-size:4.1rem!important;
     font-weight:500!important; line-height:1.06!important; margin:.7rem 0!important; }
h2 { font-size:1.9rem!important; font-weight:600!important; }
h3 { font-size:1.18rem!important; }
p,li { line-height:1.6; }
.mast { display:flex;justify-content:space-between;align-items:center;border-bottom:1px solid #d9e1d7;padding-bottom:20px; }
.brand { font-size:20px;font-weight:750;letter-spacing:-.5px; }
.brand b { display:inline-block;background:#174d3c;color:#e0f0c9;padding:8px 10px;border-radius:9px;margin-right:10px;font-size:15px; }
.pill { font-size:11px;letter-spacing:.09em;text-transform:uppercase;border:1px solid #cddbc9;background:#edf3e7;padding:7px 12px;border-radius:30px; }
.intro { max-width:670px;color:#627169;font-size:17px;margin:16px 0 32px; }
.eyebrow { font-size:11px;letter-spacing:.16em;color:#68816d;font-weight:700;text-transform:uppercase;margin-top:12px; }
.threshold { border:1px solid #e0d5ad;background:#faf6e8;border-radius:12px;padding:17px 21px;margin:10px 0 22px; }
.threshold strong { display:block;color:#67502b;font-size:18px;margin-bottom:4px; }
.threshold span { color:#796b50;font-size:13px; }
.st-key-research,.st-key-synthetic { background:#fff;border:1px solid #dce3da;border-radius:18px;padding:24px 28px;margin-bottom:26px;box-shadow:0 3px 14px #183e3205; }
.st-key-synthetic { border-top:4px solid #8c9dc5; }
[data-testid="stMetric"] { background:#f5f7f2;border-radius:11px;padding:12px 16px;border:1px solid #e8ede4; }
[data-testid="stMetricValue"] { font-size:1.7rem!important;color:#234f40; }
[data-testid="stMetricLabel"] { color:#718076; }
[data-testid="stCaptionContainer"] { color:#67786c; }
div[data-testid="stCode"] { border:1px solid #e3e8e1;border-radius:10px; }
button[data-baseweb="tab"] { font-weight:600; }
.stepbar { display:flex;gap:12px;align-items:center;font-size:13px;color:#596c80;padding:14px 0 18px; }
.stepbar b { border:1px solid #dbe3ec;border-radius:8px;padding:8px 13px;background:#f5f7fb; }
.foot { color:#7a887c;font-size:12px;padding:10px 0 20px;border-top:1px solid #dde4d9; }
@media(max-width:720px) { .stMainBlockContainer{padding:1rem;} h1{font-size:2.7rem!important;} .st-key-research,.st-key-synthetic{padding:16px;} .mast{gap:10px;} .pill{font-size:9px;padding:6px 8px;} .stepbar{flex-wrap:wrap;} }
</style>
""", unsafe_allow_html=True)


def unavailable(label: str, exc: Exception) -> None:
    st.error(f"{label} unavailable — {exc}")


def record_table(records: list[dict]) -> pd.DataFrame:
    return pd.DataFrame([{
        "Citation": r["line_id"], "UTC": r["timestamp"], "Service": r["service"],
        "Severity": r["severity"], "Message": r["message"], "SQLSTATE": r.get("sqlstate"),
        "Exception": r.get("exception_type"),
    } for r in records])


def raw_record(record: dict) -> None:
    st.caption(f"{record['source']} · physical line {record['line_number']} · {record['severity']}")
    st.code(record["raw_text"], language="json", wrap_lines=True)
    with st.expander("All parsed fields · original evidence"):
        st.json(record, expanded=False)


def chart(rows: list[dict], selected: dict, color: str) -> alt.LayerChart:
    values = [{"UTC": utc(r["start"]), "Score": r["anomaly_score"],
               "Coverage": "Unknown edge" if r["coverage_unknown"] else "Interior",
               "Window": r["window_id"]} for r in rows]
    frame = pd.DataFrame(values)
    observed = [r["Score"] for r in values if r["Score"] is not None]
    scale = alt.Scale(domain=[max(0, min(observed)-.025), max(observed)+.025]) if observed else alt.Scale(zero=False)
    base = alt.Chart(frame).encode(
        x=alt.X("UTC:T", title="Recorded UTC · window start", axis=alt.Axis(format="%H:%M:%S", labelAngle=0, tickCount=5)),
        y=alt.Y("Score:Q", title="Anomaly score", scale=scale),
        tooltip=[alt.Tooltip("UTC:T", format="%H:%M:%S"), alt.Tooltip("Score:Q", format=".6f"), "Coverage:N"])
    band = alt.Chart(pd.DataFrame([{"a": utc(selected["start"]), "b": utc(selected["end"])}])).mark_rect(
        color="#b9d7bc", opacity=.22).encode(x="a:T", x2="b:T")
    points = base.mark_point(filled=True, size=70).encode(
        color=alt.condition(alt.datum.Coverage == "Interior", alt.value(color), alt.value("#b0b8b2")))
    return (band + base.mark_line(color=color, strokeWidth=2.4) + points).properties(height=205).configure_view(
        strokeWidth=0).configure_axis(gridColor="#e9eee7", labelColor="#6c7c71", titleColor="#6c7c71", titleFontWeight="normal")


def research(store: Store) -> None:
    with st.container(key="research"):
        st.markdown('<div class="eyebrow">01 / Research detector explorer</div>', unsafe_allow_html=True)
        st.header("Explore the detector.", anchor="research")
        st.markdown("Historical TF-IDF/Isolation Forest scores and original saved development evidence.")
        calibrations = {}
        for mode in MODES:
            try:
                calibrations[mode] = store.calibration(mode)
            except ERRORS as exc:
                unavailable(f"{mode} calibration", exc)
        st.markdown('<div class="threshold"><strong>No calibrated threshold · historical ML models</strong><span>These two saved score views create no alerts and do not apply the newly qualified error-fraction rule.</span></div>', unsafe_allow_html=True)
        if len(calibrations)!=len(MODES):
            st.markdown("Some calibration artifacts are unavailable; no replacement outcome is inferred.")
        with st.expander("Calibration outcomes & declared objective"):
            st.write("Declared objective: detect at least 8 of 10 faulty development runs (recall ≥0.8), with zero healthy candidates.")
            table = []
            for mode, data in calibrations.items():
                trials = [t for t in data["trials"] if t["healthy_candidates"] == 0]
                best = max((len(t["detected_faulty_runs"]) for t in trials), default=0)
                table.append({"Version": mode, "Outcome": "Unsuccessful", "Threshold": "None",
                              "Saved trials": len(data["trials"]), "Zero-healthy frontier": f"{best}/10"})
            st.dataframe(pd.DataFrame(table), hide_index=True, width="stretch")
            st.caption("The zero-healthy frontier is a development search finding, not an adopted policy or held-out performance. No descriptive frontier cutoff is applied here.")
        pick, view = st.columns([3, 2], gap="large")
        ids = list(store.runs)
        labels = {rid: f"{i+1:02} / 13 · {rid[:10]}…{rid[-4:]}" for i, rid in enumerate(ids)}
        with pick:
            run_id = st.selectbox("Development run", ids, index=3, format_func=labels.get, key="development_run")
        with view:
            visible = st.radio("Score views", ["Both versions", "Baseline", "Linear TF"], horizontal=True, key="score_view")
        try:
            run = store.research(run_id)
        except ERRORS as exc:
            unavailable("Research artifacts", exc)
            return
        st.caption(f"Run {run_id} · development only · timing alignment: {run.timing}")
        a, b, c, d = st.columns(4)
        a.metric("Original records", f"{len(run.records):,}")
        b.metric("30-second windows", len(run.windows))
        c.metric("Eligible interiors", sum(not r["coverage_unknown"] for r in run.scores["Baseline"]))
        d.metric("Unknown edge windows", sum(r["coverage_unknown"] for r in run.scores["Baseline"]))
        key = f"window-{run_id}"
        selected_id = st.session_state.get(key, run.windows[min(1, len(run.windows)-1)]["window_id"])
        selected = next(w for w in run.windows if w["window_id"] == selected_id)
        modes = list(MODES) if visible == "Both versions" else [visible]
        cols = st.columns(len(modes), gap="large")
        for col, mode in zip(cols, modes):
            with col:
                st.subheader("Baseline · logarithmic TF" if mode == "Baseline" else "Comparison · linear TF")
                st.altair_chart(chart(run.scores[mode], selected, "#286b59" if mode == "Baseline" else "#9a7947"),
                                width="stretch", key=f"plot-{mode}")
        st.caption("Higher = more unusual within that fitted model. Separate plot scales; scores are not comparable probabilities. Grey points: unknown edge coverage. Shading: the window you are inspecting, not an alert.")
        by_id = {w["window_id"]: w for w in run.windows}
        window_id = st.select_slider("Inspect a 30-second window", list(by_id), value=run.windows[min(1, len(run.windows)-1)]["window_id"],
            format_func=lambda value: f"{by_id[value]['start'][11:19]} – {by_id[value]['end'][11:19]} UTC"
            + (" · unknown edge coverage" if by_id[value]['first_observed_bucket'] or by_id[value]['last_observed_bucket'] else " · interior"), key=key)
        linked = run.linked(window_id)
        st.markdown(f"**Original linked records · {len(linked)}**")
        st.caption("Half-open recorded-UTC interval [start, end). Collection start/end and exterior silence cannot be inferred. Timing alignment remains unassessable.")
        if linked:
            st.dataframe(record_table(linked), hide_index=True, height=245, width="stretch")
            lookup = {r["line_id"]: r for r in linked}
            with st.expander("Inspect an original record"):
                record_id = st.selectbox("Original record citation", list(lookup), key=f"research-record-{window_id}")
                raw_record(lookup[record_id])
        else:
            st.info("Empty observed-event window. No original records are linked; this does not establish healthy behavior.")


def focus_citation(value: str) -> None:
    st.session_state["synthetic_record"] = value


def cited(text: str, citations: list[dict], prefix: str) -> None:
    st.write(text)
    cols = st.columns(min(len(citations), 3))
    for i, citation in enumerate(citations):
        with cols[i % len(cols)]:
            st.button(citation["line_id"], key=f"cite-{prefix}-{i}", type="tertiary",
                      help=f"Inspect {citation['run_id']} / {citation['line_id']}",
                      on_click=focus_citation, args=(citation["line_id"],))


def uncertainties(response: dict, key: str) -> None:
    with st.expander("Uncertainty & evidence limitations", expanded=True):
        for text in response["uncertainties"] + response["evidence_limitations"]:
            st.write("• " + text)


def synthetic(store: Store) -> None:
    with st.container(key="synthetic"):
        st.markdown('<div class="eyebrow">02 / Independent synthetic walkthrough</div>', unsafe_allow_html=True)
        st.header("Follow the evidence.", anchor="synthetic")
        st.write("A manually constructed candidate, bounded original logs and saved Triage → RCA responses.")
        st.info("Synthetic example · manual candidate · independent of the research run above. This page makes no LLM calls.")
        mode = st.radio("Saved response source", ["Saved live smoke", "Mocked response"], horizontal=True, key="response_source")
        try:
            bundle = store.bundle()
        except ERRORS as exc:
            unavailable("Synthetic evidence", exc)
            return
        try:
            responses = store.responses(mode, bundle)
        except ERRORS as exc:
            unavailable("Saved responses", exc)
            return
        payload, audit = bundle["payload"], bundle["audit"]
        st.caption(f"Exact-bundle hashes and retained citations verified · run {payload['run_id']}")
        st.markdown('<div class="stepbar"><b>01 &nbsp; Original evidence</b> → <b>02 &nbsp; Triage</b> → <b>03 &nbsp; RCA</b></div>', unsafe_allow_html=True)
        evidence_col, response_col = st.columns([1.05, 1.5], gap="large")
        with evidence_col:
            st.subheader("Bounded evidence")
            st.caption(f"Manual interval {payload['candidate_start'][11:19]} – {payload['candidate_end'][11:19]} UTC · following context makes this offline evidence.")
            records = [item["record"] for item in payload["evidence"]]
            st.dataframe(record_table(records), hide_index=True, height=250, width="stretch")
            lookup = {r["line_id"]: r for r in records}
            record_id = st.selectbox("Synthetic citation inspector", list(lookup), index=1, key="synthetic_record")
            st.caption(f"Stable citation: {payload['run_id']} / {record_id}")
            raw_record(lookup[record_id])
            omitted = audit["omitted"]
            st.warning(f"Budget omissions: {omitted['before']} before · {omitted['candidate']} candidate · {omitted['after']} after. "
                       + ("Candidate evidence was omitted." if audit["candidate_evidence_omitted"] else "No candidate-period records omitted."))
            st.caption(f"Observed context extent shortfall: before {audit['before_observed_extent_shortfall_seconds']:g}s / "
                       f"after {audit['after_observed_extent_shortfall_seconds']:g}s. Observed extent does not establish continuous coverage.")
        with response_col:
            provenance = responses["provenance"]
            if mode == "Saved live smoke":
                st.caption("PREVIOUSLY RECORDED LIVE SMOKE · SYNTHETIC ONLY")
                st.write(f"{provenance['model']} · {provenance['attempts']} saved attempts")
                st.caption(f"Provider-reported tokens: {provenance['input_tokens']:,} input / {provenance['output_tokens']:,} output. "
                           f"Saved processing time: {provenance['elapsed_seconds']:.2f}s, not time-to-detect.")
            else:
                st.caption("CANNED MOCK · NO GENERATION")
                st.write("Mocked structural example. Model token usage and generation latency were not measured.")
            with st.expander("Saved response provenance"):
                st.json(provenance, expanded=False)
            triage_tab, rca_tab = st.tabs(["Triage observations", "RCA hypotheses"])
            triage, rca = responses["triage"], responses["rca"]
            with triage_tab:
                st.subheader("What the evidence says")
                for i, item in enumerate(triage["symptoms"]):
                    cited(item["text"], item["citations"], f"symptom-{i}")
                st.markdown("**Affected services**")
                for i, item in enumerate(triage["affected_services"]):
                    cited(f"{item['service']} · {item['description']}", item["citations"], f"service-{i}")
                st.markdown("**Recorded-UTC timeline**")
                for i, item in enumerate(triage["timeline"]):
                    cited(f"{item['timestamp']} · {item['description']}", item["citations"], f"timeline-{i}")
                uncertainties(triage, "triage")
            with rca_tab:
                st.subheader("Saved causal inferences")
                st.caption(f"Returned status: {rca['status']}")
                st.write(rca["summary"])
                for i, hypothesis in enumerate(rca["hypotheses"]):
                    with st.container(border=True):
                        st.markdown(f"**{hypothesis['rank']:02} · {hypothesis['category']}**")
                        st.caption(f"Probable component: {hypothesis['probable_component']}")
                        cited(hypothesis["explanation"], hypothesis["citations"], f"hypothesis-{i}")
                        if hypothesis["mitigations"]:
                            st.markdown("**Suggested mitigation · human review required**")
                            for text in hypothesis["mitigations"]:
                                st.write("• " + text)
                with st.expander("Cited observations · separate from causal inferences"):
                    for i, item in enumerate(rca["observations"]):
                        cited(item["text"], item["citations"], f"rca-observation-{i}")
                uncertainties(rca, "rca")
            st.caption("Citation membership confirms a record was supplied. It does not establish factual support, semantic correctness or diagnosis accuracy.")


def main() -> None:
    st.markdown('<div class="mast"><div class="brand">LogQuant</div></div>', unsafe_allow_html=True)
    st.markdown('<div class="intro">Saved results, original evidence, and a separate synthetic diagnostic walkthrough. This page makes no model or provider calls.</div>', unsafe_allow_html=True)
    with st.expander("Completed held-out evaluation · fixed saved outcomes", expanded=True):
        try:
            final = saved_summary(ROOT)
            st.warning("Explanation quality: human evidence-support review pending. Category correctness is not factual-support validation.")
            st.dataframe(pd.DataFrame([{
                "Workflow": r["workflow"], "Faulty top-1 / top-2": f'{r["faulty_top1"]}/10 · {r["faulty_top2"]}/10',
                "Validated / all cases": f'{r["validated"]}/13', "Calls": r["calls"],
                "Schedule USD": r["known_schedule_usd"], "Agent-phase seconds": round(r["agent_phase_seconds"], 3),
                "Healthy outcomes": str(r["healthy_outcomes"]),
            } for r in final["workflows"]]), hide_index=True, width="stretch")
            st.caption("13 held-out cases: ten faulty, three healthy; all failures retained. A2 is chunked complete-log processing; B is direct RCA; C is Triage → RCA on the same selected evidence as B. Cost uses all attempts, not an invoice. Processing excludes shared preparation and is not time-to-detect.")
            st.bar_chart(pd.DataFrame([{"Workflow": r["workflow"], "Correct / 10 faulty": r["faulty_top1"]} for r in final["workflows"]]).set_index("Workflow"))
            with st.expander("Paired cases and recorded failures · evaluation labels visible"):
                st.dataframe(pd.DataFrame(final["cases"]), hide_index=True, width="stretch")
                st.caption("s035: shared detector miss. C: four chronology rejections and one unretained citation; no repair. All physical-clock alignment flags remain unassessable.")
            st.code("results/final-study-held-out-recovery-v1/human-review/worksheet.csv", language=None)
            st.caption("Review outside this results panel to avoid revealing case labels. The demo never fills ratings. See docs/validation/2026-11-22-human-review-guide.md.")
        except ERRORS as exc:
            unavailable("Final held-out artifacts", exc)
    try:
        store = Store(ROOT)
    except ERRORS as exc:
        unavailable("Artifact manifest", exc)
        return
    with st.expander("Latest development study · saved results only", expanded=True):
        try:
            st.table(study_summary(ROOT))
            st.success("Development-qualified: generic error-fraction baseline, selected by the predeclared simplicity rule.")
            st.caption("Development only. Unchanged objective: recall ≥0.8 and zero healthy candidates. These diagnostic estimators are distinct from Isolation Forest. The held-out summary above is separate; historical plots below do not apply the selected threshold.")
        except ERRORS as exc:
            unavailable("Latest development summary", exc)
    research(store)
    synthetic(store)



if __name__ == "__main__":
    main()
