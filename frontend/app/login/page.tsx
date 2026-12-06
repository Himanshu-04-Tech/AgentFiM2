"use client";

import { Suspense, useEffect, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { ArrowRight } from "lucide-react";
import { useAuth } from "@/lib/auth";
import { ApiError } from "@/lib/api";
import { Logo } from "@/components/Logo";
import { Button, ErrorBanner, Pill } from "@/components/ui";

function LoginInner() {
  const { login, register, user } = useAuth();
  const router = useRouter();
  const params = useSearchParams();
  const next = params.get("next") || "/dashboard";

  const [mode, setMode] = useState<"login" | "register">("login");
  const [form, setForm] = useState({ email: "", password: "", full_name: "", business_name: "" });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (user) router.replace(next);
  }, [user, next, router]);

  const set = (k: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement>) =>
    setForm((f) => ({ ...f, [k]: e.target.value }));

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      if (mode === "login") await login(form.email, form.password);
      else
        await register({
          email: form.email,
          password: form.password,
          full_name: form.full_name || undefined,
          business_name: form.business_name,
        });
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Something went wrong");
    } finally {
      setBusy(false);
    }
  }

  const input =
    "w-full rounded-2xl border border-white/20 bg-forest-900/30 px-4 py-3 text-cream-50 placeholder:text-cream-50/50 focus:border-lime-400 focus:outline-none";

  return (
    <div className="flex min-h-screen items-center justify-center p-4">
      <div className="shell grid w-full max-w-5xl overflow-hidden rounded-[var(--radius-shell)] md:grid-cols-2">
        <section className="flex flex-col justify-between gap-10 p-8 sm:p-12">
          <Logo />
          <div>
            <h1 className="text-5xl font-semibold leading-[1.05] sm:text-6xl">
              Finance ops,
              <br />
              on autopilot.
            </h1>
            <p className="mt-5 max-w-sm text-cream-50/80">
              Upload your bank, invoice and expense data. Ask AgentFi anything. Approve the actions it proposes.
            </p>
          </div>
          <ul className="flex flex-wrap gap-2 text-xs text-cream-50/80">
            {["Cash flow", "Invoices", "Expenses", "Human approval"].map((t) => (
              <li key={t} className="rounded-full border border-white/25 px-3 py-1">
                {t}
              </li>
            ))}
          </ul>
        </section>

        <section className="card-ink m-3 flex flex-col justify-center p-8 sm:p-10">
          <div className="mb-8 flex gap-2" role="tablist" aria-label="Account">
            <Pill tone="dark" active={mode === "login"} onClick={() => setMode("login")} role="tab" aria-selected={mode === "login"}>
              Sign in
            </Pill>
            <Pill tone="dark" active={mode === "register"} onClick={() => setMode("register")} role="tab" aria-selected={mode === "register"}>
              Create business
            </Pill>
          </div>

          <form onSubmit={submit} className="grid gap-4">
            {mode === "register" ? (
              <>
                <label className="grid gap-1.5 text-sm">
                  Business name
                  <input className={input} required value={form.business_name} onChange={set("business_name")} placeholder="Acme Traders Pvt Ltd" />
                </label>
                <label className="grid gap-1.5 text-sm">
                  Your name
                  <input className={input} value={form.full_name} onChange={set("full_name")} placeholder="Full name" autoComplete="name" />
                </label>
              </>
            ) : null}
            <label className="grid gap-1.5 text-sm">
              Email
              <input className={input} type="email" required value={form.email} onChange={set("email")} autoComplete="email" placeholder="you@company.com" />
            </label>
            <label className="grid gap-1.5 text-sm">
              Password
              <input
                className={input}
                type="password"
                required
                minLength={mode === "register" ? 8 : undefined}
                value={form.password}
                onChange={set("password")}
                autoComplete={mode === "login" ? "current-password" : "new-password"}
                placeholder="••••••••"
              />
            </label>

            {error ? <ErrorBanner message={error} /> : null}

            <Button type="submit" tone="lime" loading={busy} className="mt-2 py-3">
              {mode === "login" ? "Sign in" : "Create account"} <ArrowRight className="h-4 w-4" />
            </Button>
          </form>
        </section>
      </div>
    </div>
  );
}

export default function LoginPage() {
  return (
    <Suspense>
      <LoginInner />
    </Suspense>
  );
}
