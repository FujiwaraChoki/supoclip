import { getLocale, getMessages } from "next-intl/server";

import { MergeIntlMessages } from "@/components/merge-intl-messages";
import { pickMessages } from "@/i18n/client-messages";
import type { Namespace } from "@/i18n/config";

/** Provides additional client translation namespaces for a route subtree without bloating other pages' HTML. */
export async function IntlScope({
  namespaces,
  children,
}: {
  namespaces: readonly Namespace[];
  children: React.ReactNode;
}) {
  const [locale, messages] = await Promise.all([getLocale(), getMessages()]);
  return (
    <MergeIntlMessages locale={locale} messages={pickMessages(messages, namespaces)}>
      {children}
    </MergeIntlMessages>
  );
}
