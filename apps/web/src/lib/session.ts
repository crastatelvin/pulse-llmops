/** Session storage: the access token lives in memory + localStorage so a
 *  refresh keeps you signed in, and is dropped on 401 by the API client. */
import { setAccessToken, setUnauthorizedHandler } from "./api";

const STORAGE_KEY = "pulse.session.access";

export function storeAccessToken(value: string | null) {
  if (value) {
    window.localStorage.setItem(STORAGE_KEY, value);
  } else {
    window.localStorage.removeItem(STORAGE_KEY);
  }
  setAccessToken(value);
}

export function currentAccessToken(): string | null {
  return window.localStorage.getItem(STORAGE_KEY);
}

export function isAuthenticated(): boolean {
  return Boolean(currentAccessToken());
}

export function initSession() {
  setAccessToken(currentAccessToken());
  setUnauthorizedHandler(() => {
    storeAccessToken(null);
    if (!window.location.pathname.startsWith("/login")) {
      window.location.assign("/login");
    }
  });
}
