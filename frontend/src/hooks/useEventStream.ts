import { useEffect, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";

export type EventConnectionStatus = "connected" | "reconnecting";

const requestEventTypes = [
  "request.created",
  "request.approved",
  "request.denied",
  "request.revoked",
  "request.expired",
];

export function useEventStream(enabled: boolean) {
  const queryClient = useQueryClient();
  const [status, setStatus] = useState<EventConnectionStatus>("reconnecting");
  const [lastEventId, setLastEventId] = useState("");

  useEffect(() => {
    if (!enabled) {
      setStatus("reconnecting");
      return;
    }

    // EventSource automatically replays Last-Event-ID when it reconnects.
    const stream = new EventSource("/api/events", { withCredentials: true });
    let hasConnected = false;
    const refreshRequestViews = () => {
      void queryClient.invalidateQueries({ queryKey: ["requests"] });
      void queryClient.invalidateQueries({ queryKey: ["request"] });
      void queryClient.invalidateQueries({ queryKey: ["inbox"] });
      void queryClient.invalidateQueries({ queryKey: ["audit"] });
    };

    stream.onopen = () => {
      if (hasConnected) refreshRequestViews();
      hasConnected = true;
      setStatus("connected");
    };
    stream.onerror = () => setStatus("reconnecting");

    const trackEvent = (event: Event) => {
      const message = event as MessageEvent<string>;
      if (message.lastEventId) setLastEventId(message.lastEventId);
      refreshRequestViews();
    };
    for (const eventType of requestEventTypes) {
      stream.addEventListener(eventType, trackEvent);
    }

    return () => stream.close();
  }, [enabled, queryClient]);

  return { status, lastEventId };
}