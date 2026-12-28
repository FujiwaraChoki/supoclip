import { IntlScope } from "@/components/intl-scope";

export default function MarketingFooterLayout({ children }: { children: React.ReactNode }) {
  return <IntlScope namespaces={["marketing"]}>{children}</IntlScope>;
}
