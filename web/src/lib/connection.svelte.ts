/** `synced`: when the offline view's window was last read whole (ms, lib/offline.ts), null before the first. */
export const connection = $state({ online: true, synced: null as number | null });
