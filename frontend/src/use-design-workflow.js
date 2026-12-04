import { useEffect, useRef, useState } from "react";
import { DesignWorkflowClient } from "./design-workflow.js";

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
    const timer = poll ? setInterval(() => client.refresh(), 3000) : null;
    return () => {
      client.stop();
      if (timer) clearInterval(timer);
    };
  }, [client, sync.engine?.service_instance_id, sync.canCollaborate, poll]);
  return {
    ...view,
    available: sync.canCollaborate,
    refresh: () => client.refresh(),
    act: (...args) => client.act(...args),
  };
}
