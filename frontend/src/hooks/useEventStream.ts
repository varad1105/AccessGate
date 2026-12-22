import { useEffect, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";

export type EventConnectionStatus = "connected" | "reconnecting";

interface RequestEventPayload {
  request_id: string;
  dataset_id: string;
  status: string;
  granted_days: number | null;
}

const requestEventTypes = [
  "request.created",
  "request.approved",
  "request.denied",
  "request.revoked",
  "request.expired",
];

export function useEventStream(userId: string | null) {
  const queryClient = useQueryClient();
  const [status, setStatus] = useState<EventConnectionStatus>("reconnecting");
  const [lastEventId, setLastEventId] = useState("");

  useEffect(() => {
    setLastEventId("");
    if (!userId) {
      setStatus("reconnecting");
      return;
    }

    // EventSource automatically replays Last-Event-ID when it reconnects.
    const stream = new EventSource("/api/events", { withCredentials: true });
    let refreshTimer: number | null = null;
    const refreshRequestViews = () => {
      // Coalesce bursts of events (e.g. replay after reconnect) into one refetch.
      if (refreshTimer !== null) return;
      refreshTimer = window.setTimeout(() => {
        refreshTimer = null;
        void queryClient.invalidateQueries({ queryKey: ["requests"] });
        void queryClient.invalidateQueries({ queryKey: ["request"] });
        void queryClient.invalidateQueries({ queryKey: ["inbox"] });
        void queryClient.invalidateQueries({ queryKey: ["audit"] });
      }, 80);
    };

    stream.onopen = () => {
      // Catch any event emitted between the page's first fetch and this connection.
      refreshRequestViews();
      setStatus("connected");
    };
    stream.onerror = () => setStatus("reconnecting");

    const trackEvent = (event: Event) => {
      const message = event as MessageEvent<string>;
      if (message.lastEventId) setLastEventId(message.lastEventId);
      try {
        const eventData = JSON.parse(message.data) as {
          id: number;
          type: string;
          payload: RequestEventPayload;
        };
        window.dispatchEvent(new CustomEvent("accessgate:request-event", {
          detail: {
            id: eventData.id,
            type: eventData.type,
            ...eventData.payload,
          },
        }));
      } catch {
        // Ignore malformed event data and continue the live stream.
      }
      refreshRequestViews();
    };
    for (const eventType of requestEventTypes) {
      stream.addEventListener(eventType, trackEvent);
    }

    return () => {
      if (refreshTimer !== null) window.clearTimeout(refreshTimer);
      stream.close();
    };
  }, [userId, queryClient]);

  return { status, lastEventId };
}
