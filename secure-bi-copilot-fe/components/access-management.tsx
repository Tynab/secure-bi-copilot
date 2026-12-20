"use client";

import Link from "next/link";
import { ArrowLeft, CircleAlert, ShieldCheck, UserPlus, Users } from "lucide-react";
import { FormEvent, useEffect, useState } from "react";
import { ApiError, api, errorMessage } from "@/lib/api";
import { clearToken, useSession } from "@/lib/session";
import { ASSIGNABLE_ROLES, ROLE_LABELS, isAdmin, type Role, type TenantUser } from "@/lib/types";

export function AccessManagement() {
  const session = useSession();
  const token = session.status === "signed-in" ? session.token : null;
  const actor = session.status === "signed-in" ? session.user : null;
  const allowed = isAdmin(actor?.role);
  const assignable = (actor && ASSIGNABLE_ROLES[actor.role]) ?? [];

  const [members, setMembers] = useState<TenantUser[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!token || !allowed) return;
    let active = true;
    api
      .users(token)
      .then((users) => active && setMembers(users))
      .catch((reason: unknown) => {
        if (!active) return;
        if (reason instanceof ApiError && reason.isUnauthorized) clearToken();
        else setError(errorMessage(reason, "Unable to load tenant members."));
      });
    return () => {
      active = false;
    };
  }, [token, allowed]);

  const invite = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!token) return;
    // Keep the element: React clears event.currentTarget after the first await.
    const formElement = event.currentTarget;
    const form = new FormData(formElement);
    setError(null);
    setNotice(null);
    setBusy(true);
    try {
      await api.invite(token, {
        email: String(form.get("email")),
        display_name: String(form.get("name")),
        role: String(form.get("role")) as Role,
        password: String(form.get("password")),
      });
      setMembers(await api.users(token));
      formElement.reset();
      setNotice("User invited and role assigned.");
    } catch (reason) {
      if (reason instanceof ApiError && reason.isUnauthorized) clearToken();
      setError(errorMessage(reason, "Unable to invite user."));
    } finally {
      setBusy(false);
    }
  };

  const gateMessage =
    session.status === "signed-out"
      ? "Sign in is required before managing access."
      : session.status === "unavailable"
        ? session.message
        : actor && !allowed
          ? "Only tenant administrators and security administrators can manage access."
          : null;
  const shownError = error ?? gateMessage;

  return (
    <main className="min-h-screen px-4 py-6 md:px-8">
      <div className="mx-auto max-w-6xl">
        <Link href="/" className="inline-flex items-center gap-2 text-sm text-[#9aa4b2] hover:text-white">
          <ArrowLeft size={16} />
          Back to Executive Command Centre
        </Link>
        <header className="mt-6 flex flex-wrap items-end justify-between gap-4 border-b border-[#2d3544] pb-5">
          <div>
            <div className="flex items-center gap-2 text-xs font-bold uppercase tracking-wider text-[#63d5ca]">
              <ShieldCheck size={15} />
              Tenant security
            </div>
            <h1 className="mt-2 text-3xl font-semibold text-white">Access Management</h1>
            <p className="mt-2 text-sm text-[#9aa4b2]">Invite leaders and assign the minimum data role they need.</p>
          </div>
          {actor && (
            <div className="rounded-lg border border-[#2d3544] bg-[#151922] px-3 py-2 text-xs text-[#cbd3de]">
              Signed in as <b>{actor.role.replaceAll("_", " ")}</b>
            </div>
          )}
        </header>
        {session.status === "loading" && <p className="mt-5 text-sm text-[#9aa4b2]">Loading…</p>}
        {shownError && (
          <div
            role="alert"
            className="mt-5 flex gap-2 rounded-lg border border-[#6a3235] bg-[#351f25] p-3 text-sm text-[#ffb1b1]"
          >
            <CircleAlert size={16} />
            {shownError}
          </div>
        )}
        {notice && (
          <div role="status" className="mt-5 rounded-lg border border-[#28534f] bg-[#10211f] p-3 text-sm text-[#bce8e1]">
            {notice}
          </div>
        )}
        {allowed && (
          <div className="mt-6 grid gap-5 lg:grid-cols-[360px_minmax(0,1fr)]">
            <section className="rounded-lg border border-[#2d3544] bg-[#151922] p-5">
              <h2 className="flex items-center gap-2 text-base font-semibold text-white">
                <UserPlus size={18} />
                Invite team member
              </h2>
              <p className="mt-2 text-sm leading-6 text-[#9aa4b2]">The account is created only inside your current tenant.</p>
              <form className="mt-5 space-y-3" onSubmit={invite}>
                <input name="name" placeholder="Full name" required minLength={2} maxLength={120} className="field" />
                <input name="email" type="email" placeholder="Business email" required className="field" />
                <input
                  name="password"
                  type="password"
                  autoComplete="new-password"
                  placeholder="Initial password"
                  minLength={8}
                  maxLength={200}
                  required
                  className="field"
                />
                <label className="block text-xs text-[#9aa4b2]">
                  Data role
                  <select name="role" className="field mt-1" defaultValue={assignable[0]}>
                    {assignable.map((role) => (
                      <option key={role} value={role}>
                        {ROLE_LABELS[role]}
                      </option>
                    ))}
                  </select>
                </label>
                <button disabled={busy} className="w-full rounded-md bg-[#63d5ca] py-2.5 text-sm font-semibold text-[#081211]">
                  {busy ? "Inviting…" : "Invite and assign role"}
                </button>
              </form>
            </section>
            <section className="rounded-lg border border-[#2d3544] bg-[#151922] p-5">
              <h2 className="flex items-center gap-2 text-base font-semibold text-white">
                <Users size={18} />
                Current tenant members
              </h2>
              <div className="mt-4 overflow-auto rounded-md border border-[#283142]">
                <table className="w-full text-left text-sm">
                  <thead className="bg-[#1b2230] text-xs uppercase text-[#8d98a8]">
                    <tr>
                      <th className="px-4 py-3">Member</th>
                      <th className="px-4 py-3">Role</th>
                      <th className="px-4 py-3">Status</th>
                    </tr>
                  </thead>
                  <tbody>
                    {members.map((member) => (
                      <tr className="border-t border-[#283142]" key={member.email}>
                        <td className="px-4 py-3">
                          <b className="block text-white">{member.display_name}</b>
                          <span className="text-xs text-[#8d98a8]">{member.email}</span>
                        </td>
                        <td className="px-4 py-3 capitalize text-[#cbd3de]">{member.role_name.replaceAll("_", " ")}</td>
                        <td className="px-4 py-3 text-[#63d5ca]">{member.status}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          </div>
        )}
      </div>
    </main>
  );
}
