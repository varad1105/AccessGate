import { expect, test, type APIRequestContext } from "@playwright/test";

const PASSWORD = process.env.SEED_PASSWORD ?? "AccessGateDemo123!";

async function loginApi(request: APIRequestContext, username: string) {
  const res = await request.post("/api/auth/login", {
    data: { username, password: PASSWORD },
  });
  expect(res.ok(), `login failed for ${username}`).toBeTruthy();
}

async function findFreeSharedDatasetId(request: APIRequestContext): Promise<string> {
  const dsRes = await request.get("/api/datasets?page_size=100");
  expect(dsRes.ok()).toBeTruthy();
  const datasets = (await dsRes.json()).items as Array<{ id: string; owners: string[] }>;
  const shared = datasets.filter((d) => d.owners.includes("anna") && d.owners.includes("ben"));

  const reqRes = await request.get("/api/requests?page_size=100");
  expect(reqRes.ok()).toBeTruthy();
  const existing = (await reqRes.json()).items as Array<{ dataset_id: string; status: string }>;
  const busy = new Set(
    existing
      .filter((r) => r.status === "pending" || r.status === "approved")
      .map((r) => r.dataset_id),
  );

  const free = shared.find((d) => !busy.has(d.id));
  if (!free) {
    throw new Error("No free anna+ben dataset available; reset DB or revoke existing test requests.");
  }
  return free.id;
}

test("two owners approving simultaneously: one succeeds, one gets ALREADY_DECIDED, consumer updates live, audit records once", async ({ browser }) => {
  const c1Ctx = await browser.newContext();
  const annaCtx = await browser.newContext();
  const benCtx = await browser.newContext();

  try {
    await loginApi(c1Ctx.request, "c1");
    await loginApi(annaCtx.request, "anna");
    await loginApi(benCtx.request, "ben");

    const datasetId = await findFreeSharedDatasetId(c1Ctx.request);
    const createRes = await c1Ctx.request.post("/api/requests", {
      data: {
        dataset_id: datasetId,
        purpose: "Playwright E2E concurrent approval conflict test",
        days: 10,
      },
    });
    expect(createRes.status()).toBe(201);
    const created = (await createRes.json()) as { id: string };

    // Open consumer's /my-requests page BEFORE the race so SSE delivers the live update
    const c1Page = await c1Ctx.newPage();
    await c1Page.goto("/my-requests");
    await expect(c1Page.getByText(datasetId).first()).toBeVisible();

    // Fire anna and ben approvals simultaneously
    const [annaRes, benRes] = await Promise.all([
      annaCtx.request.post(`/api/requests/${created.id}/approve`, {
        data: { granted_days: 5, reason: "anna e2e ok" },
      }),
      benCtx.request.post(`/api/requests/${created.id}/approve`, {
        data: { granted_days: 7, reason: "ben e2e ok" },
      }),
    ]);

    const statuses = [annaRes.status(), benRes.status()].sort();
    expect(statuses).toEqual([200, 409]);

    const loserRes = annaRes.status() === 409 ? annaRes : benRes;
    const winnerName = annaRes.status() === 200 ? "anna" : "ben";
    const loserBody = await loserRes.json();
    expect(loserBody.code).toBe("ALREADY_DECIDED");
    expect(loserBody.details.status).toBe("approved");
    expect(String(loserBody.details.decided_by_name).toLowerCase()).toContain(winnerName);

    // Consumer page updates to approved WITHOUT reload
    await expect(c1Page.getByText("approved").first()).toBeVisible({ timeout: 10_000 });

    // Audit log has EXACTLY one approved transition
    const auditRes = await annaCtx.request.get(`/api/audit?request_id=${created.id}&to_state=approved`);
    expect(auditRes.ok()).toBeTruthy();
    const auditData = await auditRes.json();
    expect(auditData.total).toBe(1);
  } finally {
    await c1Ctx.close();
    await annaCtx.close();
    await benCtx.close();
  }
});

test("approved 1-day request expires automatically when DAY_SECONDS=5", async ({ browser }) => {
  test.skip(process.env.DAY_SECONDS !== "5", "Run with DAY_SECONDS=5 to test fast expiry");

  const c1Ctx = await browser.newContext();
  const annaCtx = await browser.newContext();
  try {
    await loginApi(c1Ctx.request, "c1");
    await loginApi(annaCtx.request, "anna");

    const datasetId = await findFreeSharedDatasetId(c1Ctx.request);
    const createRes = await c1Ctx.request.post("/api/requests", {
      data: {
        dataset_id: datasetId,
        purpose: "Playwright E2E automatic 5-second expiry test",
        days: 1,
      },
    });
    expect(createRes.status()).toBe(201);
    const created = (await createRes.json()) as { id: string };

    const approveRes = await annaCtx.request.post(`/api/requests/${created.id}/approve`, {
      data: { granted_days: 1 },
    });
    expect(approveRes.status()).toBe(200);

    const c1Page = await c1Ctx.newPage();
    await c1Page.goto(`/my-requests/${created.id}`);
    await expect(c1Page.getByText("expired").first()).toBeVisible({ timeout: 15_000 });
  } finally {
    await c1Ctx.close();
    await annaCtx.close();
  }
});
