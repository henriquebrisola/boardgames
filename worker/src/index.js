/**
 * Cloudflare Worker — Proxy seguro para disparo anônimo do GitHub Actions
 * a partir do painel estático no GitHub Pages + Cron Trigger confiável a cada 4h.
 *
 * Secret obrigatório:
 *   - GH_TOKEN: Fine-grained PAT do GitHub com permissão "Actions: Read and write"
 *               apenas no repositório configurado em GITHUB_REPO.
 */

function corsHeaders(origin, allowedOrigin) {
  const allow =
    allowedOrigin === "*"
      ? "*"
      : origin && origin === allowedOrigin
        ? origin
        : allowedOrigin;
  return {
    "Access-Control-Allow-Origin": allow,
    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type",
    "Vary": "Origin",
  };
}

function jsonResponse(data, status, headers) {
  return new Response(JSON.stringify(data), {
    status,
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      "Cache-Control": "no-store",
      ...headers,
    },
  });
}

async function fetchLatestRun(env) {
  const url = `https://api.github.com/repos/${env.GITHUB_REPO}/actions/workflows/${env.GITHUB_WORKFLOW}/runs?per_page=1`;
  const resp = await fetch(url, {
    headers: {
      Authorization: `Bearer ${env.GH_TOKEN}`,
      Accept: "application/vnd.github+json",
      "User-Agent": "boardgames-refresh-worker",
      "X-GitHub-Api-Version": "2022-11-28",
    },
  });
  if (!resp.ok) {
    return { errorStatus: resp.status, run: null };
  }
  const data = await resp.json();
  const run = (data.workflow_runs || [])[0] || null;
  return { errorStatus: null, run };
}

async function triggerWorkflow(env, { forcar_precos = true, so_caixas = false, source = "http" } = {}) {
  if (!env.GH_TOKEN) {
    return { status: 500, body: { ok: false, message: "GH_TOKEN não configurado no Worker." } };
  }

  const { errorStatus, run } = await fetchLatestRun(env);
  if (errorStatus) {
    return {
      status: 502,
      body: { ok: false, message: `Falha ao consultar GitHub Actions (HTTP ${errorStatus}).` },
    };
  }

  if (run && (run.status === "queued" || run.status === "in_progress")) {
    console.log(JSON.stringify({ event: "already_running", source, run_id: run.id, status: run.status }));
    return {
      status: 200,
      body: {
        ok: true,
        already_running: true,
        status: run.status,
        html_url: run.html_url,
        message: "Já existe uma atualização em andamento.",
      },
    };
  }

  const cooldownMin = Math.max(0, Number(env.COOLDOWN_MINUTES || "10"));
  if (run && cooldownMin > 0 && run.updated_at) {
    const diffSec = (Date.now() - Date.parse(run.updated_at)) / 1000;
    const cooldownSec = cooldownMin * 60;
    if (diffSec >= 0 && diffSec < cooldownSec) {
      const restanteMin = Math.ceil((cooldownSec - diffSec) / 60);
      console.log(JSON.stringify({ event: "cooldown_active", source, restanteMin }));
      return {
        status: 429,
        body: {
          ok: false,
          cooldown: true,
          retry_after_seconds: Math.ceil(cooldownSec - diffSec),
          html_url: run.html_url,
          message: `Atualização recente concluída há pouco. Aguarde ~${restanteMin} min para disparar novamente.`,
        },
      };
    }
  }

  const dispatchUrl = `https://api.github.com/repos/${env.GITHUB_REPO}/actions/workflows/${env.GITHUB_WORKFLOW}/dispatches`;
  const dispResp = await fetch(dispatchUrl, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${env.GH_TOKEN}`,
      Accept: "application/vnd.github+json",
      "Content-Type": "application/json",
      "User-Agent": "boardgames-refresh-worker",
      "X-GitHub-Api-Version": "2022-11-28",
    },
    body: JSON.stringify({
      ref: "main",
      inputs: {
        forcar_precos: Boolean(forcar_precos),
        so_caixas: Boolean(so_caixas),
      },
    }),
  });

  if (dispResp.status === 204) {
    console.log(JSON.stringify({ event: "dispatched", source, repo: env.GITHUB_REPO, forcar_precos }));
    return {
      status: 202,
      body: {
        ok: true,
        started: true,
        message: "Atualização iniciada no GitHub Actions!",
      },
    };
  }

  const errTxt = await dispResp.text();
  console.log(JSON.stringify({ event: "dispatch_error", source, status: dispResp.status }));
  return {
    status: 502,
    body: {
      ok: false,
      message: `Erro HTTP ${dispResp.status} ao disparar workflow: ${errTxt.slice(0, 160)}`,
    },
  };
}

export default {
  async fetch(request, env) {
    const allowedOrigin = (env.ALLOWED_ORIGIN || "https://henriquebrisola.github.io").trim();
    const origin = request.headers.get("Origin") || "";
    const headers = corsHeaders(origin, allowedOrigin);

    if (request.method === "OPTIONS") {
      return new Response(null, { status: 204, headers });
    }

    if (allowedOrigin !== "*" && origin && origin !== allowedOrigin) {
      console.log(JSON.stringify({ event: "origin_blocked", origin }));
      return jsonResponse({ ok: false, message: "Origem não autorizada." }, 403, headers);
    }

    if (!env.GH_TOKEN) {
      return jsonResponse(
        { ok: false, message: "GH_TOKEN não configurado no Worker." },
        500,
        headers
      );
    }

    const url = new URL(request.url);

    // GET /status -> acompanha o andamento sem expor token no navegador
    if (request.method === "GET" && (url.pathname === "/status" || url.pathname === "/")) {
      const { errorStatus, run } = await fetchLatestRun(env);
      if (errorStatus) {
        return jsonResponse(
          { ok: false, message: `GitHub API retornou HTTP ${errorStatus}.` },
          502,
          headers
        );
      }
      if (!run) {
        return jsonResponse({ ok: true, run: null }, 200, headers);
      }
      return jsonResponse(
        {
          ok: true,
          run: {
            id: run.id,
            status: run.status,
            conclusion: run.conclusion,
            created_at: run.created_at,
            updated_at: run.updated_at,
            html_url: run.html_url,
          },
        },
        200,
        headers
      );
    }

    // POST / ou POST /refresh -> dispara workflow_dispatch com proteção contra spam
    if (request.method === "POST") {
      let body = {};
      try {
        body = await request.json();
      } catch (_) {}

      const result = await triggerWorkflow(env, {
        forcar_precos: body.forcar_precos !== false,
        so_caixas: Boolean(body.so_caixas),
        source: "http",
      });
      return jsonResponse(result.body, result.status, headers);
    }

    return jsonResponse({ ok: false, message: "Método não suportado." }, 405, headers);
  },

  // Cloudflare Cron Trigger (17 */4 * * *) — dispara atualização incremental confiável a cada 4h
  async scheduled(event, env, ctx) {
    ctx.waitUntil(
      triggerWorkflow(env, {
        forcar_precos: false,
        so_caixas: false,
        source: "cron",
      })
    );
  },
};
