# ADR 0007: The web app uses shadcn/ui components

- Status: accepted
- Date: 2027-01-01

## Context
The first pages used a few components of our own. More areas will follow, and all of them need menus, dialogs, a
dark mode and a consistent look. Menus and dialogs are hard to get right for keyboards and screen readers.

## Options considered
1. **Only our own components**: no dependencies, but we would have to build and test focus handling ourselves.
2. **A complete library such as MUI**: everything is there, but it has its own look and styling system next to
   Tailwind, and changing details means working against it.
3. **shadcn/ui on Radix**: Radix brings the behaviour. The shadcn tool copies the styled code into our repository,
   where we can change it. Updates are then our own work.

## Decision
Option 3, with Lucide icons and the Geist font. `web/src/components/ui/` holds the copied components, only those we
use. `blocks.tsx` puts them together for our pages. Colours are variables in `globals.css`: neutral greys and one
indigo accent. Red and amber appear only where they mean something.

## Consequences
- Radix handles the keyboard in dialogs and menus. We only decide where the focus goes when the button that opened
  a dialog is gone afterwards.
- To add a component, run `pnpm dlx shadcn@latest add <name>` in `web/` and review the code like any other. The tool
  may add packages, so check `package.json` too. We removed the `shadcn` package itself: we needed two CSS rules
  from it, and they are now in `globals.css`. A new component may need another one.
- We did not take its sidebar. It has many modes we do not need, and ours is much shorter.
- Fonts are downloaded during the build and served by us. The build therefore needs internet access, but the
  browsers of our users never contact Google for them.
- The automatic check finds only part of all accessibility problems. New pages still need a try with the keyboard.

## Evidence
`web/e2e/accessibility.spec.ts` checks the pages, the dialogs and the phone menu against WCAG AA in light and
dark mode. It does not cover `/login/google`, which needs an answer from Google first.
