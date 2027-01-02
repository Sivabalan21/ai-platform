"use client";

import { type ReactNode, useState } from "react";
import { useAction } from "@/lib/hooks";
import { ErrorNotice } from "./blocks";
import { Button } from "./ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "./ui/dialog";

/** A button that opens a small form. It closes by itself when the form was sent successfully. */
export function FormDialog(props: {
  trigger: ReactNode;
  title: string;
  description: string;
  submit: string;
  busyText: string;
  onSubmit: (values: FormData) => Promise<void>;
  children: ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const { busy, error, run, clearError } = useAction();
  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (busy) return; // otherwise nobody would see if it fails
        clearError();
        setOpen(next);
      }}
    >
      <DialogTrigger asChild>{props.trigger}</DialogTrigger>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{props.title}</DialogTitle>
          <DialogDescription>{props.description}</DialogDescription>
        </DialogHeader>
        <form
          className="space-y-4"
          onSubmit={(event) => {
            event.preventDefault();
            const values = new FormData(event.currentTarget);
            void run(async () => {
              await props.onSubmit(values);
              setOpen(false);
            });
          }}
        >
          <ErrorNotice text={error} />
          {props.children}
          <Button type="submit" className="w-full" disabled={busy}>
            {busy ? props.busyText : props.submit}
          </Button>
        </form>
      </DialogContent>
    </Dialog>
  );
}
