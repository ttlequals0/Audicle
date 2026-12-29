import { useQuery } from "@tanstack/react-query";
import { api, VoiceSlot } from "./api";

export function useVoiceSlots() {
  return useQuery({
    queryKey: ["voice-slots"],
    queryFn: () => api<VoiceSlot[]>("/api/v1/reference/slots"),
    staleTime: 60_000,
  });
}
