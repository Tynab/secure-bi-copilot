"use client";

import { useEffect, useState, useSyncExternalStore } from "react";
import { ApiError, api } from "@/lib/api";
import type { User } from "@/lib/types";

const TOKEN_KEY = "secure-bi-token";
const listeners = new Set<() => void>();

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  window.addEventListener("storage", listener);
  return () => {
    listeners.delete(listener);
    window.removeEventListener("storage", listener);
  };
}

function readToken(): string | null {
  return window.localStorage.getItem(TOKEN_KEY);
}

function notify(): void {
  listeners.forEach((listener) => listener());
}

export function saveToken(token: string): void {
  window.localStorage.setItem(TOKEN_KEY, token);
  notify();
}

export function clearToken(): void {
  window.localStorage.removeItem(TOKEN_KEY);
  notify();
}

export type Session =
  | { status: "loading" }
  | { status: "signed-out" }
  | { status: "unavailable"; message: string }
  | { status: "signed-in"; token: string; user: User };

type Lookup = { token: string; user: User } | { token: string; error: string };

/** The stored session token, validated against /api/auth/me. */
export function useSession(): Session {
  // undefined while rendering on the server or hydrating.
  const token = useSyncExternalStore(subscribe, readToken, () => undefined);
  const [lookup, setLookup] = useState<Lookup | null>(null);

  useEffect(() => {
    if (!token) return;
    let active = true;
    api
      .me(token)
      .then((user) => {
        if (active) setLookup({ token, user });
      })
      .catch((reason: unknown) => {
        if (!active) return;
        if (reason instanceof ApiError && reason.isUnauthorized) {
          clearToken();
        } else {
          setLookup({ token, error: reason instanceof Error ? reason.message : "Unable to verify the session" });
        }
      });
    return () => {
      active = false;
    };
  }, [token]);

  if (token === undefined) return { status: "loading" };
  if (token === null) return { status: "signed-out" };
  if (lookup?.token !== token) return { status: "loading" };
  if ("error" in lookup) return { status: "unavailable", message: lookup.error };
  return { status: "signed-in", token, user: lookup.user };
}
