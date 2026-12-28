import { AppShell } from "@/components/app/app-shell";
import { IntlScope } from "@/components/intl-scope";
import { noIndexMetadata } from "@/lib/seo";

export const metadata = noIndexMetadata;

export default function CalendarLayout({ children }: { children: React.ReactNode }) {
  return (
    <IntlScope namespaces={["calendar", "agent"]}>
      <AppShell>{children}</AppShell>
    </IntlScope>
  );
}
