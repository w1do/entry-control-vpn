import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

interface ListPageProps {
  header: ReactNode;
  children: ReactNode;
  aside?: ReactNode;
  className?: string;
}

function ListPage({ header, children, aside, className }: ListPageProps) {
  return (
    <div className={cn("space-y-6", className)}>
      {aside ? (
        <div className="grid grid-cols-1 gap-5 min-[960px]:grid-cols-[minmax(0,1fr)_230px] min-[960px]:gap-4 xl:grid-cols-[minmax(0,1fr)_340px] xl:gap-5">
          <div className="min-w-0 space-y-6">
            {header}
            {children}
          </div>
          <aside className="min-w-0 space-y-5 xl:space-y-6">{aside}</aside>
        </div>
      ) : (
        <>
          {header}
          <div className="min-w-0 space-y-6">{children}</div>
        </>
      )}
    </div>
  );
}

export { ListPage };
