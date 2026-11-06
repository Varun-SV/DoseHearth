import { describe, expect, it } from "vitest";
import {
  EMPTY_DRAFT,
  LAST_SETUP_STEP,
  MINIMUM_PASSWORD_LENGTH,
  SETUP_STEPS,
  firstErrorField,
  firstInvalidStepIndex,
  passwordTooShort,
  passwordsMismatch,
  stepIsValid,
  validateStep,
  type SetupDraft,
} from "./welcomeSteps";

const complete: SetupDraft = {
  householdName: "The Riveras",
  householdSlug: "",
  displayName: "Alex Rivera",
  loginName: "alex",
  password: "correct-horse-battery",
  confirmation: "correct-horse-battery",
};

describe("setup step list", () => {
  it("walks household, you, sign-in and review in order", () => {
    expect(SETUP_STEPS.map((step) => step.id)).toEqual(["household", "you", "signin", "review"]);
    expect(LAST_SETUP_STEP).toBe(3);
  });
});

describe("household step", () => {
  it("needs a household name", () => {
    expect(validateStep("household", EMPTY_DRAFT, false)).toEqual({
      householdName: "Enter a name for your household.",
    });
    expect(validateStep("household", { ...EMPTY_DRAFT, householdName: "   " }, false)).toHaveProperty(
      "householdName",
    );
    expect(stepIsValid("household", complete, false)).toBe(true);
  });

  it("does not ask for an identifier on a single-household server", () => {
    expect(validateStep("household", { ...complete, householdSlug: "" }, false)).toEqual({});
    // Whatever is in the field is ignored when it is not being asked for.
    expect(validateStep("household", { ...complete, householdSlug: "Bad Slug!" }, false)).toEqual({});
  });

  it("requires a well-formed identifier on a shared server", () => {
    const shared = (householdSlug: string) => validateStep("household", { ...complete, householdSlug }, true);
    expect(shared("")).toHaveProperty("householdSlug", "Enter a household identifier.");
    for (const bad of ["ab", "-abc", "abc-", "ab c", "Abc", "a_b", "ab!"]) {
      expect(shared(bad), bad).toHaveProperty("householdSlug");
    }
    for (const good of ["abc", "riveras", "the-riveras-2", "a1b", "123"]) {
      expect(shared(good), good).toEqual({});
    }
  });
});

describe("you step", () => {
  it("needs a display name", () => {
    expect(validateStep("you", EMPTY_DRAFT, false)).toEqual({ displayName: "Enter your name." });
    expect(validateStep("you", { ...EMPTY_DRAFT, displayName: "  " }, false)).toHaveProperty("displayName");
    expect(validateStep("you", complete, false)).toEqual({});
  });
});

describe("sign-in step", () => {
  const signin = (patch: Partial<SetupDraft>) => validateStep("signin", { ...complete, ...patch }, false);

  it("accepts a valid set of credentials", () => {
    expect(signin({})).toEqual({});
  });

  it("requires a login name of at least three characters", () => {
    expect(signin({ loginName: "" })).toHaveProperty("loginName", "Enter a login name.");
    expect(signin({ loginName: "ab" })).toHaveProperty(
      "loginName",
      "Login name must be at least 3 characters.",
    );
    expect(signin({ loginName: "abc" })).toEqual({});
  });

  it("enforces the minimum password length of 12", () => {
    expect(MINIMUM_PASSWORD_LENGTH).toBe(12);
    const eleven = "a".repeat(11);
    const twelve = "a".repeat(12);
    expect(signin({ password: eleven, confirmation: eleven })).toHaveProperty(
      "password",
      "Password must be at least 12 characters.",
    );
    expect(signin({ password: twelve, confirmation: twelve })).toEqual({});
    expect(signin({ password: "", confirmation: "" })).toMatchObject({
      password: "Enter a password.",
      confirmation: "Confirm your password.",
    });
  });

  it("does not trim the password", () => {
    const spaces = " ".repeat(12);
    expect(signin({ password: spaces, confirmation: spaces })).toEqual({});
  });

  it("requires the confirmation to match", () => {
    expect(signin({ confirmation: "correct-horse-batter" })).toEqual({
      confirmation: "The two passwords do not match.",
    });
  });
});

describe("live password checks", () => {
  it("only flags a mismatch once something is typed in the confirmation", () => {
    expect(passwordsMismatch("secret", "")).toBe(false);
    expect(passwordsMismatch("secret", "secre")).toBe(true);
    expect(passwordsMismatch("secret", "secret")).toBe(false);
  });

  it("only flags a short password once something is typed", () => {
    expect(passwordTooShort("")).toBe(false);
    expect(passwordTooShort("a".repeat(11))).toBe(true);
    expect(passwordTooShort("a".repeat(12))).toBe(false);
  });
});

describe("whole-flow checks", () => {
  it("the review step has nothing of its own to validate", () => {
    expect(validateStep("review", EMPTY_DRAFT, true)).toEqual({});
  });

  it("finds the first step that still needs attention", () => {
    expect(firstInvalidStepIndex(complete, false)).toBe(-1);
    expect(firstInvalidStepIndex(EMPTY_DRAFT, false)).toBe(0);
    expect(firstInvalidStepIndex({ ...complete, displayName: "" }, false)).toBe(1);
    expect(firstInvalidStepIndex({ ...complete, confirmation: "nope" }, false)).toBe(2);
    // A missing identifier only matters on a shared server.
    expect(firstInvalidStepIndex(complete, true)).toBe(0);
  });

  it("picks the first failing field in form order", () => {
    const errors = validateStep("signin", { ...EMPTY_DRAFT }, false);
    expect(firstErrorField("signin", errors)).toBe("loginName");
    expect(firstErrorField("signin", { confirmation: "x" })).toBe("confirmation");
    expect(firstErrorField("you", {})).toBeNull();
  });
});
