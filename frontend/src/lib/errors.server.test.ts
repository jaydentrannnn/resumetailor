import { describe, expect, it } from "vitest";
import { ApiError, describe as describeError } from "./errors";

describe("home server refusals", () => {
  it("shows the server sentence for a signed-out or paused account", () => {
    const signedOut = new ApiError(
      "You are signed out. Open a new sign-in link to continue.",
      401,
      "auth",
    );
    expect(describeError(signedOut).detail).toBe(signedOut.message);
    expect(describeError(signedOut).title).toBe("Your session expired");
    const paused = new ApiError(
      "This account is paused. Ask whoever runs the server.",
      403,
      "paused",
    );
    expect(describeError(paused).detail).toBe(paused.message);
  });

  it("still sends a desktop back to its window", () => {
    const desktop = new ApiError("Session expired or missing. Reopen ResumeTailor.", 401, "auth");
    expect(describeError(desktop).detail).toMatch(/from its window/);
  });
});
