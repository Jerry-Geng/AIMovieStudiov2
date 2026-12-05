#!/usr/bin/env node
/**
 * Same-origin smoke for the browser entry point.
 *
 * It deliberately uses only Node's built-in fetch.  The checks exercise the
 * URL a browser opens and the Next.js /api proxy without loading or decoding
 * any generated image, video, or audio bytes.
 */

const base = process.argv[2];
if (!base) {
  console.error("usage: browser_entry_smoke.mjs http://127.0.0.1:3000");
  process.exit(2);
}

const root = new URL(base);
const timeoutMs = Number(process.env.SMOKE_TIMEOUT_MS || 8000);

async function request(path, expectedStatus = 200) {
  const url = new URL(path, root);
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const response = await fetch(url, {
      headers: { accept: "application/json, text/html" },
      signal: controller.signal,
    });
    const body = await response.text();
    if (response.status !== expectedStatus) {
      throw new Error(`${path}: expected HTTP ${expectedStatus}, got ${response.status}`);
    }
    return { response, body };
  } finally {
    clearTimeout(timeout);
  }
}

function parseJson(path, body) {
  try {
    return JSON.parse(body);
  } catch (error) {
    throw new Error(`${path}: response is not JSON (${error.message})`);
  }
}

const page = await request("/");
const contentType = page.response.headers.get("content-type") || "";
if (!contentType.includes("text/html") || !/<html[\s>]/i.test(page.body)) {
  throw new Error("/: browser entry did not return an HTML document");
}

const projectResponse = await request("/api/projects/");
const projects = parseJson("/api/projects/", projectResponse.body);
if (!Array.isArray(projects)) {
  throw new Error("/api/projects/: expected a JSON array");
}

// These are read-only endpoints and verify that the browser-facing rewrite
// reaches the backend beyond the project list.  The auth status endpoint is
// available in both single-user and authenticated deployments; optional
// repositories such as workflow templates may legitimately return 404.
for (const path of ["/api/auth/status", "/api/resource-status"]) {
  const response = await request(path);
  parseJson(path, response.body);
}

if (projects.length > 0) {
  const projectId = projects[0]?.id;
  if (typeof projectId !== "string" || !projectId) {
    throw new Error("/api/projects/: first project has no usable id");
  }
  const detailPath = `/api/projects/${encodeURIComponent(projectId)}`;
  const detail = await request(detailPath);
  const project = parseJson(detailPath, detail.body);
  if (project.id !== projectId) {
    throw new Error(`${detailPath}: returned project id does not match the list`);
  }

  const tasksPath = `/api/tasks/${encodeURIComponent(projectId)}`;
  const tasks = parseJson(tasksPath, (await request(tasksPath)).body);
  if (tasks.project_id !== projectId || !Array.isArray(tasks.tasks)) {
    throw new Error(`${tasksPath}: expected a project task response`);
  }

  const discoveryPath = `/api/discovery/${encodeURIComponent(projectId)}`;
  const discovery = parseJson(discoveryPath, (await request(discoveryPath)).body);
  if (discovery.project_id !== projectId || !Array.isArray(discovery.results)) {
    throw new Error(`${discoveryPath}: expected a project discovery response`);
  }

  for (const stage of ["script", "assets", "generate", "canvas", "timeline", "delivery"]) {
    const workspacePath = `/project/${encodeURIComponent(projectId)}?stage=${stage}`;
    const workspace = await request(workspacePath);
    const workspaceType = workspace.response.headers.get("content-type") || "";
    if (!workspaceType.includes("text/html") || !/<html[\s>]/i.test(workspace.body)) {
      throw new Error(`${workspacePath}: deep link did not return an HTML document`);
    }
  }
}

console.log(
  `Browser-entry smoke OK: html=1 api_proxy=1 projects=${projects.length}`,
);
