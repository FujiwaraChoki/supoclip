import { IntlScope } from "@/components/intl-scope";
import { noIndexFollowMetadata } from "@/lib/seo";

export const metadata = noIndexFollowMetadata;

export default function ResetPasswordLayout({ children }: { children: React.ReactNode }) {
  return <IntlScope namespaces={["auth"]}>{children}</IntlScope>;
}
