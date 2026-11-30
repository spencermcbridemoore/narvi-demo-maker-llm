// The launch token (DESKTOP_PLAN.md section 2). The desktop grader opens its page with the
// token after "#token=", a part of the address a browser never sends to a server. It is
// taken out of the address at once and kept for this window only (sessionStorage), so a
// reload keeps it and a page elsewhere never sees it.
const KEY = "grader.token";
const IN_ADDRESS = /(?:^#|&)token=([A-Za-z0-9_-]+)/;

type Where = Pick<Location, "hash" | "pathname" | "search">;
type Store = Pick<Storage, "getItem" | "setItem">;

/** The launch token: from the address the window opened, else from this window's session. */
export function takeToken(where: Where, history: Pick<History, "replaceState">, store: Store): string | null {
  const found = IN_ADDRESS.exec(where.hash);
  if (found) {
    try {
      store.setItem(KEY, found[1]);
    } catch {
      /* storage unavailable: a reload will need the grader to open the page again */
    }
    history.replaceState(null, "", where.pathname + where.search);
    return found[1];
  }
  try {
    return store.getItem(KEY);
  } catch {
    return null;
  }
}
