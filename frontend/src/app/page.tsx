"use client";

import { useEffect, useState } from "react";
import {
  clearSessionToken,
  fetchMe,
  loadSessionToken,
  logoutUser,
  saveSessionToken,
} from "@/lib/api";
import type { AuthResponse, UserProfile } from "@/lib/types";
import { AuthScreen } from "@/components/AuthScreen";
import { GenieMark } from "@/components/GenieMark";
import { GenieWorkspace } from "@/components/GenieWorkspace";

export default function HomePage() {
  const [token, setToken] = useState<string | null>(null);
  const [user, setUser] = useState<UserProfile | null>(null);
  const [bootstrapping, setBootstrapping] = useState(true);

  useEffect(() => {
    const saved = loadSessionToken();
    if (!saved) {
      setBootstrapping(false);
      return;
    }
    fetchMe(saved)
      .then((profile) => {
        setToken(saved);
        setUser(profile);
      })
      .catch(() => {
        clearSessionToken();
        setToken(null);
        setUser(null);
      })
      .finally(() => {
        setBootstrapping(false);
      });
  }, []);

  function handleAuthenticated(auth: AuthResponse) {
    saveSessionToken(auth.token);
    setToken(auth.token);
    setUser(auth.user);
  }

  async function handleLogout() {
    const activeToken = token;
    clearSessionToken();
    setToken(null);
    setUser(null);
    if (activeToken) {
      try {
        await logoutUser(activeToken);
      } catch {
        // Session already cleared client-side even if backend token already expired.
      }
    }
  }

  if (bootstrapping) {
    return (
      <div className="boot-screen" role="status">
        <GenieMark size={52} className="is-thinking" />
        <span>Loading Twiggy Genie...</span>
      </div>
    );
  }

  if (!token || !user) {
    return <AuthScreen onAuthenticated={handleAuthenticated} />;
  }

  return (
    <GenieWorkspace
      token={token}
      user={user}
      onUserUpdated={setUser}
      onLogout={() => void handleLogout()}
    />
  );
}
