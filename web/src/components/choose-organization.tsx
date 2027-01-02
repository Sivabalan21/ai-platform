import type { Organization } from "@/lib/types";
import { Button } from "./ui";

export function ChooseOrganization(props: {
  organizations: Organization[];
  busy: boolean;
  onChoose: (id: string) => void;
}) {
  return (
    <div className="space-y-2">
      <p className="text-sm">You belong to several organizations. Where do you want to go?</p>
      {props.organizations.map((organization) => (
        <Button
          key={organization.id}
          look="plain"
          className="w-full text-left"
          disabled={props.busy}
          onClick={() => props.onChoose(organization.id)}
        >
          {organization.name}
        </Button>
      ))}
    </div>
  );
}
