/**
 * Shared building blocks for the settings control centre.
 *
 * The important one is CapabilityBadge. Every card states whether it is
 * something the manager can change, live state owned elsewhere, or a gap that
 * is not built yet — so a read-only diagnostic can never be mistaken for a
 * control, and an unimplemented feature is never dressed up as one.
 */

import type { ReactNode } from "react";
import { CAPABILITY_LABEL, type Capability } from "./settingsFormat";

export function CapabilityBadge({ capability }: { capability: Capability }) {
  return (
    <span className={`set-capability ${capability}`}>{CAPABILITY_LABEL[capability]}</span>
  );
}

export function SectionHeader({
  kicker,
  title,
  description,
  capability,
}: {
  kicker: string;
  title: string;
  description: string;
  capability?: Capability;
}) {
  return (
    <header className="set-section-head">
      <div>
        <p className="set-kicker">{kicker}</p>
        <h2>{title}</h2>
        <p className="set-section-copy">{description}</p>
      </div>
      {capability && <CapabilityBadge capability={capability} />}
    </header>
  );
}

export function SettingsCard({
  title,
  description,
  capability,
  tone,
  aside,
  children,
}: {
  title: string;
  description?: string;
  capability?: Capability;
  tone?: "warn" | "muted";
  aside?: ReactNode;
  children: ReactNode;
}) {
  const toneClass = tone ? ` ${tone}` : "";
  return (
    <section className={`set-card${toneClass}`}>
      <div className="set-card-head">
        <div>
          <h3>{title}</h3>
          {description && <p>{description}</p>}
        </div>
        <div className="set-card-aside">
          {aside}
          {capability && <CapabilityBadge capability={capability} />}
        </div>
      </div>
      {children}
    </section>
  );
}

/** A labelled read-only fact. The value is never an editable control. */
export function Fact({
  label,
  value,
  hint,
  warn,
}: {
  label: string;
  value: ReactNode;
  hint?: string;
  warn?: boolean;
}) {
  return (
    <div className={`set-fact${warn ? " warn" : ""}`}>
      <dt>{label}</dt>
      <dd>{value}</dd>
      {hint && <p className="set-fact-hint">{hint}</p>}
    </div>
  );
}

export function FactGrid({ children }: { children: ReactNode }) {
  return <dl className="set-fact-grid">{children}</dl>;
}

/**
 * How to change something this UI deliberately does not change.
 *
 * Used wherever the write path lives on the host rather than in the browser,
 * so the manager is told the real command instead of hunting for a control
 * that is intentionally absent.
 */
export function HostInstruction({
  title,
  children,
}: {
  title: string;
  children: ReactNode;
}) {
  return (
    <div className="set-host-note">
      <p className="set-host-title">{title}</p>
      {children}
    </div>
  );
}

export function NotImplementedNote({ children }: { children: ReactNode }) {
  return <p className="set-planned-note">{children}</p>;
}
