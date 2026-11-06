import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { Welcome } from "./Welcome";

const noop = () => undefined;

// Vitest runs in node here: there is no document, so WebGL is unavailable and
// the scene must be skipped entirely. Rendering both screens proves importing
// Welcome (and the lazily imported scene, which is never evaluated) is safe.
describe("Welcome without WebGL", () => {
  it("renders the guided setup flow on the flat gradient", () => {
    const html = renderToStaticMarkup(
      <Welcome configured={false} deploymentMode="single_household" onAuthenticated={noop} />,
    );
    expect(html).toContain("Set up your household");
    expect(html).toContain("This server has no household yet.");
    expect(html).toContain('aria-label="Setup progress"');
    expect(html).toContain('aria-current="step"');
    expect(html).toContain("Household name");
    expect(html).toContain(">Next<");
    // Only the first step's fields are on screen.
    expect(html).not.toContain("Confirm password");
    // Single-household servers do not ask for an identifier.
    expect(html).not.toContain("Household identifier");
    // No scene, no dark theme.
    expect(html).not.toContain("welcome-stage");
    expect(html).not.toContain("welcome--3d");
    expect(html).not.toContain("<canvas");
  });

  it("asks for the household identifier on a shared server", () => {
    const html = renderToStaticMarkup(
      <Welcome configured={false} deploymentMode="multi_household" onAuthenticated={noop} />,
    );
    expect(html).toContain("Household identifier");
    expect(html).toContain('pattern="[a-z0-9][a-z0-9-]*[a-z0-9]"');
  });

  it("renders the single-form login", () => {
    const html = renderToStaticMarkup(
      <Welcome configured deploymentMode="single_household" onAuthenticated={noop} />,
    );
    expect(html).toContain("Sign in");
    expect(html).toContain("Login name");
    expect(html).toContain('autoComplete="current-password"'.toLowerCase().replace("autocomplete", "autoComplete"));
    expect(html).not.toContain("welcome-steps");
  });

  it("keeps the medical disclaimer on every screen", () => {
    for (const configured of [true, false]) {
      const html = renderToStaticMarkup(
        <Welcome configured={configured} deploymentMode="single_household" onAuthenticated={noop} />,
      );
      expect(html).toContain("does not give medical advice, check");
      expect(html).toContain("interactions, or change a dosage.");
    }
  });
});
