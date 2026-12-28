import { ChatShell } from "@/components/agent/chat-shell";
import { IntlScope } from "@/components/intl-scope";
import { noIndexMetadata } from "@/lib/seo";

export const metadata = noIndexMetadata;

export default function AgentLayout({ children }: { children: React.ReactNode }) {
  return (
    <IntlScope namespaces={["agent"]}>
      <ChatShell>{children}</ChatShell>
    </IntlScope>
  );
}
