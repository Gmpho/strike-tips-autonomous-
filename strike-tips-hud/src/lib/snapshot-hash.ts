// Snapshot version resolution shared by the HUD's hash-first sync.
//
// Two backends can serve the racecard: the Cloudflare Worker (published KV
// card, 24/7 free channel) and Modal (volume card). The Worker answers
// `{"snapshot_hash":"none"}` when it has no published card — both KV keys
// expire after 5 minutes. "none" is a STATE, not a version: treating it as a
// version made every 10s poll look changed and re-downloaded the ~900 KB
// Modal card each tick (Dec-2026: ~90 MB/hour per open tab). Resolve to the
// Worker's hash when it has one, else to Modal's, else to null (no card).

export interface SnapshotVersion {
  /** Stable version string, or null when neither backend has a card. */
  hash: string | null;
  /** True when the version came from Modal, so the full card must too. */
  fromModal: boolean;
}

export function resolveSnapshotHash(
  workerHash: unknown,
  modalHash?: unknown
): SnapshotVersion {
  if (typeof workerHash === 'string' && workerHash && workerHash !== 'none') {
    return { hash: workerHash, fromModal: false };
  }
  if (typeof modalHash === 'string' && modalHash && modalHash !== 'none') {
    return { hash: `modal:${modalHash}`, fromModal: true };
  }
  return { hash: null, fromModal: false };
}
