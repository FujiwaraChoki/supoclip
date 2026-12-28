import { IntlScope } from "@/components/intl-scope";

export default function SeoSlugLayout({ children }: { children: React.ReactNode }) {
  return <IntlScope namespaces={["marketing"]}>{children}</IntlScope>;
}
