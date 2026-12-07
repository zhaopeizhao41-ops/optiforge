import { useEffect, useRef, useState } from "react";
import { DesignWorkflowClient } from "./design-workflow.js";

const FALLBACK_POLL_MS = 15000;

export function useDesignWorkflow(sync, { poll = true } = {}) {
  const [view, setView] = useState({
    view: null,
    saved: null,
    error: "",
    busy: false,
  });
  const [client] = useState(
    () =>
      new DesignWorkflowClient(sync.api, (changes) =>
        setView((v) => ({ ...v, ...changes })),
      ),
  );
  const connectedRef = useRef(Boolean(sync.transportConnected));
  connectedRef.current = Boolean(sync.transportConnected);
  const lastInstanceRef = useRef(undefined);

  useEffect(() => {
    client.active = true;
    const svcId = sync.engine?.service_instance_id;
    if (lastInstanceRef.current !== svcId) {
      lastInstanceRef.current = svcId;
      client.reset(svcId);
    }
    if (!sync.canCollaborate) return undefined;
    client.refresh();
    let timer = null;
    let cancelled = false;
    const schedule = () => {
      if (cancelled || !poll) return;
      timer = setTimeout(async () => {
        if (cancelled) return;
        if (
          (typeof document === "undefined" || document.visibilityState !== "hidden") &&
          connectedRef.current
        ) {
          await client.refresh();
        }
        schedule();
      }, FALLBACK_POLL_MS);
    };
    if (poll) schedule();
    const onVisible = () => {
      if (
        typeof document !== "undefined" &&
        document.visibilityState === "visible" &&
        connectedRef.current
      ) {
        client.refresh();
      }
    };
    if (typeof document !== "undefined") {
      document.addEventListener("visibilitychange", onVisible);
    }
    return () => {
      cancelled = true;
      client.stop();
      if (timer) clearTimeout(timer);
      if (typeof document !== "undefined") {
        document.removeEventListener("visibilitychange", onVisible);
      }
    };
  }, [client, sync.engine?.service_instance_id, sync.canCollaborate, poll]);

  useEffect(() => {
    if (sync.canCollaborate && sync.workflowEventSeq > 0) {
      client.refresh();
    }
  }, [client, sync.canCollaborate, sync.workflowEventSeq]);

  return {
    ...view,
    available: sync.canCollaborate,
    refresh: () => client.refresh(),
    act: (...args) => client.act(...args),
  };
}
