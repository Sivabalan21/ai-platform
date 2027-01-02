import type { Organization } from "@/lib/types";
import { Button } from "./ui/button";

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
          variant="outline"
          className="w-full justify-start"
          disabled={props.busy}
          onClick={() => props.onChoose(organization.id)}
        >
          {organization.name}
        </Button>
      ))}
    </div>
  );
}
