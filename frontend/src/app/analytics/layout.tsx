import { AppShell } from "@/components/app/app-shell";
import { IntlScope } from "@/components/intl-scope";
import { noIndexMetadata } from "@/lib/seo";

export const metadata = noIndexMetadata;

export default function AnalyticsLayout({ children }: { children: React.ReactNode }) {
  return (
    <IntlScope namespaces={["analytics"]}>
      <AppShell>{children}</AppShell>
    </IntlScope>
  );
}
