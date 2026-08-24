/**
 * The settings control centre.
 *
 * Eight sections behind one manager-only surface. The shell owns section
 * selection and the single server-status fetch every read-only section reads
 * from; each section owns its own presentation.
 */

import { useCallback, useEffect, useState } from "react";
import { ApiError, api, type ServerStatus } from "./api";
import { AiProviderSection } from "./SettingsAi";
import { BackupsPanel } from "./SettingsBackups";
import {
  AboutSection,
  GeneralSection,
  HouseholdSection,
  IntegrationsSection,
  SecuritySection,
  ServerNetworkSection,
} from "./SettingsSections";
import "./settings.css";

export type SettingsSectionKey =
  | "general"
  | "network"
  | "household"
  | "ai"
  | "security"
  | "backups"
  | "integrations"
  | "about";

const SECTIONS: { key: SettingsSectionKey; label: string; icon: string; blurb: string }[] = [
  { key: "general", label: "General", icon: "◉", blurb: "Identity and deployment" },
  { key: "network", label: "Server & Network", icon: "◈", blurb: "Listening policy and reach" },
  { key: "household", label: "Household", icon: "◎", blurb: "People, pets, and records" },
  { key: "ai", label: "AI & Document Intelligence", icon: "✦", blurb: "Provider and models" },
  { key: "security", label: "Security", icon: "⛨", blurb: "Sessions and sign-in policy" },
  { key: "backups", label: "Backups & Storage", icon: "▤", blurb: "Database and durability" },
  { key: "integrations", label: "Notifications & Integrations", icon: "⇄", blurb: "Outbound services" },
  { key: "about", label: "About & Diagnostics", icon: "ⓘ", blurb: "Version and known gaps" },
];

export function Settings({ onOpenPeople }: { onOpenPeople?: () => void } = {}) {
  const [section, setSection] = useState<SettingsSectionKey>("general");
  const [status, setStatus] = useState<ServerStatus | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    void api
      .serverStatus()
      .then((next) => {
        if (!cancelled) setStatus(next);
      })
      .catch((caught) => {
        if (!cancelled) setError(messageOf(caught));
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const openPeople = useCallback(() => onOpenPeople?.(), [onOpenPeople]);
  const openAi = useCallback(() => setSection("ai"), []);

  return (
    <div className="set-shell">
      <nav className="set-nav" aria-label="Settings sections">
        {SECTIONS.map((entry) => (
          <button
            key={entry.key}
            type="button"
            className={`set-nav-item ${section === entry.key ? "active" : ""}`}
            aria-current={section === entry.key ? "page" : undefined}
            onClick={() => setSection(entry.key)}
          >
            <span className="set-nav-icon" aria-hidden="true">
              {entry.icon}
            </span>
            <span className="set-nav-text">
              <strong>{entry.label}</strong>
              <small>{entry.blurb}</small>
            </span>
          </button>
        ))}
      </nav>

      <div className="set-content">
        <div hidden={section !== "ai"}>
          <AiProviderSection />
        </div>
        {section !== "ai" &&
          (error ? (
            <p className="set-alert error" role="alert">
              {error}
            </p>
          ) : !status ? (
            <p className="set-loading">Loading server status…</p>
          ) : section === "general" ? (
            <GeneralSection status={status} />
          ) : section === "network" ? (
            <ServerNetworkSection status={status} />
          ) : section === "household" ? (
            <HouseholdSection status={status} onOpenPeople={openPeople} />
          ) : section === "security" ? (
            <SecuritySection status={status} onOpenPeople={openPeople} />
          ) : section === "backups" ? (
            <BackupsPanel status={status} />
          ) : section === "integrations" ? (
            <IntegrationsSection status={status} onOpenAi={openAi} />
          ) : (
            <AboutSection status={status} />
          ))}
      </div>
    </div>
  );
}

function messageOf(caught: unknown): string {
  if (caught instanceof ApiError) return caught.message;
  if (caught instanceof Error) return caught.message;
  return "Could not load server status.";
}
