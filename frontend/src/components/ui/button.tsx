import * as React from "react";
import { Slot } from "@radix-ui/react-slot";
import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "@/lib/utils";

const buttonVariants = cva(
  "inline-flex shrink-0 select-none items-center justify-center gap-2 whitespace-nowrap rounded-xl text-sm font-bold transition-[transform,box-shadow,background-color,filter] duration-100 disabled:pointer-events-none disabled:opacity-50 [&_svg]:size-4 [&_svg]:shrink-0",
  {
    variants: {
      variant: {
        // Chunky "3D" button: a solid ledge underneath that the button presses into. Tactile, and the clearest call to action.
        default: "bg-primary text-primary-foreground shadow-[0_4px_0_0_var(--primary-shade)] hover:brightness-110 active:translate-y-[3px] active:shadow-[0_1px_0_0_var(--primary-shade)]",
        outline: "border-2 border-white/[0.12] bg-white/[0.03] shadow-[0_3px_0_0_rgb(255_255_255/0.08)] backdrop-blur hover:bg-accent active:translate-y-[2px] active:shadow-none",
        ghost: "hover:bg-accent hover:text-accent-foreground",
      },
      size: { default: "h-10 px-4", sm: "h-8 px-3 text-xs", lg: "h-12 px-6 text-[15px]" },
    },
    defaultVariants: { variant: "default", size: "default" },
  },
);

function Button({ className, variant, size, asChild = false, ...props }: React.ComponentProps<"button"> & VariantProps<typeof buttonVariants> & { asChild?: boolean }) {
  const Comp = asChild ? Slot : "button";
  return <Comp className={cn(buttonVariants({ variant, size, className }))} {...props} />;
}

export { Button, buttonVariants };
