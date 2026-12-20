import { noIndexMetadata } from "@/lib/seo";

export const metadata = noIndexMetadata;

export default function InviteLayout({ children }: { children: React.ReactNode }) {
  return children;
}
