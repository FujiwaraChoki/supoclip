import { IntlScope } from "@/components/intl-scope";

export default function DemoLayout({ children }: { children: React.ReactNode }) {
  return <IntlScope namespaces={["marketing"]}>{children}</IntlScope>;
}
