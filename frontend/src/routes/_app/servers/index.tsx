import { createFileRoute } from "@tanstack/react-router";
import { ServersPage } from "@/pages/servers-page";

export interface ServersSearch {
  status?: "lag" | "failing";
}

export const Route = createFileRoute("/_app/servers/")({
  validateSearch: (search: Record<string, unknown>): ServersSearch => ({
    status: search.status === "lag" || search.status === "failing" ? search.status : undefined,
  }),
  component: ServersPage,
});
