import { IntlScope } from "@/components/intl-scope";

export default function ExamplesLayout({ children }: { children: React.ReactNode }) {
  return <IntlScope namespaces={["marketing", "examples", "editor"]}>{children}</IntlScope>;
}
