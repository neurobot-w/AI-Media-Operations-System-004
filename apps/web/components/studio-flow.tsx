import type { ReactNode } from "react";

export type FlowState = "todo" | "active" | "done";

/**
 * The shared three-step layout for the visual, audio and video studios: a header that
 * says where the work stands, then numbered steps the user walks top to bottom.
 */
export function StudioFlow({
  eyebrow,
  title,
  status,
  tone = "idle",
  children,
}: {
  eyebrow: string;
  title: string;
  status: ReactNode;
  tone?: "idle" | "working" | "ready" | "done" | "failed";
  children: ReactNode;
}) {
  return (
    <section className="flow">
      <header className="flow-head">
        <div>
          <span className="flow-eyebrow">{eyebrow}</span>
          <h2>{title}</h2>
        </div>
        <p className={`flow-status flow-status-${tone}`}>
          <i aria-hidden="true" />
          {status}
        </p>
      </header>
      <ol className="flow-steps">{children}</ol>
    </section>
  );
}

export function FlowStep({
  number,
  title,
  hint,
  state,
  children,
}: {
  number: number;
  title: string;
  hint?: string;
  state: FlowState;
  children: ReactNode;
}) {
  return (
    <li className={`flow-step flow-step-${state}`}>
      <div className="flow-rail" aria-hidden="true">
        <span>{state === "done" ? "✓" : String(number).padStart(2, "0")}</span>
      </div>
      <div className="flow-body">
        <h3>{title}</h3>
        {hint ? <p className="flow-hint">{hint}</p> : null}
        {children}
      </div>
    </li>
  );
}

export function FlowNotes({ notes }: { notes: string[] }) {
  if (!notes.length) return null;
  return (
    <ul className="flow-notes">
      {notes.slice(0, 10).map((note) => (
        <li key={note}>{note}</li>
      ))}
    </ul>
  );
}
