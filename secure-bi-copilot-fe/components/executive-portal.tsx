"use client";

import Link from "next/link";
import { Building2, CircleAlert, Database, LogOut, ShieldCheck, Sparkles, Workflow } from "lucide-react";
import { FormEvent, useEffect, useState } from "react";
import { ApiError, api, errorMessage } from "@/lib/api";
import { clearToken, saveToken, useSession } from "@/lib/session";
import { isAdmin, type SecureDashboardResponse, type User } from "@/lib/types";
import { ChartWidget } from "./chart-widget";

const SHOW_DEMO_LOGIN = process.env.NEXT_PUBLIC_SHOW_DEMO_LOGIN === "true";

export function ExecutivePortal() {
  const session = useSession();

  if (session.status === "loading") {
    return <main className="grid min-h-screen place-items-center text-sm text-[#64748b]">Loading…</main>;
  }
  if (session.status === "signed-in") {
    return <ExecutiveDashboard token={session.token} user={session.user} onLogout={clearToken} />;
  }
  return (
    <AuthGate
      notice={session.status === "unavailable" ? session.message : null}
      onAuthenticated={(token) => saveToken(token)}
    />
  );
}

function AuthGate({ notice, onAuthenticated }: { notice: string | null; onAuthenticated: (token: string) => void }) {
  const [registrationOpen, setRegistrationOpen] = useState(false);
  const [registering, setRegistering] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  // "Register company" is shown only when the API allows self-service sign-up.
  useEffect(() => {
    let active = true;
    api
      .meta()
      .then((meta) => {
        if (active) setRegistrationOpen(meta.self_registration_enabled);
      })
      .catch(() => undefined);
    return () => {
      active = false;
    };
  }, []);

  const signingUp = registrationOpen && registering;

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const email = String(form.get("email"));
    const password = String(form.get("password"));
    setError(null);
    setBusy(true);
    try {
      const response = signingUp
        ? await api.register(String(form.get("company")), String(form.get("name")), email, password)
        : await api.login(email, password);
      onAuthenticated(response.access_token);
    } catch (reason) {
      setError(errorMessage(reason, "Unable to authenticate"));
    } finally {
      setBusy(false);
    }
  };

  const tabClass = (active: boolean) =>
    `rounded-lg px-3 py-2.5 transition ${active ? "bg-white text-[#17213b] shadow-sm" : "text-[#64748b]"}`;

  return (
    <main className="grid min-h-screen place-items-center px-4 py-10">
      <section className="w-full max-w-md rounded-3xl border border-[#dfe7f7] bg-white p-8 shadow-[0_24px_70px_rgba(49,72,135,.16)]">
        <div className="flex size-12 items-center justify-center rounded-xl bg-[#eef2ff] text-[#536be8]">
          <Building2 size={24} />
        </div>
        <div className="mt-6">
          <p className="text-xs font-bold uppercase tracking-wider text-[#536be8]">Secure enterprise BI</p>
          <h1 className="mt-2 text-3xl font-semibold tracking-tight text-[#17213b]">Executive Command Centre</h1>
          <p className="mt-3 text-sm leading-6 text-[#64748b]">Secure BI access for company leaders and authorized teams.</p>
        </div>
        {registrationOpen && (
          <div className="mt-7 grid grid-cols-2 rounded-xl bg-[#f4f6fb] p-1 text-sm font-semibold">
            <button className={tabClass(!registering)} onClick={() => setRegistering(false)} type="button">
              Sign in
            </button>
            <button className={tabClass(registering)} onClick={() => setRegistering(true)} type="button">
              Register company
            </button>
          </div>
        )}
        <form className="mt-5 space-y-3" onSubmit={submit}>
          {signingUp && (
            <>
              <input name="company" required minLength={2} maxLength={120} placeholder="Company name" className="field" />
              <input name="name" required minLength={2} maxLength={120} placeholder="Your full name" className="field" />
            </>
          )}
          <input name="email" type="email" autoComplete="email" required placeholder="Business email" className="field" />
          <input
            name="password"
            type="password"
            autoComplete={signingUp ? "new-password" : "current-password"}
            minLength={8}
            maxLength={200}
            required
            placeholder="Password (at least 8 characters)"
            className="field"
          />
          <button
            disabled={busy}
            className="mt-2 w-full rounded-xl bg-[#536be8] py-3 text-sm font-semibold text-[#ffffff] shadow-[0_10px_20px_rgba(83,107,232,.22)]"
          >
            {busy ? "Please wait…" : signingUp ? "Create company workspace" : "Sign in securely"}
          </button>
        </form>
        {(error ?? notice) && (
          <p role="alert" className="mt-4 rounded-lg border border-[#fecdd3] bg-[#fff1f2] p-3 text-sm text-[#be123c]">
            {error ?? notice}
          </p>
        )}
        {SHOW_DEMO_LOGIN && (
          <div className="mt-6 rounded-xl border border-[#dfe7f7] bg-[#f8faff] p-4 text-xs leading-5 text-[#64748b]">
            Teaching account:
            <br />
            <code className="font-semibold text-[#3445a9]">tenant_admin.northstar@example.test</code>
            <br />
            Password: <code className="font-semibold text-[#3445a9]">Demo!2026</code>
          </div>
        )}
      </section>
    </main>
  );
}

