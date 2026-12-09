import { AppShell } from "@/components/app/app-shell";
import { IntlScope } from "@/components/intl-scope";
import { noIndexMetadata } from "@/lib/seo";

export const metadata = noIndexMetadata;

export default function AgentLayout({ children }: { children: React.ReactNode }) {
  return (
    <IntlScope namespaces={["agent"]}>
      <AppShell>{children}</AppShell>
    </IntlScope>
  );
}
