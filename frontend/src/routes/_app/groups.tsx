import { createFileRoute } from "@tanstack/react-router";
import { GroupsPage } from "@/pages/groups-page";

export const Route = createFileRoute("/_app/groups")({
  component: GroupsPage,
});
