import { createFileRoute } from "@tanstack/react-router";
import { CloudflareTunnelsPage } from "@/pages/cloudflare-tunnels-page";

export interface CloudflareTunnelsSearch {
  status?: "cleanup_required" | "degraded";
}

export const Route = createFileRoute("/_app/cloudflare-tunnels")({
  validateSearch: (search: Record<string, unknown>): CloudflareTunnelsSearch => ({
    status:
      search.status === "cleanup_required" || search.status === "degraded"
        ? search.status
        : undefined,
  }),
  component: CloudflareTunnelsPage,
});
