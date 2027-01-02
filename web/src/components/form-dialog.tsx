"use client";

import { type ReactNode, useRef, useState } from "react";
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

/**
 * A button that opens a small form. It closes by itself when the form was sent successfully.
 * While it is being sent, only Cancel stops it, so that nobody misses an error.
 */
export function FormDialog(props: {
  trigger: ReactNode;
  title: string;
  description: string;
  submit: string;
  busyText: string;
  onSubmit: (values: FormData, signal: AbortSignal) => Promise<void>;
  children: ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const controller = useRef<AbortController | null>(null);
  const { busy, error, run, clearError } = useAction();
  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (busy) return;
        clearError();
        setOpen(next);
      }}
    >
      <DialogTrigger asChild>{props.trigger}</DialogTrigger>
      <DialogContent showCloseButton={!busy}>
        <DialogHeader>
          <DialogTitle>{props.title}</DialogTitle>
          <DialogDescription>{props.description}</DialogDescription>
        </DialogHeader>
        <form
          className="space-y-4"
          onSubmit={(event) => {
            event.preventDefault();
            const values = new FormData(event.currentTarget);
            const stop = new AbortController();
            controller.current = stop;
            void run(async () => {
              try {
                await props.onSubmit(values, stop.signal);
              } catch (caught) {
                if (stop.signal.aborted) return; // cancelled: the form stays as it was
                throw caught;
              }
              setOpen(false);
            });
          }}
        >
          <ErrorNotice text={error} />
          {props.children}
          <Button type="submit" className="w-full" disabled={busy}>
            {busy ? props.busyText : props.submit}
          </Button>
          {busy && (
            <Button
              type="button"
              variant="outline"
              className="w-full"
              onClick={() => controller.current?.abort()}
            >
              Cancel
            </Button>
          )}
        </form>
      </DialogContent>
    </Dialog>
  );
}
