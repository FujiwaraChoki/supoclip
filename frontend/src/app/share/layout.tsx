import { IntlScope } from "@/components/intl-scope";
import { noIndexMetadata } from "@/lib/seo";

export const metadata = noIndexMetadata;

export default function ShareLayout({ children }: { children: React.ReactNode }) {
  return <IntlScope namespaces={["share"]}>{children}</IntlScope>;
}
