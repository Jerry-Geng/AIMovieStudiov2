let activeQueueKey: string | null = null;

type ReleaseQueue = () => void;

/** Keep frame and video generation queues from competing for the same GPU. */
export async function claimSceneQueue(key: string): Promise<ReleaseQueue | null> {
  if (activeQueueKey) return null;

  const lockManager = typeof navigator !== "undefined" ? (navigator as any).locks : undefined;
  if (lockManager?.request) {
    return new Promise((resolve) => {
      let settled = false;
      lockManager.request(
        "ai-movie-studio:scene-generation",
        { ifAvailable: true },
        async (lock: unknown) => {
          if (!lock) {
            settled = true;
            resolve(null);
            return;
          }
          activeQueueKey = key;
          let releaseLock!: () => void;
          const held = new Promise<void>((done) => { releaseLock = done; });
          settled = true;
          resolve(() => {
            if (activeQueueKey === key) activeQueueKey = null;
            releaseLock();
          });
          await held;
        },
      ).catch(() => {
        if (settled || activeQueueKey) return;
        activeQueueKey = key;
        let released = false;
        resolve(() => {
          if (released) return;
          released = true;
          if (activeQueueKey === key) activeQueueKey = null;
        });
      });
    });
  }

  activeQueueKey = key;
  let released = false;
  return () => {
    if (released) return;
    released = true;
    if (activeQueueKey === key) activeQueueKey = null;
  };
}