function ExecutiveDashboard({ token, user, onLogout }: { token: string; user: User; onLogout: () => void }) {
  const [prompt, setPrompt] = useState("Tạo dashboard doanh thu theo tháng và danh mục.");
  const [result, setResult] = useState<SecureDashboardResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const admin = isAdmin(user.role);

  const query = async (event: FormEvent) => {
    event.preventDefault();
    const question = prompt.trim();
    if (question.length < 3) {
      setError("Please describe what you want to analyse.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      setResult(await api.secureQuery(token, question));
    } catch (reason) {
      if (reason instanceof ApiError && reason.isUnauthorized) {
        onLogout();
        return;
      }
      setError(errorMessage(reason, "Dashboard request failed"));
    } finally {
      setBusy(false);
    }
  };

  return (
    <main className="min-h-screen px-4 py-5 md:px-8">
      <div className="mx-auto max-w-[1440px]">
        <header className="flex flex-wrap items-center justify-between gap-4 border-b border-[#e3e9f5] pb-5">
          <div>
            <div className="flex items-center gap-2 text-xs font-bold uppercase tracking-wider text-[#536be8]">
              <ShieldCheck size={15} />
              Board & executive workspace
            </div>
            <h1 className="mt-2 text-3xl font-semibold tracking-tight text-[#17213b]">Executive Command Centre</h1>
            <p className="mt-1 text-sm text-[#64748b]">Decisions grounded in tenant-scoped operating data.</p>
          </div>
          <div className="flex items-center gap-3">
            {admin && (
              <>
                <Link
                  href="/data-sources"
                  className="rounded-lg border border-[#dbe3f2] bg-white px-3 py-2 text-xs font-semibold text-[#42526d]"
                >
                  Data Sources
                </Link>
                <Link
                  href="/access-management"
                  className="rounded-lg border border-[#cdd7ff] bg-[#eef2ff] px-3 py-2 text-xs font-semibold text-[#4355c5]"
                >
                  Access Management
                </Link>
              </>
            )}
            <div className="hidden text-right text-xs sm:block">
              <b className="block text-[#17213b]">{user.email}</b>
              <span className="capitalize text-[#536be8]">{user.role.replaceAll("_", " ")}</span>
            </div>
            <button
              aria-label="Sign out"
              className="rounded-lg border border-[#dbe3f2] bg-white p-2 text-[#64748b]"
              onClick={onLogout}
              title="Sign out"
              type="button"
            >
              <LogOut size={16} />
            </button>
          </div>
        </header>
        <div className="mt-6 grid gap-5 xl:grid-cols-[minmax(0,1fr)_300px]">
          <section>
            <form
              onSubmit={query}
              className="rounded-2xl border border-[#dfe7f7] bg-white p-6 shadow-[0_12px_35px_rgba(64,86,150,.08)]"
            >
              <div className="flex items-start justify-between gap-4">
                <div>
                  <div className="flex items-center gap-2 text-sm font-semibold text-[#17213b]">
                    <span className="flex size-8 items-center justify-center rounded-lg bg-[#eef2ff] text-[#536be8]">
                      <Sparkles size={16} />
                    </span>
                    Ask the leadership copilot
                  </div>
                  <p className="mt-2 text-sm text-[#64748b]">Describe the decision or operating metric you want to review.</p>
                </div>
                <span className="rounded-full bg-[#ecfdf5] px-2.5 py-1 text-xs font-semibold text-[#0f766e]">Secure DAG</span>
              </div>
              <textarea
                aria-label="Business question"
                value={prompt}
                maxLength={1500}
                onChange={(event) => setPrompt(event.target.value)}
                className="mt-5 min-h-32 w-full resize-y rounded-xl border border-[#d7e0f0] bg-[#fbfcff] p-4 text-base leading-7 text-[#17213b] outline-none placeholder:text-[#94a3b8] focus:border-[#7c8ff5] focus:ring-4 focus:ring-[#e8edff]"
              />
              <div className="mt-4 flex flex-wrap items-center justify-between gap-3">
                <p className="text-xs text-[#71809c]">Role, tenant scope and read-only SQL are checked server-side.</p>
                <button
                  disabled={busy}
                  className="rounded-xl bg-[#536be8] px-5 py-3 text-sm font-semibold text-[#ffffff] shadow-[0_10px_20px_rgba(83,107,232,.22)] disabled:opacity-60"
                >
                  {busy ? "Planning → validating → grounding…" : "Generate dashboard"}
                </button>
              </div>
            </form>
            {error && (
              <div
                role="alert"
                className="mt-4 flex gap-2 rounded-xl border border-[#fecdd3] bg-[#fff1f2] p-4 text-sm text-[#be123c]"
              >
                <CircleAlert size={17} />
                {error}
              </div>
            )}
            {result && (
              <section className="mt-5 rounded-2xl border border-[#dfe7f7] bg-white p-6 shadow-[0_12px_35px_rgba(64,86,150,.08)]">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <p className="text-xs font-bold uppercase tracking-wider text-[#536be8]">Generated insight</p>
                    <h2 className="mt-1 text-xl font-semibold text-[#17213b]">{result.title}</h2>
                  </div>
                  <span className="rounded-full bg-[#ecfdf5] px-2.5 py-1 text-xs font-semibold text-[#0f766e]">
                    Tenant scoped
                  </span>
                </div>
                <p className="mt-3 max-w-3xl text-sm leading-6 text-[#475569]">{result.message}</p>
                <div className="mt-6 grid grid-cols-1 gap-4 lg:grid-cols-12">
                  {result.widgets.map((widget) => (
                    <ChartWidget key={widget.id} widget={widget} />
                  ))}
                </div>
              </section>
            )}
          </section>
          <aside className="space-y-4">
            <section className="rounded-2xl border border-[#dfe7f7] bg-white p-5 shadow-[0_12px_35px_rgba(64,86,150,.06)]">
              <div className="flex items-center gap-2 text-sm font-semibold text-[#17213b]">
                <Workflow size={17} className="text-[#536be8]" />
                Secure data-augmented DAG
              </div>
              <ol className="mt-4 space-y-2 text-xs text-[#64748b]">
                <li className="rounded-lg bg-[#f6f8ff] px-3 py-2">
                  <b className="text-[#3445a9]">1.</b> Relevance + SQL draft
                </li>
                <li className="rounded-lg bg-[#f6f8ff] px-3 py-2">
                  <b className="text-[#3445a9]">2.</b> Validate, tenant-scope and execute read-only
                </li>
                <li className="rounded-lg bg-[#f6f8ff] px-3 py-2">
                  <b className="text-[#3445a9]">3.</b> Ground answer in query rows
                </li>
              </ol>
            </section>
            <section className="rounded-2xl border border-[#cfeeea] bg-[#f0fdfa] p-5">
              <div className="flex items-center gap-2 text-sm font-semibold text-[#115e59]">
                <Database size={17} />
                Data protection
              </div>
              <p className="mt-2 text-xs leading-5 text-[#477b77]">
                Prompt injection screening, tenant binding, RBAC and LLM quota are enforced before data is returned.
              </p>
            </section>
          </aside>
        </div>
      </div>
    </main>
  );
}
