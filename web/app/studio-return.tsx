"use client";

import { useEffect } from "react";

export function StudioReturn() {
  useEffect(() => {
    const { search, hash, origin } = window.location;
    const query = new URLSearchParams(search);
    const fragment = new URLSearchParams(hash.slice(1));
    // Existing Supabase email redirects and Stripe links can still land on /.
    if (query.has("checkout") || query.has("code") || query.has("error_code")
        || fragment.has("access_token") || fragment.has("error_code")) {
      window.location.replace(new URL(`/studio${search}${hash}`, origin));
    }
  }, []);
  return null;
}
