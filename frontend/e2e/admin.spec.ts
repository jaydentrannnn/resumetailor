import { expect, test, type Page } from "@playwright/test";
import { homeServer } from "./adminFixtures";

test.use({ actionTimeout: 12000 });

async function capture(page: Page, name: string) {
  const folder = process.env.ADMIN_SCREENSHOTS;
  const width = page.viewportSize()!.width;
  await page.evaluate(() => document.fonts.ready);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
    width,
  );
  if (!folder) return;
  for (const colorScheme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme });
    await expect(page.locator("html")).toHaveAttribute("data-theme", colorScheme);
    await page.screenshot({
      path: `${folder}/${name}-${width}-${colorScheme}.png`,
      fullPage: !(await page.getByRole("dialog").count()),
      // The sticky status bar would cover a row halfway down a full-page capture.
      style: "footer.sticky { position: static }",
      animations: "disabled",
    });
  }
}

for (const width of [1280, 390]) {
  test.describe(`Home server at ${width}px`, () => {
    test.use({ viewport: { width, height: 900 } });
    test("admin manages accounts, reads work once and survives an update", async ({ page }) => {
      const mock = await homeServer(page, "admin");
      const button = (name: string) => page.getByRole("button", { name, exact: true });
      const tab = (name: string) => page.getByRole("tab", { name, exact: true });
      const dialog = page.getByRole("dialog");
      const confirm = (name: string) => dialog.getByRole("button", { name, exact: true }).click();
      await page.goto("/admin");
      await expect(page.getByRole("link", { name: "Admin", exact: true })).toBeVisible();
      const mina = page.getByRole("link", { name: "Mina", exact: true });
      await expect(mina).toBeVisible();
      await capture(page, "people");
      await button("Add person").click();
      await capture(page, "add-person");
      await confirm("Cancel");
      await mina.click();
      await page.getByRole("radio", { name: "My key" }).click();
      await page.getByLabel("Monthly limit in dollars").fill("10");
      await page.getByLabel("gemini-2.5-flash").check();
      await expect(page.getByText("About 75 resumes a month")).toBeVisible();
      await button("Save permissions").click();
      await expect.poll(() => mock.member.permissions.ai).toBe("granted");
      expect(mock.member.permissions.models).toEqual(["gemini-2.5-flash"]);
      expect(mock.member.permissions.monthly_usd).toBe(10);
      await page.evaluate(() => window.scrollTo(0, 0));
      await capture(page, "person");
      await button("Make sign-in link").click();
      await expect(dialog.getByText("https://example.test/one-use")).toBeVisible();
      await expect(dialog.getByText(/private address/)).toBeVisible();
      await capture(page, "sign-in");
      await confirm("Done");
      await expect(page.getByText("https://example.test/one-use")).toHaveCount(0);
      await button("Replace laptop code").click();
      await confirm("Replace code");
      await expect(dialog.getByText("sample-code")).toBeVisible();
      await capture(page, "laptop");
      await confirm("Done");
      await button("Sign out browsers").click();
      await expect(
        dialog.getByText("They need to sign in again. The laptop app stays connected."),
      ).toBeVisible();
      await confirm("Sign out browsers");
      await expect(button("Sign out browsers")).toBeVisible();
      await button("View work").click();
      await expect(page.getByText(/Each time you open/)).toBeVisible();
      await expect(
        page.getByRole("main").getByRole("link", { name: "Resume", exact: true }),
      ).toHaveAttribute("href", /work\/resumes\/p1\/run%201\/resume.pdf$/);
      await capture(page, "work");
      expect(mock.traffic.filter((p) => p.endsWith("/work"))).toHaveLength(1);
      await button("Back to account").click();
      await button("Remove person").click();
      await expect(dialog.getByRole("button", { name: "Remove person" })).toBeDisabled();
      await capture(page, "remove");
      await dialog.getByLabel("Type Mina to confirm").fill("Mina");
      await confirm("Remove person");
      await expect(mina).toHaveCount(0);
      await tab("Server").click();
      await page.getByLabel("Jobs at once").selectOption("4");
      await expect.poll(() => mock.server.settings.jobs_at_once).toBe(4);
      await capture(page, "server");
      await button("Update").click();
      await expect(dialog.getByText(/Everyone will be interrupted/)).toBeVisible();
      await confirm("Update");
      await expect(page.getByText(/Reconnecting to the server/)).toBeVisible();
      await expect(button("Update")).toBeDisabled();
      await expect(page.getByText("Update finished")).toBeVisible();
      await button("Roll back").click();
      await expect(dialog.getByText(/could be lost/)).toBeVisible();
      await confirm("Cancel");
      await tab("My keys").click();
      await expect(button("Set Anthropic key")).toBeVisible();
      await capture(page, "keys");
      await button("Set Anthropic key").click();
      await capture(page, "set-key");
      await dialog.getByLabel("New key").fill("sample-key");
      await confirm("Save key");
      await expect(button("Replace Anthropic key")).toBeVisible();
      await expect(page.getByText("sample-key")).toHaveCount(0);
      await tab("Removed").click();
      await expect(button("Delete now")).toBeVisible();
      await capture(page, "archives");
      await button("Delete now").click();
      await confirm("Delete permanently");
      await expect(page.getByText(/No saved work/)).toBeVisible();
      await tab("Log").click();
      await expect(page.getByText("Opened work").filter({ visible: true })).toBeVisible();
      await capture(page, "log");
    });

    test("member only sees granted models and allowed settings", async ({ page }) => {
      const mock = await homeServer(page, "member");
      await page.goto("/admin");
      await expect(page.getByRole("heading", { name: "Your account" })).toBeVisible();
      await expect(page.getByRole("link", { name: "Admin", exact: true })).toHaveCount(0);
      expect(mock.traffic.some((p) => p.startsWith("/api/admin"))).toBe(false);
      await expect(page.getByText("$1.25 of $5.00")).toBeVisible();
      await expect(page.getByLabel("Provider")).toHaveCount(0);
      // Their own keys for other services, never a box for an AI provider's key.
      await expect(page.getByText(/^Brave Search API key/)).toBeVisible();
      await expect(page.getByText(/^(Gemini|OpenAI|Anthropic|Claude|Ollama).* key/i)).toHaveCount(
        0,
      );
      const model = page.getByLabel("AI for tailoring");
      await expect(model.locator("option")).toHaveText(mock.account.ai!.models);
      await model.selectOption("claude-haiku-4");
      await expect.poll(() => mock.settings().ai_models?.light.model_name).toBe("claude-haiku-4");
      await capture(page, "account");
      await page.getByRole("tab", { name: "Email", exact: true }).click();
      await expect(page.getByText("Email checks are off for your account.")).toBeVisible();
      await capture(page, "email-off");
      await page.goto("/applications/sources");
      await expect(page.getByText("Job search is off for your account.")).toBeVisible();
      await capture(page, "search-off");
      mock.account.ai = { access: "none", models: [], monthly_usd: null, used_usd: null };
      await page.goto("/settings");
      await expect(page.getByText("AI is off for your account.")).toBeVisible();
      await expect(model).toHaveCount(0);
      await capture(page, "ai-off");
      await page.getByRole("button", { name: "Sign out" }).click();
      await expect(page).toHaveURL(/signed-out$/);
    });

    test("notice gates every data request including setup", async ({ page }) => {
      const mock = await homeServer(page, "notice");
      await page.goto("/settings");
      await expect(page.getByRole("heading", { name: "Before you join" })).toBeVisible();
      await expect(page.getByText(/Backups made before then keep everything/)).toBeVisible();
      await expect(page.getByRole("button", { name: "Sign out" })).toBeVisible();
      await capture(page, "notice");
      expect(mock.traffic).toEqual(["/api/account"]);
      await page.getByRole("button", { name: "Accept and continue" }).click();
      await expect(page.getByRole("heading", { name: "Your account" })).toBeVisible();
      expect(mock.traffic[1]).toBe("/api/account/accept-notice");
    });
  });
}
