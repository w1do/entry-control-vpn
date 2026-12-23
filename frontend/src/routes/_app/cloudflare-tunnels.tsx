import { createFileRoute } from "@tanstack/react-router";
import { CloudflareTunnelsPage } from "@/pages/cloudflare-tunnels-page";

export const Route = createFileRoute("/_app/cloudflare-tunnels")({
  component: CloudflareTunnelsPage,
});
