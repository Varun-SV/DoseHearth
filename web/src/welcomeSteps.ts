/**
 * Pure helpers for the guided first-run setup flow.
 *
 * Everything here is free of React and the DOM so the validation rules can be
 * unit tested. The rules intentionally mirror the constraints the single-page
 * setup form used to express with native attributes (`required`, `minLength`,
 * `pattern`), plus the password confirmation check.
 */

export const MINIMUM_PASSWORD_LENGTH = 12;
export const MINIMUM_LOGIN_NAME_LENGTH = 3;
export const MINIMUM_SLUG_LENGTH = 3;

/** Same expression the identifier inputs used as their HTML `pattern`. */
export const SLUG_PATTERN = /^[a-z0-9][a-z0-9-]*[a-z0-9]$/;

export type SetupStepId = "household" | "you" | "signin" | "review";

/** What the 3D backdrop can be told to show: a setup step, or the login form. */
export type SceneStage = SetupStepId | "login";

export interface SetupStep {
  id: SetupStepId;
  /** Short name used in the progress indicator. */
  label: string;
}

export const SETUP_STEPS: readonly SetupStep[] = [
  { id: "household", label: "Household" },
  { id: "you", label: "You" },
  { id: "signin", label: "Sign-in" },
  { id: "review", label: "Review" },
];

export const LAST_SETUP_STEP = SETUP_STEPS.length - 1;

export interface SetupDraft {
  householdName: string;
  householdSlug: string;
  displayName: string;
  loginName: string;
  password: string;
  confirmation: string;
}

export const EMPTY_DRAFT: SetupDraft = {
  householdName: "",
  householdSlug: "",
  displayName: "",
  loginName: "",
  password: "",
  confirmation: "",
};

export type SetupField = keyof SetupDraft;
export type StepErrors = Partial<Record<SetupField, string>>;

/** Which draft fields each step edits. The review step edits nothing. */
export const STEP_FIELDS: Record<SetupStepId, readonly SetupField[]> = {
  household: ["householdName", "householdSlug"],
  you: ["displayName"],
  signin: ["loginName", "password", "confirmation"],
  review: [],
};

/** Mirrors the original live check: only flag a mismatch once something is typed. */
export function passwordsMismatch(password: string, confirmation: string): boolean {
  return confirmation.length > 0 && confirmation !== password;
}

export function passwordTooShort(password: string): boolean {
  return password.length > 0 && password.length < MINIMUM_PASSWORD_LENGTH;
}

function blank(value: string): boolean {
  return value.trim().length === 0;
}

/**
 * Validate the fields of one step. An empty object means the step may advance.
 *
 * `multiHousehold` makes the household identifier mandatory, exactly as it was
 * on the single form; on a single-household server it is not asked for at all.
 */
export function validateStep(
  step: SetupStepId,
  draft: SetupDraft,
  multiHousehold: boolean,
): StepErrors {
  const errors: StepErrors = {};
  switch (step) {
    case "household": {
      if (blank(draft.householdName)) errors.householdName = "Enter a name for your household.";
      if (multiHousehold) {
        if (blank(draft.householdSlug)) {
          errors.householdSlug = "Enter a household identifier.";
        } else if (
          draft.householdSlug.length < MINIMUM_SLUG_LENGTH ||
          !SLUG_PATTERN.test(draft.householdSlug)
        ) {
          errors.householdSlug =
            "Use at least 3 lowercase letters, numbers or hyphens, starting and ending with a letter or number.";
        }
      }
      break;
    }
    case "you": {
      if (blank(draft.displayName)) errors.displayName = "Enter your name.";
      break;
    }
    case "signin": {
      if (blank(draft.loginName)) {
        errors.loginName = "Enter a login name.";
      } else if (draft.loginName.trim().length < MINIMUM_LOGIN_NAME_LENGTH) {
        errors.loginName = `Login name must be at least ${MINIMUM_LOGIN_NAME_LENGTH} characters.`;
      }
      if (draft.password.length === 0) {
        errors.password = "Enter a password.";
      } else if (passwordTooShort(draft.password)) {
        errors.password = `Password must be at least ${MINIMUM_PASSWORD_LENGTH} characters.`;
      }
      if (draft.confirmation.length === 0) {
        errors.confirmation = "Confirm your password.";
      } else if (passwordsMismatch(draft.password, draft.confirmation)) {
        errors.confirmation = "The two passwords do not match.";
      }
      break;
    }
    case "review":
      break;
  }
  return errors;
}

export function stepIsValid(step: SetupStepId, draft: SetupDraft, multiHousehold: boolean): boolean {
  return Object.keys(validateStep(step, draft, multiHousehold)).length === 0;
}

/** Index of the first step that still has a problem, or -1 when all are fine. */
export function firstInvalidStepIndex(draft: SetupDraft, multiHousehold: boolean): number {
  return SETUP_STEPS.findIndex((step) => !stepIsValid(step.id, draft, multiHousehold));
}

/** The first field of a step, in form order, that has an error. */
export function firstErrorField(step: SetupStepId, errors: StepErrors): SetupField | null {
  return STEP_FIELDS[step].find((field) => errors[field] !== undefined) ?? null;
}
