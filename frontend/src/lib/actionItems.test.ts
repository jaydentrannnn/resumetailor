import { describe, expect, it } from "vitest";
import type { ActionItem } from "../api";
import { actionTone, dueLabel, newActionNotifications } from "./actionItems";

const item = (over: Partial<ActionItem> = {}): ActionItem => ({
  id: "a",
  kind: "assessment",
  state: "open",
  company: "Acme",
  role: "Data Engineer Intern",
  app_id: "acme",
  subject: "Assessment",
  from_domain: "acme.com",
  received_on: "2026-11-12",
  due_on: "2026-11-15",
  due_stated: true,
  days_left: 3,
  mail_ids: ["a"],
  ...over,
});

describe("action items", () => {
  it("says when it is due and whether the date was stated", () => {
    expect(dueLabel(item())).toBe("Due in 3 days");
    expect(dueLabel(item({ days_left: 0, due_stated: false }))).toBe(
      "Due today (no deadline stated)",
    );
    expect(dueLabel(item({ days_left: 1 }))).toBe("Due tomorrow");
    expect(dueLabel(item({ state: "overdue", days_left: -2 }))).toBe("Overdue by 2 days");
    expect(dueLabel(item({ state: "expired" }))).toMatch(/^Expired/);
  });

  it("needs attention when due within a day or overdue", () => {
    expect(actionTone(item())).toBe("ready");
    expect(actionTone(item({ days_left: 1 }))).toBe("attention");
    expect(actionTone(item({ state: "overdue", days_left: -1 }))).toBe("attention");
    expect(actionTone(item({ state: "expired" }))).toBe("muted");
  });

  it("notifies only about items new since the last poll", () => {
    expect(newActionNotifications(null, [item()])).toEqual([]);
    expect(newActionNotifications(["a"], [item()])).toEqual([]);
    expect(newActionNotifications([], [item(), item({ id: "b", state: "expired" })])).toEqual([
      "Assessment from Acme: due in 3 days",
    ]);
  });
});
