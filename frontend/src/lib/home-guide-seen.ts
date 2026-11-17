// Which Home connection guides this account has already seen, per browser.
// Browser storage is optional: without it, each guide falls back to this visit.

const INVITATION_SEEN_KEY = "akb.homeConnectionInvitationSeen";
const INVITATION_LEGACY_KEY = "akb.homeConnectionGuideDismissed";
const FIRST_RUN_SEEN_KEY = "akb.homeFirstRunGuideSeen";
const invitationSeenInSession = new Set<string>();

export const connectionInvitationStorageKeys = (userId: string | null) =>
  [`${INVITATION_SEEN_KEY}:${userId}`, `${INVITATION_LEGACY_KEY}:${userId}`];

export function connectionInvitationSeen(userId: string | null): boolean {
  if (!userId) return true;
  if (invitationSeenInSession.has(userId)) return true;
  try {
    return connectionInvitationStorageKeys(userId).some(key => localStorage.getItem(key) === "1");
  } catch { return false; }
}

export function rememberConnectionInvitationSeen(userId: string | null) {
  if (!userId) return;
  invitationSeenInSession.add(userId);
  try { localStorage.setItem(`${INVITATION_SEEN_KEY}:${userId}`, "1"); } catch { /* Browser storage is optional. */ }
}

/** The first-run dialog opens by itself once per account; closing it records that. */
export function firstRunGuideSeen(userId: string): boolean {
  if (!userId) return true;
  try { return localStorage.getItem(`${FIRST_RUN_SEEN_KEY}:${userId}`) === "1"; } catch { return false; }
}

export function rememberFirstRunGuideSeen(userId: string) {
  if (!userId) return;
  try { localStorage.setItem(`${FIRST_RUN_SEEN_KEY}:${userId}`, "1"); } catch { /* Browser storage is optional. */ }
}
