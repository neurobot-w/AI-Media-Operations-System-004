"use client";

/* The editorial assessment of a script version: what it scored, why, where it repeats
   itself, what cannot be supported, and what each revision cycle changed. */

type Dict = Record<string, unknown>;

const text = (value: unknown, fallback = ""): string => (typeof value === "string" && value ? value : typeof value === "number" ? String(value) : fallback);
const num = (value: unknown): number => (typeof value === "number" && Number.isFinite(value) ? value : 0);
const list = (value: unknown): Dict[] => (Array.isArray(value) ? (value.filter((item) => item && typeof item === "object") as Dict[]) : []);
const strings = (value: unknown): string[] => (Array.isArray(value) ? value.filter((item): item is string => typeof item === "string") : []);
const dict = (value: unknown): Dict => (value && typeof value === "object" && !Array.isArray(value) ? (value as Dict) : {});

function jump(blockKey: string) {
  const target = document.getElementById(`block-${blockKey}`);
  if (!target) return;
  target.scrollIntoView({ behavior: "smooth", block: "center" });
  target.classList.add("script-block-flash");
  window.setTimeout(() => target.classList.remove("script-block-flash"), 2400);
}

function BlockLink({ blockKey }: { blockKey: string }) {
  if (!blockKey || blockKey === "script") return null;
  if (blockKey.startsWith("chapter:")) return <code>{blockKey.replace("chapter:", "chapter ")}</code>;
  return <button className="quality-jump" onClick={() => jump(blockKey)} type="button">{blockKey}</button>;
}

