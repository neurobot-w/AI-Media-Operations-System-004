import type { ReactNode } from "react";

export type StudioStepState = "done" | "active" | "waiting" | "blocked";

export interface StudioStep {
  title: string;
  detail: ReactNode;
  state: StudioStepState;
}

const STATE_WORD: Record<StudioStepState, string> = {
  done: "Done",
  active: "Now",
  waiting: "Next",
  blocked: "Blocked",
};

/** The few steps a studio walks through, with where you are now lit up. */
export function StudioSteps({ label, steps }: { label: string; steps: StudioStep[] }) {
  return (
    <ol aria-label={label} className="studio-steps">
      {steps.map((step, index) => (
        <li className={`studio-step is-${step.state}`} key={step.title}>
          <span aria-hidden="true" className="studio-step-node">
            {String(index + 1).padStart(2, "0")}
          </span>
          <div>
            <span className="studio-step-state">{STATE_WORD[step.state]}</span>
            <strong>{step.title}</strong>
            <p>{step.detail}</p>
          </div>
        </li>
      ))}
    </ol>
  );
}

/** A bar that fills toward a target count (evidence for a script, words for a runtime). */
export function StudioMeter({
  label,
  value,
  target,
  unit,
  note,
}: {
  label: string;
  value: number;
  target: number;
  unit: string;
  note: ReactNode;
}) {
  const share = target > 0 ? Math.min(1, value / target) : 0;
  const reached = value >= target;
  return (
    <div className={`studio-meter ${reached ? "is-reached" : ""}`}>
      <div className="studio-meter-head">
        <span>{label}</span>
        <strong>
          {value} <small>/ {target} {unit}</small>
        </strong>
      </div>
      <div
        aria-label={label}
        aria-valuemax={target}
        aria-valuemin={0}
        aria-valuenow={value}
        className="studio-meter-track"
        role="meter"
      >
        <span style={{ width: `${share * 100}%` }} />
      </div>
      <p>{note}</p>
    </div>
  );
}
