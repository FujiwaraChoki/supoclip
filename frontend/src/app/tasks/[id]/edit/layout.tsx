import { IntlScope } from "@/components/intl-scope";

export default function TaskEditLayout({ children }: { children: React.ReactNode }) {
  return <IntlScope namespaces={["editor"]}>{children}</IntlScope>;
}