export function ScriptQuality({ quality, versionNumber }: { quality: Dict | undefined; versionNumber: number }) {
  if (!quality || !Array.isArray(quality.categories)) {
    return <p className="intel-muted">This version was written before the editorial assessment existed. Save an edit or retry the run and it will be assessed.</p>;
  }
  const approved = quality.approved === true;
  const categories = list(quality.categories);
  const critical = list(quality.critical_issues);
  const findings = list(quality.findings).filter((item) => item.severity !== "critical");
  const repetition = dict(quality.repetition);
  const narrative = dict(quality.narrative);
  const hook = dict(narrative.hook);
  const sources = dict(quality.sources);
  const runtime = dict(quality.runtime);
  const history = list(quality.history);
  const checklist = list(quality.checklist);
  const reviewer = dict(quality.reviewer);
  const groups = Array.from(new Set(checklist.map((item) => text(item.group))));
  const repeats = [
    ...list(repetition.exact_repeats).map((item) => ({ what: "Copied paragraph", line: text(item.sentence), at: text(item.block_key), first: text(item.earlier) })),
    ...list(repetition.restated_sentences).map((item) => ({ what: "Said again", line: text(item.sentence), at: text(item.block_key), first: text(item.earlier) })),
    ...list(repetition.repeated_facts).flatMap((item) => list(item.repeats).map((again) => ({ what: `${text(item.kind, "fact")} “${text(item.fact)}” explained again`, line: text(again.sentence), at: text(again.block_key), first: text(dict(item.primary).block_key) }))),
    ...list(repetition.repeated_chapter_openings).map((item) => ({ what: "Chapter opens the same way", line: text(item.sentence), at: text(item.block_key), first: text(item.earlier) })),
  ];

  return (
    <div className="quality" data-testid="script-quality">
      <div className={`quality-head ${approved ? "quality-pass" : "quality-fail"}`}>
        <div className="quality-total"><strong>{num(quality.total)}</strong><span>/ 100</span></div>
        <div className="quality-verdict">
          <b>{text(quality.status)}</b>
          <span>{text(quality.band)}</span>
          <span>Version {versionNumber} · {num(quality.revision_cycles)} of {num(quality.max_revision_cycles) || 3} automatic revision cycles used{num(quality.first_score) && num(quality.first_score) !== num(quality.total) ? ` · first draft scored ${num(quality.first_score)}` : ""}</span>
          <span>{text(reviewer.method) === "independent_model" ? "Read by the independent editor (a separate model call) and by the rules." : "Assessed by the rules only: no model was available for the independent read."}</span>
        </div>
      </div>
      {strings(quality.reasons).length ? <ul className="script-issue-list">{strings(quality.reasons).map((reason) => <li key={reason}><span>{reason}</span></li>)}</ul> : null}

      <h4 className="quality-title">Category scores</h4>
      <div className="quality-grid">
        {categories.map((category) => {
          const score = num(category.score);
          const minimum = typeof category.minimum === "number" ? category.minimum : null;
          const failed = category.passed === false;
          return (
            <div className={`quality-card ${failed ? "quality-card-fail" : ""}`} key={text(category.key)}>
              <div className="quality-card-top"><span>{text(category.name)}</span><b>{score}<i>/10</i></b></div>
              <div className="quality-bar"><span style={{ width: `${score * 10}%` }} />{minimum !== null ? <em style={{ left: `${minimum * 10}%` }} /> : null}</div>
              <small>Weight {num(category.weight)}{minimum !== null ? ` · minimum ${minimum}` : " · no minimum"}{failed ? " · below minimum" : ""}</small>
              {text(category.explanation) ? <p>{text(category.explanation)}</p> : null}
              {strings(category.weaknesses).length ? <ul>{strings(category.weaknesses).slice(0, 4).map((weakness, index) => <li key={`${text(category.key)}-${index}`}>{weakness}</li>)}</ul> : <p className="quality-clear">Nothing found against it.</p>}
            </div>
          );
        })}
      </div>

      <h4 className="quality-title">Critical issues ({critical.length})</h4>
      {critical.length ? (
        <ul className="script-issue-list">{critical.map((issue, index) => (
          <li key={`critical-${index}`}><span className="quality-tag quality-tag-critical">critical</span><span><b>{text(issue.problem)}</b>{text(issue.excerpt) ? <q>{text(issue.excerpt)}</q> : null}{text(issue.fix) ? <i>Correction: {text(issue.fix)}</i> : null}</span><BlockLink blockKey={text(issue.location)} /></li>
        ))}</ul>
      ) : <p className="quality-clear">None.</p>}

      <details className="quality-section" open={repeats.length > 0}>
        <summary>Repetition ({repeats.length})</summary>
        {repeats.length ? (
          <ul className="script-issue-list">{repeats.slice(0, 40).map((item, index) => (
            <li key={`repeat-${index}`}><span><b>{item.what}</b><q>{item.line}</q></span><span className="quality-where">in <BlockLink blockKey={item.at} /> · first said in <BlockLink blockKey={item.first} /></span></li>
          ))}</ul>
        ) : <p className="quality-clear">No fact, sentence or paragraph is told twice.</p>}
      </details>

      <details className="quality-section" open>
        <summary>Narrative</summary>
        <dl className="quality-facts">
          <dt>Premise</dt><dd>{text(narrative.premise, "Not stated.")}</dd>
          <dt>Central question</dt><dd>{text(narrative.central_question, "Not stated.")}</dd>
          <dt>Viewer promise</dt><dd>{text(narrative.viewer_promise, "Not stated.")}</dd>
          <dt>Opening hook · {num(hook.score)}/10</dt><dd>{text(hook.opening)}{strings(hook.notes).length ? <i> {strings(hook.notes).join(" ")}</i> : null}</dd>
          <dt>Weak sections</dt><dd>{strings(narrative.weak_sections).length ? strings(narrative.weak_sections).join(", ") : "Every chapter adds something new."}</dd>
          <dt>Ending</dt><dd>{strings(narrative.ending).join(" ")}</dd>
          <dt>Length</dt><dd>{num(runtime.narration_words)} words, about {num(runtime.estimated_minutes)} minutes. {text(runtime.assumption)}</dd>
        </dl>
        {list(hook.other_openings_considered).length ? (
          <>
            <p className="quality-sub">Other openings found in the script, scored the same way</p>
            <ul className="script-issue-list">{list(hook.other_openings_considered).map((item, index) => <li key={`hook-${index}`}><span className="quality-tag">{num(item.score)}/10</span><span>{text(item.text)}</span><BlockLink blockKey={text(item.block_key)} /></li>)}</ul>
          </>
        ) : null}
        <table className="quality-table">
          <thead><tr><th>Chapter</th><th>New information</th><th>Links back</th><th>Sets up next</th><th>Question it leaves</th></tr></thead>
          <tbody>{list(narrative.sections).map((section) => (
            <tr className={section.advances === false ? "quality-row-fail" : ""} key={text(section.chapter)}>
              <td>{text(section.chapter)}</td><td>{Math.round(num(section.new_information_share) * 100)}%</td><td>{section.connects_to_previous ? "yes" : "no"}</td><td>{section.sets_up_next ? "yes" : "no"}</td><td>{text(section.question_created, "—")}</td>
            </tr>
          ))}</tbody>
        </table>
      </details>

      <details className="quality-section" open={list(sources.unsupported_blocks).length + list(sources.claims_lacking_evidence).length > 0}>
        <summary>Source verification ({list(sources.unsupported_blocks).length + list(sources.claims_lacking_evidence).length})</summary>
        <p className="quality-sub">{num(sources.material_with_source)} of {num(sources.material)} material claims have a source; {num(sources.material_corroborated)} are confirmed by two independent sources. {strings(sources.limitations).join(" ")}</p>
        {Object.keys(dict(sources.counts)).length ? <p className="quality-chips">{Object.entries(dict(sources.counts)).map(([kind, count]) => <span key={kind}>{kind.replaceAll("_", " ")} · {String(count)}</span>)}</p> : null}
        {list(sources.unsupported_blocks).length ? <ul className="script-issue-list">{list(sources.unsupported_blocks).map((item, index) => <li key={`unsupported-${index}`}><span><b>{text(item.problem)}</b>{text(item.excerpt) ? <q>{text(item.excerpt)}</q> : null}</span><BlockLink blockKey={text(item.block_key)} /></li>)}</ul> : null}
        {list(sources.claims_lacking_evidence).length ? <ul className="script-issue-list">{list(sources.claims_lacking_evidence).map((item, index) => <li key={`lacking-${index}`}><span className="quality-tag">no source</span><span>{text(item.statement)}</span></li>)}</ul> : null}
        {!list(sources.unsupported_blocks).length && !list(sources.claims_lacking_evidence).length ? <p className="quality-clear">Every material statement is tied to evidence.</p> : null}
      </details>

      <details className="quality-section">
        <summary>Other notes ({findings.length})</summary>
        <ul className="script-issue-list">{findings.slice(0, 60).map((issue, index) => <li key={`finding-${index}`}><span className={`quality-tag quality-tag-${text(issue.severity)}`}>{text(issue.severity)}</span><span><b>{text(issue.problem)}</b>{text(issue.fix) ? <i>Correction: {text(issue.fix)}</i> : null}</span><BlockLink blockKey={text(issue.location)} /></li>)}</ul>
      </details>

      <details className="quality-section">
        <summary>Checklist</summary>
        {groups.map((group) => (
          <div key={group}>
            <p className="quality-sub">{group}</p>
            <ul className="quality-checklist">{checklist.filter((item) => text(item.group) === group).map((item) => <li key={text(item.item)}><span className={`quality-tag quality-tag-${text(item.status).toLowerCase()}`}>{text(item.status)}</span><span>{text(item.item)}{text(item.note) ? <i> {text(item.note)}</i> : null}</span></li>)}</ul>
          </div>
        ))}
      </details>

      <details className="quality-section" open={history.length > 0}>
        <summary>Revision history ({history.length})</summary>
        {history.length ? history.map((entry) => (
          <div className="quality-history" key={num(entry.cycle)}>
            <b>Cycle {num(entry.cycle)}: {num(entry.previous_score)} → {num(entry.new_score)}</b>
            <p className="quality-sub">Corrections made</p>
            <ul>{strings(entry.corrections).slice(0, 12).map((line, index) => <li key={`c-${index}`}>{line}</li>)}</ul>
            {strings(entry.remaining).length ? <><p className="quality-sub">Still open</p><ul>{strings(entry.remaining).slice(0, 8).map((line, index) => <li key={`r-${index}`}>{line}</li>)}</ul></> : null}
          </div>
        )) : <p className="quality-clear">{approved ? "Approved on the first assessment; nothing was revised." : "No automatic revision was made."}</p>}
      </details>
    </div>
  );
}
